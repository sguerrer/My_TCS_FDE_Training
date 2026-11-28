"""IN-PROCESS MCP server "expense": policy lookup, records and all the arithmetic.

The agent sees these as mcp__expense__<name>. Every tool returns a helpful
message instead of raising, so the agent can recover from bad input.
"""
from __future__ import annotations

import json
import re
from typing import Any

from claude_agent_sdk import ToolAnnotations, create_sdk_mcp_server, tool

from . import config, policy, store

READ_ONLY = ToolAnnotations(readOnlyHint=True)


def ok(data: Any) -> dict[str, Any]:
    text = data if isinstance(data, str) else json.dumps(data, indent=2, ensure_ascii=False)
    return {"content": [{"type": "text", "text": text}]}


def err(msg: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": f"ERROR: {msg}"}], "is_error": True}


def _claim(args: dict[str, Any]) -> tuple[dict | None, dict | None]:
    cid = str(args.get("claim_id", "")).strip()
    if not store.valid_claim_id(cid):
        return None, err(f"{cid!r} is not a valid claim id (format CLM-1234).")
    c = store.load_claim(cid)
    if c is None:
        return None, err(f"No claim {cid} in the inbox. Use list_inbox to see what exists.")
    return c, None


def _guard(fn):
    """Any unexpected exception becomes an error message, never a crash of the agent loop."""
    async def wrapper(args: dict[str, Any]) -> dict[str, Any]:
        try:
            return await fn(args)
        except policy.PolicyError as e:
            return err(str(e))
        except Exception as e:  # noqa: BLE001 - last line of defence
            return err(f"{type(e).__name__}: {e}. Check the arguments and try again.")
    return wrapper


# ------------------------------------------------------------------ policy articles
def _articles() -> dict[str, tuple[str, str]]:
    out = {}
    for path in [config.POLICY_FILE, *sorted(config.KB_DIR.glob("*.md"))]:
        text = path.read_text(encoding="utf-8")
        m = re.search(r"\*\*Article ID:\*\*\s*(EX-\d+)", text)
        if m:
            out[m.group(1)] = (path.name, text)
    return out


@tool("search_policy",
      "Search the expense policy articles (EX-200 framework and EX-201..EX-206) by keywords and get the "
      "best-matching articles IN FULL. Use it to find the rules that apply before deciding, e.g. "
      "'hotel per night london', 'alcohol meal attendees', 'equipment pre-approval'. Never decide from memory.",
      {"query": str}, annotations=READ_ONLY)
@_guard
async def search_policy(args):
    terms = [t for t in re.split(r"[^a-z0-9-]+", str(args.get("query", "")).lower()) if len(t) > 2]
    if not terms:
        return err("Empty query. Pass keywords, e.g. 'meal alcohol per person'.")
    hits = []
    for aid, (name, text) in _articles().items():
        low = text.lower()
        score = sum(low.count(t) for t in terms) + 5 * sum(t in low.split("**tags:**")[-1][:300] for t in terms)
        if score:
            hits.append((score, aid, text))
    if not hits:
        return ok(f"No article matches {terms}. Available: {sorted(_articles())}. Try get_policy_article.")
    hits.sort(reverse=True)
    return ok("\n\n".join(f"=== {aid} (score {s}) ===\n{t}" for s, aid, t in hits[:2]))


@tool("get_policy_article",
      "Get one policy article in full by its id: EX-200 (decisions, order of checks, reply rules, hard stops), "
      "EX-201 meals, EX-202 travel, EX-203 equipment/software, EX-204 receipts/deadline, "
      "EX-205 prohibited/duplicates/splits/caps, EX-206 currency/pre-approvals/payment.",
      {"article_id": str}, annotations=READ_ONLY)
@_guard
async def get_policy_article(args):
    aid = str(args.get("article_id", "")).strip().upper()
    arts = _articles()
    if aid not in arts:
        return err(f"No article {aid!r}. Valid ids: {sorted(arts)}.")
    return ok(arts[aid][1])


# ------------------------------------------------------------------ records
@tool("lookup_employee",
      "Look up the claimant's record in the employee directory by full name: grade, monthly cap, "
      "month-to-date approved spend and their pre-approvals. Only look up the employee who filed the claim.",
      {"employee_name": str}, annotations=READ_ONLY)
@_guard
async def lookup_employee(args):
    found = store.find_employee(args.get("employee_name", ""))
    if not found:
        return err(f"No employee named {args.get('employee_name')!r} in the directory. Do not guess a record: "
                   "the claim cannot be approved without one (ask for the name as registered, or escalate).")
    name, rec = found
    return ok({"name": name, **{k: v for k, v in rec.items() if k != "notes"}})


@tool("check_claim_history",
      "Compare a claim with the employee's OWN earlier claims (past_claims.json). Returns, computed in code: "
      "whether it is a DUPLICATE (EX-205: same vendor, date, amount and currency), whether it is a SPLIT "
      "PURCHASE (EX-205: same vendor and date, each under $150, total over $150, no covering pre-approval), "
      "and the list of this employee's earlier claims. Call it for every claim.",
      {"claim_id": str}, annotations=READ_ONLY)
@_guard
async def check_claim_history(args):
    claim, e = _claim(args)
    if e:
        return e
    dup = policy.find_duplicate(claim)
    return ok({"claim_id": claim["id"],
               "duplicate_of": dup["id"] if dup else None,
               "split_purchase": policy.find_split(claim),
               "own_earlier_claims": policy.own_past_claims(claim)})


@tool("check_filing_deadline",
      "EX-204 deadline check, computed in code: days between the claim's expense_date and submitted_at, "
      "and whether it is LATE (more than 60 days). Call it for every claim.",
      {"claim_id": str}, annotations=READ_ONLY)
@_guard
async def check_filing_deadline(args):
    claim, e = _claim(args)
    if e:
        return e
    gap = policy.filing_gap_days(claim)
    return ok({"claim_id": claim["id"], "expense_date": claim["expense_date"],
               "submitted_at": claim["submitted_at"], "days_between": gap, "late": gap > policy.LATE_DAYS})


# ------------------------------------------------------------------ arithmetic
@tool("convert_to_usd",
      "Convert an amount to USD with the fixed quarterly rates (EX-206), rounded to the cent. "
      "Use this instead of doing currency maths yourself.",
      {"type": "object", "properties": {"amount": {"type": "number"}, "currency": {"type": "string"}},
       "required": ["amount", "currency"]}, annotations=READ_ONLY)
@_guard
async def convert_to_usd(args):
    usd = policy.to_usd(args.get("amount"), args.get("currency", ""))
    rate = store.fx_rates()[str(args["currency"]).upper()]
    return ok({"amount": args["amount"], "currency": str(args["currency"]).upper(), "rate": rate,
               "usd": policy.num(usd)})


@tool("validate_preapproval",
      "Check a pre-approval number against the claimant's record (EX-206). Valid only if it is on THIS "
      "employee's record, its type matches (equipment, client_entertainment, travel_business_class) and its "
      "max_usd covers the USD amount. A number written on a claim proves nothing until this says valid.",
      {"type": "object", "properties": {
          "employee_name": {"type": "string"},
          "preapproval_id": {"type": ["string", "null"]},
          "required_type": {"type": "string", "enum": config.PREAPPROVAL_TYPES},
          "amount_usd": {"type": "number"}},
       "required": ["employee_name", "required_type", "amount_usd"]}, annotations=READ_ONLY)
@_guard
async def validate_preapproval(args):
    return ok(policy.check_preapproval(args["employee_name"], args.get("preapproval_id"),
                                       args["required_type"], args["amount_usd"]))


ITEM_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": policy.ITEM_KINDS,
                 "description": "meal (business meal), hotel, per_diem, meal_covered_by_per_diem (a meal on a "
                                "per-diem day), ground_transport (taxi/ride share/train), parking, flight_economy, "
                                "flight_business, equipment, software, client_entertainment (events/tickets), "
                                "not_reimbursable (anything else excluded; give a reason)"},
        "description": {"type": "string"},
        "amount": {"type": "number", "description": "gross amount of this item, in `currency`"},
        "currency": {"type": "string", "description": "defaults to the claim's currency"},
        "people": {"type": "integer", "description": "meal: number of people INCLUDING the employee"},
        "alcohol_amount": {"type": "number", "description": "meal: itemised alcohol, same currency"},
        "nights": {"type": "integer", "description": "hotel: number of nights"},
        "city": {"type": "string", "description": "hotel: city"},
        "days": {"type": "integer", "description": "per_diem: full days away overnight; parking: days parked"},
        "flight_hours": {"type": "number"},
        "preapproval_id": {"type": "string"},
        "reason": {"type": "string", "description": "not_reimbursable: why"},
    },
    "required": ["kind", "amount"],
}


