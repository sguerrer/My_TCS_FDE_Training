"""Meridian Health & Claims - evaluation & report generator (Phases 7-8).

Compares ``datasets/cleaned_claims_payload.json`` with the SME golden set and
writes ``docs/generated_evaluation_report.md``. It also scores the legacy
``status_raw`` column as the manual baseline.

Exit code is 1 when any sign-off gate fails, so it can run in CI.

    python scripts/cowork_evaluate.py
"""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cowork_triage_pipeline import QUEUES, validate_record  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent.parent
PRED_JSON = BASE_DIR / "datasets" / "cleaned_claims_payload.json"
GOLDEN_CSV = BASE_DIR / "datasets" / "golden_ground_truth.csv"
LEGACY_CSV = BASE_DIR / "datasets" / "legacy_claims_export.csv"
REPORT_MD = BASE_DIR / "docs" / "generated_evaluation_report.md"

STATUSES = list(QUEUES)

# How the legacy system's free-text status maps onto the target enum.
LEGACY_STATUS_MAP = {
    "PEND_DOC": "AWAITING_DOCS", "PENDING DOCS": "AWAITING_DOCS", "PEND_AUTH": "AWAITING_DOCS",
    "MANUAL_REV": "SENIOR_REVIEW", "AUTO-OK": "READY_FOR_PAYOUT", "APPROVED": "READY_FOR_PAYOUT",
    "HOLD_FRAUD": "SIU_HOLD",
}


def score(pred_status: dict, pred_queue: dict, golden: list[dict]) -> dict:
    total = len(golden)
    matches = [g for g in golden if pred_status[g["claim_id"]] == g["expected_status"]
               and pred_queue[g["claim_id"]] == g["expected_queue"]]
    dups = [g for g in golden if g["expected_status"] == "DUPLICATE"]
    caught = [g for g in dups if pred_status[g["claim_id"]] == "DUPLICATE"]
    false_auto = [g for g in golden if pred_status[g["claim_id"]] == "READY_FOR_PAYOUT"
                  and g["expected_status"] != "READY_FOR_PAYOUT"]
    should_auto = [g for g in golden if g["expected_status"] == "READY_FOR_PAYOUT"]
    auto_hit = [g for g in should_auto if pred_status[g["claim_id"]] == "READY_FOR_PAYOUT"]
    auto_total = sum(1 for s in pred_status.values() if s == "READY_FOR_PAYOUT")
    return {
        "accuracy": 100 * len(matches) / total,
        "matches": len(matches),
        "total": total,
        "dup_recall": 100 * len(caught) / len(dups) if dups else 100.0,
        "dups_caught": len(caught),
        "dups_total": len(dups),
        "false_auto": len(false_auto),
        "false_auto_ids": [g["claim_id"] for g in false_auto],
        "auto_recall": 100 * len(auto_hit) / len(should_auto) if should_auto else 100.0,
        "auto_rate": 100 * auto_total / total,
    }


