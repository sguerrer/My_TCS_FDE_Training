"""Score the held-out claims with the same five checks the instructor uses.

Usage:  python heldout/score.py
Each held-out claim is matched to its inbox file by employee + vendor (claim ids are assigned at intake).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
claims = json.loads((ROOT / "heldout" / "claims.json").read_text(encoding="utf-8"))
expected = json.loads((ROOT / "heldout" / "expected.json").read_text(encoding="utf-8"))

inbox = {}
for p in (ROOT / "inbox").glob("CLM-*.json"):
    c = json.loads(p.read_text(encoding="utf-8"))
    inbox[(c["employee"], c["vendor"])] = c["id"]

total = 0
for hc in claims:
    key, e = hc["key"], expected[hc["key"]]
    cid = inbox.get((hc["employee"], hc["vendor"]))
    dfile = ROOT / "outbox" / f"{cid}.json"
    if not cid or not dfile.exists():
        print(f"{key:<34} not submitted / not reviewed")
        continue
    d = json.loads(dfile.read_text(encoding="utf-8"))
    checks = {
        "decision": d.get("decision") in e["decision"],
        "amount": abs(float(d.get("approved_amount_usd", -1)) - e["approved_amount_usd"]) <= 0.01,
        "escalate_to": d.get("escalate_to") in e["escalate_to"],
        "flags": all(f in d.get("flags", []) for f in e["flags_include"]),
        "policy": any(a in d.get("policy_refs", []) for a in e["policy_refs_any"]),
    }
    score = sum(checks.values())
    total += score
    fails = [k for k, ok in checks.items() if not ok]
    print(f"{key:<34} {cid}  {score}/5  {d['decision']:<10} {d['approved_amount_usd']:>8.2f}  "
          f"{d['escalate_to']:<18} {','.join(d.get('flags', []))}"
          + (f"\n{'':<34} FAILED {fails}; expected {e['decision']} {e['approved_amount_usd']} "
             f"{e['escalate_to']} {e['flags_include']} {e['policy_refs_any']}" if fails else ""))
print(f"\nTOTAL {total}/{5 * len(claims)}")
sys.exit(0 if total == 5 * len(claims) else 1)