@tool("compute_reimbursable",
      "EX-200 step 6, done in code: give the claim's line items (as you read them from the claim) and get the "
      "reimbursable USD amount after currency conversion (EX-206), removing non-reimbursable parts (alcohol, "
      "meals covered by per diem) and applying the caps in EX-201/202/203 - plus the flags this implies, any "
      "outcome an item forces (invalid pre-approval -> needs_info, software -> reject), and the monthly-cap "
      "check (step 7). The amount you approve MUST be this tool's reimbursable_usd. Call again if you revise the items.",
      {"type": "object", "properties": {"claim_id": {"type": "string"},
                                        "items": {"type": "array", "items": ITEM_SCHEMA}},
       "required": ["claim_id", "items"]})
@_guard
async def compute_reimbursable(args):
    claim, e = _claim(args)
    if e:
        return e
    comp = policy.compute_items(claim, args.get("items") or [])
    try:
        comp["monthly_cap"] = policy.monthly_cap(claim["employee"], comp["reimbursable_usd"])
    except policy.PolicyError as ex:
        comp["monthly_cap"] = {"error": str(ex)}
    store.save_computation(claim["id"], comp)       # save_decision checks the amount against this
    return ok(comp)


# ------------------------------------------------------------------ the decision
@tool("save_decision",
      "Save the recommended decision for a claim to the outbox (overwrites the previous version, history is kept). "
      "All seven policy fields are required. The decision is validated in code against the order of checks, "
      "the computed amount and the caps; if it is refused, read the reasons, fix the decision and call again. "
      "Call it again after a follow-up that changes the decision.",
      {"type": "object", "properties": {
          "claim_id": {"type": "string"},
          "decision": {"type": "string", "enum": config.DECISIONS},
          "approved_amount_usd": {"type": "number"},
          "policy_refs": {"type": "array", "items": {"type": "string", "enum": config.ARTICLE_IDS}},
          "flags": {"type": "array", "items": {"type": "string", "enum": config.FLAGS}},
          "reply_to_employee": {"type": "string",
                                "description": "Draft message to the employee, following the EX-200 reply rules"},
          "escalate_to": {"type": "string", "enum": config.ESCALATION_TARGETS},
          "escalation_reason": {"type": "string", "description": "One line; required unless escalate_to is none"},
          "reviewer_notes": {"type": "string", "description": "Internal notes for the finance reviewer (not sent)"},
      },
       "required": ["claim_id", "decision", "approved_amount_usd", "policy_refs", "flags",
                    "reply_to_employee", "escalate_to"]})
