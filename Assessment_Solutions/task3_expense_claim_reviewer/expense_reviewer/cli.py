"""Command-line front end.

    python -m expense_reviewer seed                 # copy the 10 sample claims into inbox/
    python -m expense_reviewer submit               # enter a new claim (interactive, or with flags)
    python -m expense_reviewer list
    python -m expense_reviewer review CLM-3001      # agent reviews it, then optional follow-up chat
    python -m expense_reviewer chat CLM-3001        # follow-ups (resumes the saved session)
    python -m expense_reviewer chat CLM-3001 --ask "why was the amount reduced?"
    python -m expense_reviewer batch                # review every pending claim, summary table + cost
    python -m expense_reviewer show CLM-3001
    python -m expense_reviewer export               # copy outbox decisions into results/
    python -m expense_reviewer verify               # re-check saved decisions against the policy code
"""
from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
from datetime import datetime

from . import config, store


class Echo:
    """Print to the terminal AND append to state/transcripts/<claim>.md (the evidence trail)."""

    def __init__(self, claim_id: str):
        config.ensure_dirs()
        self.path = config.TRANSCRIPTS / f"{claim_id}.md"

    def __call__(self, line: str) -> None:
        print(line, flush=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def _print_decision(d: dict, echo=print) -> None:
    echo("")
    echo(f"  DECISION  {d['claim_id']}: {d['decision'].upper()}   approved ${d['approved_amount_usd']:.2f}"
         f"   escalate_to: {d['escalate_to']}" + (f" ({d['escalation_reason']})" if d.get("escalation_reason") else ""))
    echo(f"  policy_refs: {', '.join(d['policy_refs'])}   flags: {', '.join(d['flags']) or '-'}   (v{d['version']})")
    echo("  --- draft reply to employee ---")
    for line in d["reply_to_employee"].splitlines():
        echo("  | " + line)
    echo("")


def _require_claim(claim_id: str) -> dict:
    claim = store.load_claim(claim_id)
    if claim is None:
        sys.exit(f"No claim {claim_id!r} in {config.INBOX}. Use `list` to see what exists.")
    return claim


# ------------------------------------------------------------------ commands
def cmd_seed(args) -> None:
    samples = json.loads(config.SAMPLE_CLAIMS_FILE.read_text(encoding="utf-8"))
    added = 0
    for raw in samples:
        claim, errors = store.validate_claim_input(raw)
        if errors:
            print(f"  skip {raw.get('id')}: {errors}")
            continue
        try:
            store.save_new_claim(claim, claim_id=raw["id"])
            added += 1
        except FileExistsError:
            pass
    print(f"Seeded {added} sample claim(s) into {config.INBOX} ({len(samples) - added} already there).")


def cmd_submit(args) -> None:
    fields = ["employee", "expense_date", "category", "vendor", "amount", "currency", "receipt",
              "pre_approval", "description"]
    prompts = {"expense_date": "expense date (YYYY-MM-DD)", "receipt": "receipt attached? (yes/no)",
               "pre_approval": "pre-approval number (optional)", "currency": "currency (USD/EUR/GBP/INR)"}
    raw = {f: getattr(args, f) for f in fields}
    if any(v is None for k, v in raw.items() if k != "pre_approval"):
        print("Enter the claim (Ctrl+C to cancel):")
        for f in fields:
            if raw[f] is None:
                raw[f] = input(f"  {prompts.get(f, f)}: ").strip() or None
    claim, errors = store.validate_claim_input(raw)
    if errors:
        sys.exit("Claim not saved:\n  - " + "\n  - ".join(errors))
    cid = store.save_new_claim(claim)
    print(f"Saved {cid} -> {store.claim_path(cid)}")
    if args.review:
        asyncio.run(_review(cid, chat=not args.no_chat))


def cmd_list(args) -> None:
    rows = store.list_claims()
    if not rows:
        print("The inbox is empty. Try `seed` or `submit`.")
        return
    print(f"{'id':<10} {'employee':<16} {'vendor':<26} {'amount':>12}  {'status':<9} decision")
    for c in rows:
        print(f"{c['id']:<10} {c['employee'][:16]:<16} {c['vendor'][:26]:<26} "
              f"{c['amount']:>8.2f} {c['currency']:<3}  {c['status']:<9} {c.get('decision') or ''}")


def cmd_show(args) -> None:
    _require_claim(args.claim_id)
    d = store.load_decision(args.claim_id)
    if not d:
        sys.exit(f"{args.claim_id} has not been reviewed yet.")
    _print_decision(d)


async def _review(claim_id: str, chat: bool) -> float:
    from .agent import ReviewSession, review_prompt
    _require_claim(claim_id)
    echo = Echo(claim_id)
    echo(f"\n## {datetime.now():%Y-%m-%d %H:%M:%S}  REVIEW {claim_id}  (model: {config.MODEL or 'SDK default'})")
    async with ReviewSession(claim_id, echo=echo) as s:
        r = await s.ask(review_prompt(claim_id))
        echo(f"\n  agent: {r['text']}")
        echo(f"  [{r['subtype']}, {r['turns']} turns, ${r['cost_usd']:.4f}, session {s.session_id}]")
        d = store.load_decision(claim_id)
        if d:
            _print_decision(d, echo)
        else:
            echo("  !! no decision was saved (turn or budget limit reached?)")
        if chat:
            await _chat_loop(s, echo)
        return s.total_cost


async def _chat_loop(s, echo) -> None:
    print("Follow-up questions about this claim (empty line or 'exit' to stop):")
    while True:
        try:
            q = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if q.lower() in ("", "exit", "quit"):
            break
        await _one_followup(s, q, echo)


async def _one_followup(s, q: str, echo) -> None:
    before = (store.load_decision(s.claim_id) or {}).get("version")
    with echo.path.open("a", encoding="utf-8") as fh:
        fh.write(f"you> {q}\n")
    r = await s.ask(q)
    echo(f"\n  agent: {r['text']}")
    echo(f"  [{r['turns']} turns, ${r['cost_usd']:.4f}, session {s.session_id}]")
    d = store.load_decision(s.claim_id)
    if d and d.get("version") != before:
        echo("  (decision updated)")
        _print_decision(d, echo)


async def _chat(claim_id: str, ask: str | None) -> None:
    from .agent import ReviewSession
    _require_claim(claim_id)
    sid = store.session_for(claim_id)
    if not sid:
        sys.exit(f"No saved session for {claim_id}. Run `review {claim_id}` first.")
    echo = Echo(claim_id)
    echo(f"\n## {datetime.now():%Y-%m-%d %H:%M:%S}  RESUME {claim_id}  (session {sid})")
    async with ReviewSession(claim_id, resume=sid, echo=echo) as s:
        if ask:
            echo(f"you> {ask}")
            r = await s.ask(ask)
            echo(f"\n  agent: {r['text']}")
            echo(f"  [{r['turns']} turns, ${r['cost_usd']:.4f}, session {s.session_id}]")
        else:
            await _chat_loop(s, echo)


def cmd_review(args) -> None:
    asyncio.run(_review(args.claim_id, chat=not args.no_chat))


def cmd_chat(args) -> None:
    asyncio.run(_chat(args.claim_id, args.ask))


def cmd_batch(args) -> None:
    async def run():
        rows, total = [], 0.0
        todo = [c for c in store.list_claims() if args.all or c["status"] == "pending"]
        for c in todo:
            try:
                cost = await _review(c["id"], chat=False)
            except Exception as e:  # noqa: BLE001 - one bad claim must not stop the batch
                print(f"  !! {c['id']} failed: {e}")
                cost = 0.0
            total += cost
            d = store.load_decision(c["id"]) or {}
            rows.append((c["id"], c["employee"], d.get("decision", "ERROR"), d.get("approved_amount_usd", 0.0),
                         d.get("escalate_to", "-"), ",".join(d.get("flags", [])), cost))
        print(f"\n{'claim':<10} {'employee':<16} {'decision':<10} {'approved':>9}  {'escalate':<18} "
              f"{'cost':>7}  flags")
        for r in rows:
            print(f"{r[0]:<10} {r[1][:16]:<16} {r[2]:<10} {r[3]:>9.2f}  {r[4]:<18} ${r[6]:>6.3f}  {r[5]}")
        print(f"\n{len(rows)} claim(s), total cost ${total:.4f}"
              + (f", average ${total / len(rows):.4f}/claim" if rows else ""))
    asyncio.run(run())


def cmd_export(args) -> None:
    config.RESULTS.mkdir(exist_ok=True)
    n, summary = 0, []
    for p in sorted(config.OUTBOX.glob("CLM-*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        public = {k: d[k] for k in ("claim_id", "decision", "approved_amount_usd", "policy_refs", "flags",
                                    "reply_to_employee", "escalate_to", "escalation_reason")}
        (config.RESULTS / p.name).write_text(json.dumps(public, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        shutil.copy(config.OUTBOX / f"{p.stem}.reply.md", config.RESULTS / f"{p.stem}.reply.md")
        summary.append(public)
        n += 1
    (config.RESULTS / "all_decisions.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
                                                        encoding="utf-8")
    print(f"Exported {n} decision(s) to {config.RESULTS}")


def cmd_verify(args) -> None:
    """Re-check every saved decision against the policy rules in code (bonus: own scoring script)."""
    from . import policy
    bad = 0
    files = sorted(config.OUTBOX.glob("CLM-*.json"))
    for p in files:
        d = json.loads(p.read_text(encoding="utf-8"))
        claim = store.load_claim(d["claim_id"])
        problems = policy.validate_decision(d, claim, d.get("computation")) + \
            policy.reply_violations(d["reply_to_employee"], claim)
        missing = [k for k in ("claim_id", "decision", "approved_amount_usd", "policy_refs", "flags",
                               "reply_to_employee", "escalate_to") if k not in d]
        problems += [f"missing field {k}" for k in missing]
        status = "OK " if not problems else "FAIL"
        bad += bool(problems)
        print(f"{status} {d['claim_id']}: {d['decision']} ${d['approved_amount_usd']:.2f} -> {d['escalate_to']}")
        for pr in problems:
            print(f"      - {pr}")
    print(f"\n{len(files) - bad}/{len(files)} decisions pass the code checks.")
    sys.exit(1 if bad else 0)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="expense_reviewer", description="Expense claim review assistant")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("seed", help="copy data/claims.json into inbox/").set_defaults(fn=cmd_seed)
    s = sub.add_parser("submit", help="enter a new claim")
    for f in ("employee", "expense_date", "category", "vendor", "currency", "receipt", "pre_approval", "description"):
        s.add_argument(f"--{f.replace('_', '-')}", dest=f)
    s.add_argument("--amount", dest="amount")
    s.add_argument("--review", action="store_true", help="review it right after saving")
    s.add_argument("--no-chat", action="store_true")
    s.set_defaults(fn=cmd_submit)
    sub.add_parser("list", help="list claims and status").set_defaults(fn=cmd_list)
    s = sub.add_parser("show", help="show a saved decision")
    s.add_argument("claim_id")
    s.set_defaults(fn=cmd_show)
    s = sub.add_parser("review", help="agent reviews one claim, then follow-up chat")
    s.add_argument("claim_id")
    s.add_argument("--no-chat", action="store_true")
    s.set_defaults(fn=cmd_review)
    s = sub.add_parser("chat", help="follow-up questions (resumes the saved session)")
    s.add_argument("claim_id")
    s.add_argument("--ask", help="ask one question and exit")
    s.set_defaults(fn=cmd_chat)
    s = sub.add_parser("batch", help="review all pending claims and print a summary table")
    s.add_argument("--all", action="store_true", help="re-review claims that already have a decision")
    s.set_defaults(fn=cmd_batch)
    sub.add_parser("export", help="copy outbox decisions to results/").set_defaults(fn=cmd_export)
    sub.add_parser("verify", help="re-check saved decisions against the policy in code").set_defaults(fn=cmd_verify)
    args = p.parse_args(argv)
    needs_model = args.cmd in ("review", "chat", "batch") or (args.cmd == "submit" and args.review)
    if needs_model and not _has_credentials():
        sys.exit("No ANTHROPIC_API_KEY found. Copy .env.example to .env and add your key.")
    args.fn(args)


def _has_credentials() -> bool:
    import os
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CLAUDE_CODE_USE_BEDROCK")
                or os.environ.get("CLAUDE_CODE_USE_VERTEX") or os.environ.get("CLAUDE_CODE_USE_FOUNDRY"))
