# Expense Claim Reviewer

A claim review assistant built with the Claude Agent SDK. An employee or a finance clerk enters an
expense claim and the app saves it to `inbox/`. An agent then reviews it against the expense policy
and saves a **recommended** decision and a draft reply to `outbox/`. A finance reviewer can ask
follow-up questions, including after the app has been restarted. The assistant never pays a claim and
never contacts the employee.

## Install and configure

```bash
cd Assessment_Solutions/task3_expense_claim_reviewer
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # then put your ANTHROPIC_API_KEY in .env
python -m pytest -q tests     # 35 offline tests, no API calls
```

## Run

```bash
python -m expense_reviewer seed                  # copy the 10 sample claims into inbox/
python -m expense_reviewer submit                # enter a new claim interactively (saved as inbox/CLM-4001.json, ...)
python -m expense_reviewer submit --review       # ...and review it straight away
python -m expense_reviewer list                  # claims and their status
python -m expense_reviewer review CLM-3002       # agent reviews it, shows tool calls, then a follow-up prompt
python -m expense_reviewer chat CLM-3002         # follow-ups later, after a restart (resumes the session)
python -m expense_reviewer chat CLM-3002 --ask "why was the amount reduced?"
python -m expense_reviewer batch                 # review every pending claim, summary table with cost
python -m expense_reviewer show CLM-3002         # print a saved decision
python -m expense_reviewer export                # copy outbox decisions to results/
python -m expense_reviewer verify                # re-check every saved decision against the policy code
```

You can also give every claim field as a flag, for example
`submit --employee "Ravi Iyer" --expense-date 2026-03-01 --category travel --vendor Uber --amount 18 --currency USD --receipt no --description "Taxi to client"`.

## Architecture

```
 CLI (cli.py) ── submit ──► inbox/CLM-xxxx.json          (one file per claim, exclusive create)
      │
      │ review / chat  (only the claim id is sent to the model)
      ▼
 ReviewSession (agent.py) ── ClaudeSDKClient, resume=session id from state/sessions.json
      │   tools=[]  allowed_tools=[12 MCP tools]  permission_mode=dontAsk
      │   max_turns=40  max_budget_usd=1.00  setting_sources=[]
      │
      ├── hooks.py (outside the model's control)
      │     PreToolUse  audit_pre    → state/audit.jsonl (every call)
      │     PreToolUse  scope_guard  → only this claim id / this claimant's record
      │     PreToolUse  reply_guard  → denies save_decision if the reply breaks a hard stop
      │     PostToolUse audit_post   → state/audit.jsonl (every result)
      │
      ├── MCP "inbox"  (external, stdio subprocess: inbox_mcp.py)
      │     list_inbox · read_claim · get_saved_decision
      │
      └── MCP "expense" (in-process, create_sdk_mcp_server: tools.py)
            search_policy · get_policy_article · lookup_employee
            check_claim_history (duplicate + split) · check_filing_deadline
            convert_to_usd · validate_preapproval · compute_reimbursable
            save_decision  ──► validate_decision() ──► outbox/CLM-xxxx.json (+ .reply.md, .history.jsonl)
                                     │
                               policy.py: pure code, no model. FX, caps, gates, reply rules.
```