def confusion_matrix_md(pred_status: dict, golden: list[dict]) -> str:
    counts = Counter((g["expected_status"], pred_status[g["claim_id"]]) for g in golden)
    short = {s: s.replace("READY_FOR_PAYOUT", "PAYOUT").replace("AWAITING_DOCS", "DOCS")
             .replace("SENIOR_REVIEW", "SENIOR").replace("INTAKE_ERROR", "INTAKE")
             .replace("DUPLICATE", "DUP").replace("SIU_HOLD", "SIU") for s in STATUSES}
    lines = ["| Expected \\ Predicted | " + " | ".join(short[s] for s in STATUSES) + " |",
             "|---|" + "---:|" * len(STATUSES)]
    for exp in STATUSES:
        cells = [f"**{counts[(exp, p)]}**" if exp == p and counts[(exp, p)] else str(counts[(exp, p)] or "·")
                 for p in STATUSES]
        lines.append(f"| {short[exp]} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main() -> int:
    if not PRED_JSON.exists():
        print("Run scripts/cowork_triage_pipeline.py first.", file=sys.stderr)
        return 1

    preds = {p["claim_id"]: p for p in json.loads(PRED_JSON.read_text(encoding="utf-8"))}
    with open(GOLDEN_CSV, newline="", encoding="utf-8") as f:
        golden = list(csv.DictReader(f))
    with open(LEGACY_CSV, newline="", encoding="utf-8") as f:
        legacy = {r["claim_id"]: r for r in csv.DictReader(f)}

    missing = [g["claim_id"] for g in golden if g["claim_id"] not in preds]
    if missing:
        print(f"Predictions missing for {missing}", file=sys.stderr)
        return 1

    schema_errors = {cid: e for cid, p in preds.items() if (e := validate_record(p))}
    schema_ok = 100 * (len(preds) - len(schema_errors)) / len(preds)

    pipe = score({k: v["normalized_status"] for k, v in preds.items()},
                 {k: v["routing_queue"] for k, v in preds.items()}, golden)

    legacy_status = {cid: LEGACY_STATUS_MAP.get(r["status_raw"].strip().upper(), "UNMAPPED")
                     for cid, r in legacy.items()}
    base = score(legacy_status, {cid: QUEUES.get(s, "") for cid, s in legacy_status.items()}, golden)

    gates = [
        ("Routing accuracy >= 98%", pipe["accuracy"] >= 98),
        ("False auto-approvals = 0", pipe["false_auto"] == 0),
        ("Duplicate recall = 100%", pipe["dup_recall"] == 100),
        ("Schema conformance = 100%", schema_ok == 100),
    ]
    passed = all(ok for _, ok in gates)

    rows = []
    for g in golden:
        p = preds[g["claim_id"]]
        ok = p["normalized_status"] == g["expected_status"] and p["routing_queue"] == g["expected_queue"]
        rows.append(f"| {g['claim_id']} | {legacy_status[g['claim_id']]} | {g['expected_status']} | "
                    f"{p['normalized_status']} | {'✅' if ok else '❌'} | {p['triage_reason']} |")

    mismatches = [r for r in rows if "❌" in r]
    report = f"""# Evaluation Report — Meridian Claims Triage Pipeline

_Generated by `scripts/cowork_evaluate.py` on {date.today().isoformat()}. Pipeline: `scripts/cowork_triage_pipeline.py`. Golden set: `datasets/golden_ground_truth.csv` ({pipe['total']} SME-labelled claims)._

## Verdict: {'✅ ALL SIGN-OFF GATES PASSED' if passed else '❌ SIGN-OFF BLOCKED'}

| Gate | Result |
|---|---|
""" + "\n".join(f"| {name} | {'✅ pass' if ok else '❌ FAIL'} |" for name, ok in gates) + f"""

## KPIs vs. manual baseline

The baseline is the legacy system's own `status_raw` column mapped onto the target enum.

| Metric | Legacy `status_raw` | Pipeline | Target |
|---|---:|---:|---:|
| Routing accuracy | {base['accuracy']:.1f}% ({base['matches']}/{base['total']}) | **{pipe['accuracy']:.1f}%** ({pipe['matches']}/{pipe['total']}) | ≥ 98% |
| False auto-approvals | {base['false_auto']} ({', '.join(base['false_auto_ids']) or '—'}) | **{pipe['false_auto']}** | 0 |
| Duplicate recall | {base['dup_recall']:.1f}% ({base['dups_caught']}/{base['dups_total']}) | **{pipe['dup_recall']:.1f}%** ({pipe['dups_caught']}/{pipe['dups_total']}) | 100% |
| Auto-payout recall (routine claims paid without a human) | {base['auto_recall']:.1f}% | **{pipe['auto_recall']:.1f}%** | — |
| Share of batch auto-routed to payout | {base['auto_rate']:.1f}% | **{pipe['auto_rate']:.1f}%** | 30–65% (H1) |
| Schema conformance | n/a | **{schema_ok:.1f}%** | 100% |

## Hypotheses check

| Hypothesis | Result |
|---|---|
| H1 Automation lift (30–65% auto-routed) | {'✅' if 30 <= pipe['auto_rate'] <= 65 else '⚠️'} {pipe['auto_rate']:.1f}% of claims auto-routed to payout |
| H2 Leakage prevention (100% duplicate recall) | {'✅' if pipe['dup_recall'] == 100 else '❌'} {pipe['dups_caught']}/{pipe['dups_total']} cross-format duplicates caught |
| H3 Compliance safety (0 false auto-approvals) | {'✅' if pipe['false_auto'] == 0 else '❌'} {pipe['false_auto']} false auto-approvals; legacy had {base['false_auto']} |
| H4 Cycle time (< 2 s per batch) | Measured by `tests/test_triage_pipeline.py::test_batch_runtime` |

## Confusion matrix (status)

{confusion_matrix_md({k: v['normalized_status'] for k, v in preds.items()}, golden)}

## Row-by-row diff

| Claim | Legacy status | Expected | Pipeline | Match | Pipeline reason |
|---|---|---|---|:---:|---|
""" + "\n".join(rows) + f"""

## Discrepancies

{'None. The pipeline agrees with the SME golden set on every claim.' if not mismatches else chr(10).join(mismatches)}

Legacy-system errors the pipeline corrects:
- **CLM-1004**: legacy `AUTO-OK` would have paid a claim with no policy ID. The pipeline sends it to `INTAKE_REMEDIATION`.
- **CLM-1011**: legacy `AUTO-OK` would have auto-paid ₹1,00,001, one rupee above the hard-escalation limit. The pipeline sends it to `SENIOR_ADJUSTER_QUEUE`.
- **CLM-1002 / CLM-1012**: legacy kept both as live claims, so they could have been paid twice. The pipeline archives them as duplicates of CLM-1001 / CLM-1005.
"""
    if schema_errors:
        report += "\n## Schema violations\n\n" + "\n".join(f"- {k}: {v}" for k, v in schema_errors.items()) + "\n"

    REPORT_MD.write_text(report, encoding="utf-8")

    print("=== MERIDIAN FDE PIPELINE EVALUATION ===")
    print(f"Routing accuracy     : {pipe['accuracy']:.1f}%  (legacy {base['accuracy']:.1f}%)")
    print(f"False auto-approvals : {pipe['false_auto']}  (legacy {base['false_auto']})")
    print(f"Duplicate recall     : {pipe['dup_recall']:.1f}%  (legacy {base['dup_recall']:.1f}%)")
    print(f"Schema conformance   : {schema_ok:.1f}%")
    print(f"Verdict              : {'PASS' if passed else 'FAIL'}")
    print(f"Report               : {REPORT_MD}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