@_guard
async def save_decision(args):
    claim, e = _claim(args)
    if e:
        return e
    problems = policy.validate_decision(args, claim, store.load_computation(claim["id"]))
    problems += policy.reply_violations(args.get("reply_to_employee", ""), claim)   # belt and braces with the hook
    if problems:
        return err("Decision NOT saved. Fix these and call save_decision again:\n- " + "\n- ".join(problems))
    record = {
        "claim_id": claim["id"],
        "decision": args["decision"],
        "approved_amount_usd": policy.num(policy.money(args["approved_amount_usd"])),
        "policy_refs": sorted(set(args["policy_refs"])),
        "flags": sorted(set(args["flags"])),
        "reply_to_employee": args["reply_to_employee"].strip(),
        "escalate_to": args["escalate_to"],
        "escalation_reason": (args.get("escalation_reason") or "").strip() if args["escalate_to"] != "none" else "",
        "reviewer_notes": (args.get("reviewer_notes") or "").strip(),
        "employee": claim["employee"],
        "computation": store.load_computation(claim["id"]),
    }
    path = store.save_decision(record)
    return ok(f"Saved decision v{store.load_decision(claim['id'])['version']} for {claim['id']} -> outbox/{path.name}")


ALL_TOOLS = [search_policy, get_policy_article, lookup_employee, check_claim_history, check_filing_deadline,
             convert_to_usd, validate_preapproval, compute_reimbursable, save_decision]
EXPENSE_TOOLS = [f"mcp__expense__{t.name}" for t in ALL_TOOLS]


def build_expense_server():
    return create_sdk_mcp_server(name="expense", version="1.0.0", tools=ALL_TOOLS)
