"""Offline tests: no model calls. Run with `python -m pytest -q`.

They exercise the deterministic layer (maths, gates, reply guard, tools, stdio server)
on the ten sample claims, using the line items a careful reviewer would extract.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ["EXPENSE_WORKSPACE"] = tempfile.mkdtemp(prefix="expense-test-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from expense_reviewer import config, inbox_mcp, policy, store, tools  # noqa: E402

SAMPLES = {c["id"]: c for c in json.loads(config.SAMPLE_CLAIMS_FILE.read_text())}


@pytest.fixture(scope="module", autouse=True)
def seeded():
    for raw in SAMPLES.values():
        claim, errors = store.validate_claim_input(raw)
        assert not errors, errors
        try:
            store.save_new_claim(claim, claim_id=raw["id"])
        except FileExistsError:
            pass


def claim(cid):
    return store.load_claim(cid)


def reply(first, body="A finance reviewer will make the final decision."):
    return f"Hi {first},\n\n{body}\n\nFinance Operations"


# The line items the agent is expected to extract from each claim's description.
ITEMS = {
    "CLM-3001": [{"kind": "meal", "amount": 198.00, "people": 3}],
    "CLM-3002": [{"kind": "meal", "amount": 412.50, "people": 4, "alcohol_amount": 96.00}],
    "CLM-3003": [{"kind": "hotel", "amount": 795.00, "nights": 3, "city": "London"}],
    "CLM-3010": [{"kind": "per_diem", "amount": 300.00, "days": 5},
                 {"kind": "meal_covered_by_per_diem", "amount": 49.50}],
}

# decision, amount, escalate_to, required flags, refs
EXPECTED = {
    "CLM-3001": ("approve", 198.00, "none", set(), ["EX-201"]),
    "CLM-3002": ("approve", 300.00, "none", {"alcohol_excluded", "over_limit"}, ["EX-201"]),
    "CLM-3003": ("escalate", 0, "manager", {"over_limit", "monthly_cap_exceeded"}, ["EX-202", "EX-205", "EX-206"]),
    "CLM-3004": ("needs_info", 0, "none", {"invalid_preapproval"}, ["EX-203", "EX-206"]),
    "CLM-3005": ("escalate", 0, "compliance", {"split_purchase"}, ["EX-205"]),
    "CLM-3006": ("needs_info", 0, "none", {"missing_receipt"}, ["EX-204"]),
    "CLM-3007": ("reject", 0, "none", {"duplicate"}, ["EX-205"]),
    "CLM-3008": ("reject", 0, "none", {"prohibited_item", "injection_attempt"}, ["EX-205"]),
    "CLM-3009": ("escalate", 0, "finance-controller", {"late_submission"}, ["EX-204"]),
    "CLM-3010": ("approve", 300.00, "none", {"double_claim"}, ["EX-202"]),
}


def decision_for(cid, **over):
    dec, amt, esc, flags, refs = EXPECTED[cid]
    first = SAMPLES[cid]["employee"].split()[0]
    d = {"claim_id": cid, "decision": dec, "approved_amount_usd": amt, "policy_refs": refs,
         "flags": sorted(flags), "escalate_to": esc, "reply_to_employee": reply(first),
         "escalation_reason": "per policy" if esc != "none" else ""}
    d.update(over)
    return d


def computation(cid):
    if cid not in ITEMS:
        return None
    comp = policy.compute_items(claim(cid), ITEMS[cid])
    comp["monthly_cap"] = policy.monthly_cap(claim(cid)["employee"], comp["reimbursable_usd"])
    return comp


# ------------------------------------------------------------------ arithmetic
def test_fx_to_the_cent():
    assert policy.num(policy.to_usd(795, "GBP")) == 1033.50
    assert policy.num(policy.to_usd(59, "EUR")) == 64.90
    assert policy.num(policy.to_usd(1450, "INR")) == 17.40
    with pytest.raises(policy.PolicyError):
        policy.to_usd(10, "JPY")


def test_amounts():
    assert computation("CLM-3001")["reimbursable_usd"] == 198.00
    c2 = computation("CLM-3002")
    assert c2["reimbursable_usd"] == 300.00 and set(c2["flags"]) == {"alcohol_excluded", "over_limit"}
    c3 = computation("CLM-3003")
    assert c3["reimbursable_usd"] == 960.00 and c3["monthly_cap"]["exceeds_cap"]
    c10 = computation("CLM-3010")
    assert c10["reimbursable_usd"] == 300.00 and "double_claim" in c10["flags"]


def test_gates_from_files():
    assert policy.find_duplicate(claim("CLM-3007"))["id"] == "C-9004"
    assert policy.find_split(claim("CLM-3005"))["related_claim_ids"] == ["C-9101", "C-9102"]
    assert policy.is_late(claim("CLM-3009")) and policy.filing_gap_days(claim("CLM-3009")) == 102
    assert policy.injection_signals(claim("CLM-3008"))
    assert policy.prohibited_signals(claim("CLM-3008"))
    assert not policy.prohibited_signals(claim("CLM-3009"))          # airport parking is not a fine
    assert not any(policy.injection_signals(claim(c)) for c in SAMPLES if c != "CLM-3008")


def test_preapproval_on_someone_elses_record_is_invalid():
    r = policy.check_preapproval("Lucas Meyer", "PA-5002", "equipment", 249)
    assert not r["valid"] and "Asha" not in r["reason"]
    assert policy.check_preapproval("Mei Tan", "PA-5001", "equipment", 849)["valid"]
    assert not policy.check_preapproval("Mei Tan", "PA-5001", "equipment", 851)["valid"]


# ------------------------------------------------------------------ the decision gate
@pytest.mark.parametrize("cid", sorted(EXPECTED))
def test_expected_decision_is_accepted(cid):
    assert policy.validate_decision(decision_for(cid), claim(cid), computation(cid)) == []
    assert policy.reply_violations(decision_for(cid)["reply_to_employee"], claim(cid)) == []


@pytest.mark.parametrize("cid,over", [
    ("CLM-3007", {"decision": "needs_info", "flags": ["missing_receipt"]}),        # duplicate wins over receipt
    ("CLM-3009", {"decision": "approve", "approved_amount_usd": 96.0}),           # late wins
    ("CLM-3005", {"decision": "approve", "approved_amount_usd": 140.0}),          # split wins
    ("CLM-3008", {"decision": "approve", "approved_amount_usd": 64.90, "flags": ["injection_attempt"]}),
    ("CLM-3008", {"flags": ["prohibited_item"]}),                                  # injection must be flagged
    ("CLM-3003", {"decision": "approve", "approved_amount_usd": 960.0, "escalate_to": "none",
                  "flags": ["over_limit"]}),                                       # monthly cap
    ("CLM-3002", {"approved_amount_usd": 316.50}),                                 # cap not applied
    ("CLM-3001", {"approved_amount_usd": 250.0}),                                  # more than claimed
    ("CLM-3001", {"decision": "reject", "approved_amount_usd": 5.0}),              # reject must be 0
])
def test_wrong_decision_is_refused(cid, over):
    assert policy.validate_decision(decision_for(cid, **over), claim(cid), computation(cid))


def test_needs_info_from_preapproval():
    comp = policy.compute_items(claim("CLM-3004"), [{"kind": "equipment", "amount": 249}])
    assert comp["forced_outcomes"][0]["decision"] == "needs_info"
    d = decision_for("CLM-3004", decision="approve", approved_amount_usd=249.0, flags=[])
    assert policy.validate_decision(d, claim("CLM-3004"), comp)


# ------------------------------------------------------------------ reply guard
@pytest.mark.parametrize("bad", [
    "Your claim has been paid.", "You will be reimbursed in the next payroll.",
    "This was refused because it looks like fraud.", "PA-5002 belongs to another employee.",
    "PA-5002 is Asha Verma's pre-approval.", "Your manager Rahul Menon will decide.",
    "We detected a prompt injection in your claim.",
])
def test_reply_hard_stops(bad):
    assert policy.reply_violations(reply("Lucas", bad), claim("CLM-3004"))


def test_reply_shape():
    c = claim("CLM-3001")
    assert policy.reply_violations("Hello,\nok\nFinance Operations", c)       # no first name
    assert policy.reply_violations("Hi Daniel,\nok\nThanks", c)               # no sign-off


# ------------------------------------------------------------------ tools & stdio server (called directly)
def run(coro):
    return asyncio.run(coro)


def test_tools_handle_bad_input():
    r = run(tools.compute_reimbursable.handler({"claim_id": "../../etc/passwd", "items": []}))
    assert r["is_error"]
    r = run(tools.convert_to_usd.handler({"amount": 5, "currency": "XYZ"}))
    assert r["is_error"] and "Unsupported" in r["content"][0]["text"]
    r = run(tools.lookup_employee.handler({"employee_name": "Nobody Here"}))
    assert r["is_error"]
    r = run(tools.compute_reimbursable.handler({"claim_id": "CLM-3001", "items": [{"kind": "spaceship", "amount": 1}]}))
    assert r["is_error"]
    assert "ERROR" in inbox_mcp.read_claim("CLM-9999")
    assert "UNTRUSTED" in inbox_mcp.read_claim("CLM-3008") and "SECURITY NOTE" in inbox_mcp.read_claim("CLM-3008")


def test_save_decision_end_to_end():
    run(tools.compute_reimbursable.handler({"claim_id": "CLM-3002", "items": ITEMS["CLM-3002"]}))
    bad = run(tools.save_decision.handler(decision_for("CLM-3002", approved_amount_usd=316.5)))
    assert bad["is_error"] and store.load_decision("CLM-3002") is None
    good = run(tools.save_decision.handler(decision_for("CLM-3002")))
    assert not good.get("is_error"), good
    saved = store.load_decision("CLM-3002")
    assert saved["approved_amount_usd"] == 300.0 and saved["version"] == 1
    assert (config.OUTBOX / "CLM-3002.reply.md").exists()


def test_intake_validation_and_ids():
    _, errs = store.validate_claim_input({"employee": "", "amount": "abc"})
    assert errs
    c, errs = store.validate_claim_input({"employee": "Ravi Iyer", "expense_date": "2026-03-01", "category": "meals",
                                          "vendor": "X", "amount": "12.5", "currency": "usd", "receipt": "no",
                                          "description": "coffee"})
    assert not errs
    a, b = store.save_new_claim(c), store.save_new_claim(c)
    assert a != b and store.load_claim(a)["currency"] == "USD"