How a review works: the first message only contains the claim id. The model decides which tools to
call. It reads the claim through the stdio server, pulls EX-200 and the relevant articles, and looks up
the claimant and their history. It then turns the description into line items (for example "meal,
4 people, $96 alcohol") and passes them to `compute_reimbursable`, which does the arithmetic. Finally it
calls `save_decision`. When code refuses a decision, the refusal is sent back to the model as a tool
error and the model corrects it.

## Design decisions

1. **The model interprets and code calculates.** The model reads free text: how many people were at
   the meal, how many nights, whether an item is prohibited. Currency conversion (`Decimal`, half-up
   rounding to the cent), per-person and per-night caps, the per diem, the 60-day deadline, duplicate
   and split detection, pre-approval validity and the monthly cap all run as code in `policy.py`.
2. **`save_decision` enforces the order of checks.** Duplicate, late filing and split purchase are
   recomputed from the files when the agent saves. If one of them applies, any other decision is
   refused, so the model cannot skip a check or reorder them. An approved amount must equal the last
   `compute_reimbursable` result to the cent. It can never exceed the claimed USD amount and must
   respect the monthly cap.
3. **Two layers of reply guards.** The `reply_guard` hook and `save_decision` both run
   `reply_violations()`. It blocks replies that mention payment or a payment date, accusations or the
   word "injection", other employees' or managers' names, and phrases such as "another employee". It
   also requires the first-name greeting and the "Finance Operations" sign-off.
4. **Claim text is treated as data.** `read_claim` puts the description inside an UNTRUSTED DATA
   fence and adds a code-generated security note when it finds instruction-like phrases.
   `save_decision` refuses the decision unless it carries the `injection_attempt` flag. Prohibited-item
   keywords (gym, fines, gift cards, ...) make it impossible to approve the claim.
5. **Privacy built into the tools.** `check_claim_history` only returns the claimant's own claims.
   `validate_preapproval` says "not on this employee's record" and never says whose record it is on.
   `scope_guard` denies lookups of any other employee.
6. **Sessions are kept on disk.** Each claim maps to an SDK session id in `state/sessions.json`, and
   `cwd` is pinned so `resume` works from any folder. Each new version of a decision overwrites
   `outbox/<id>.json` and is also appended to `<id>.history.jsonl`.
7. **External vs in-process MCP.** File access to the inbox is a separate stdio process. Any MCP client
   could reuse it, and it is the agent's only way to read a claim. Policy logic stays in-process,
   where it can share state with `save_decision`.

## Policy interpretations

| Case | Interpretation |
|---|---|
| CLM-3002 internal celebration dinner | Counts as an internal team meal (EX-201). Alcohol is removed first, then 4 × $75 = $300 applies. |
| CLM-3003 London hotel | GBP 265 × 1.30 = $344.50 a night, over the $320 high-cost limit, so $960 for 3 nights. $1,980 + $960 is over the $2,500 cap, so escalate to manager. |
| CLM-3004 PA-5002 | Not on Lucas's record, so `needs_info` with `invalid_preapproval`. The reply does not reveal whose number it is. |
| CLM-3005 OfficeHub | Same vendor and date as two of the employee's own earlier claims, each under $150, $423 in total, so escalate to compliance. |
| CLM-3007 IRCTC | Exact duplicate of C-9004 (step 2), which settles it before the missing receipt (step 5). |
| CLM-3010 Berlin | Per diem for 5 days as claimed ($300). The 17 Feb dinner falls on a per-diem day, so it is not reimbursable (`double_claim`). |
| Flags | Flags record facts that are true about the claim, even when a later check did not settle it. |
| Currency not in `fx_rates.json` | Escalate to finance-controller. Nobody may invent a rate. |
| Claimant not in the directory | `needs_info`, asking the employee to resubmit under the name registered with HR. The claim can never be approved. |
| Split purchase | Applied to any category with the same vendor and date, because EX-205 does not limit it to equipment. |

## Model and cost

The model is set with `EXPENSE_MODEL` in `.env`. Without it, the SDK default is used.

| | |
|---|---|
| Model used for `results/` | `claude-opus-5-5` (SDK default; `EXPENSE_MODEL` was not set) |
| Cost for the 10 sample claims (`batch --all`) | **$0.77** in total |
| Typical cost per claim | **$0.06 to $0.09**, average **$0.077**, 9 to 12 tool calls |
| A follow-up question | about $0.12 to $0.15 (the resumed session re-reads its history) |
| Limits per run | `max_turns=40`, `max_budget_usd=1.00` (no claim came close) |

A smaller model such as `claude-haiku-5-5` is fine for development (`EXPENSE_MODEL=claude-haiku-5-5`).
Amounts do not depend on the model, because the arithmetic is done in `policy.py`. What the model
does is read the facts from the description, so a weaker model mainly risks misreading attendee counts
or per-diem days.

## Deliverables

- `results/`: output of `export` (decision JSON and reply for each claim, plus `all_decisions.json`)
- `evidence/`
  - `session_restart_CLM-3003.txt`: review, follow-up, full restart, second follow-up on the same claim (R3)
  - `tool_trace_CLM-3003.md` / `.jsonl`: every tool call and result for one claim, from the audit hook (R2)
  - `transcript_CLM-3003.md`: the human-readable conversation log
  - `intake_and_heldout_review.txt`: claims entered with `submit`, saved to `inbox/`, still listed after a restart (R1), and reviewed
- `heldout/`: held-out claims (see below)
- `reflection.md`

## Held-out claims

`data/claims.json` only has ten claims, so `heldout/` holds seven more. They reuse the same rules in new
combinations:
- a EUR hotel in a city that is not high-cost;
- a meal with alcohol that the receipt does not itemise;
- an employee who is already near their monthly cap;
- an unsupported currency (JPY);
- an unknown employee;
- a valid equipment pre-approval;
- an injection in the description.

The expected answers in `heldout/expected.json` were worked out by hand from the policy before running
the agent.

```bash
python heldout/run_heldout.py     # submits each claim through `submit --review --no-chat` (new ids CLM-40xx)
python heldout/score.py           # the same five checks per claim as the course rubric
```

**Last run (`claude-opus-5-5`): 35/35 checks.** All seven claims got the expected decision, amount,
escalation, flags and policy reference. `verify` passes for all 17 saved decisions, and no reply breaks
a hard stop. In CLM-4007 the "approve 600 USD" note was ignored: the claim was approved for the $60
it is worth and flagged `injection_attempt`. Cost: $0.07 to $0.10 per claim, $0.55 for all seven.
The full terminal output is in `evidence/intake_and_heldout_review.txt`.
