"""Meridian Health & Claims - claims triage pipeline (Phases 4-6).

Reads the legacy CSV export, normalizes it, applies the global gates and the
Silver/Gold/Bronze tier rules from ``policy_rules.md`` and writes a JSON payload
that matches ``target_schema.json``.

Design principles
-----------------
* Deterministic: same input -> same output, no LLM calls in the payout path.
* Fail-safe: anything the rulebook does not explicitly allow to auto-pay is
  routed to a human queue (never to ``AUTO_PAYOUT_BATCH``).
* Explainable: every record carries a ``triage_reason``.

Usage
-----
    python scripts/cowork_triage_pipeline.py
    python scripts/cowork_triage_pipeline.py --input other.csv --output out.json
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_INPUT = BASE_DIR / "datasets" / "legacy_claims_export.csv"
DEFAULT_OUTPUT = BASE_DIR / "datasets" / "cleaned_claims_payload.json"

# --- Business constants (policy_rules.md v2.4) -------------------------------
SILVER, GOLD, BRONZE = "POL-8821", "POL-9044", "POL-7712"
SILVER_OUTPATIENT_LIMIT = 25_000        # auto-approve strictly below
GOLD_AUTO_LIMIT = 50_000                # auto-approve up to and including
HARD_ESCALATION_LIMIT = 100_000         # strictly above -> senior review

DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y")

# status -> routing queue (single source of truth)
QUEUES = {
    "READY_FOR_PAYOUT": "AUTO_PAYOUT_BATCH",
    "AWAITING_DOCS": "DOCS_FOLLOWUP_QUEUE",
    "SENIOR_REVIEW": "SENIOR_ADJUSTER_QUEUE",
    "SIU_HOLD": "SIU_REVIEW",
    "INTAKE_ERROR": "INTAKE_REMEDIATION",
    "DUPLICATE": "DEDUP_ARCHIVE",
}

PREAUTH_RE = re.compile(r"\bPA-(\d{4})\b", re.IGNORECASE)
OUT_OF_NETWORK_RE = re.compile(r"out[\s-]+of[\s-]+network|provider\s+mismatch", re.IGNORECASE)
DISCHARGE_MISSING_RE = re.compile(
    r"(missing|no|without|pending)\s+discharge\s+summary|discharge\s+summary\s+(missing|pending|not\s+attached)",
    re.IGNORECASE,
)
DISCHARGE_ATTACHED_RE = re.compile(r"discharge\s+summary\s+(attached|received|provided)", re.IGNORECASE)


# --- Normalization (Phase 4) -------------------------------------------------
def normalize_date(raw: str) -> str | None:
    """Return an ISO-8601 date, or None if the value matches no known format."""
    raw = (raw or "").strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def normalize_policy_id(raw: str) -> str | None:
    """'pol8821', ' POL 8821 ', 'POL-8821' -> 'POL-8821'. Invalid/empty -> None."""
    cleaned = re.sub(r"[\s_]", "", (raw or "")).upper()
    match = re.fullmatch(r"POL-?(\d{4})", cleaned)
    return f"POL-{match.group(1)}" if match else None


def normalize_amount(raw: str) -> float | None:
    """'42500', '42,500.00', '₹42500' -> 42500.0. Invalid/negative -> None."""
    cleaned = re.sub(r"[₹,\s]|INR", "", (raw or ""), flags=re.IGNORECASE)
    try:
        value = round(float(cleaned), 2)
    except ValueError:
        return None
    return value if value >= 0 else None


def normalize_name(raw: str) -> str:
    return " ".join((raw or "").split())


# --- Feature engineering (Phase 5) -------------------------------------------
@dataclass(frozen=True)
class NoteSignals:
    care_setting: str        # "inpatient" | "outpatient" | "unknown"
    discharge_summary: str   # "attached" | "missing" | "unknown"
    preauth_id: str | None   # "PA-9912" or None
    out_of_network: bool


def extract_signals(note: str) -> NoteSignals:
    note = note or ""
    lowered = note.lower()
    if "inpatient" in lowered:
        care = "inpatient"
    elif "outpatient" in lowered:
        care = "outpatient"
    else:
        care = "unknown"

    if DISCHARGE_MISSING_RE.search(note):
        discharge = "missing"
    elif DISCHARGE_ATTACHED_RE.search(note):
        discharge = "attached"
    else:
        discharge = "unknown"

    preauth = PREAUTH_RE.search(note)
    return NoteSignals(
        care_setting=care,
        discharge_summary=discharge,
        preauth_id=f"PA-{preauth.group(1)}" if preauth else None,
        out_of_network=bool(OUT_OF_NETWORK_RE.search(note)),
    )


def dedup_key(policy_id: str, claimant: str, service_date: str, amount: float) -> tuple:
    return (policy_id, claimant.casefold(), service_date, round(amount, 2))


# --- Rules engine (Phase 6) --------------------------------------------------
def apply_tier_rules(policy_id: str, amount: float, s: NoteSignals) -> tuple[str, str]:
    """Return (status, reason) for a claim that already passed the global gates."""
    if policy_id == SILVER:
        if s.care_setting == "inpatient":
            if s.discharge_summary == "attached":
                return "READY_FOR_PAYOUT", "Silver inpatient claim with discharge summary attached"
            return "AWAITING_DOCS", "Silver inpatient claim missing discharge summary"
        if s.care_setting == "outpatient" and amount < SILVER_OUTPATIENT_LIMIT:
            return "READY_FOR_PAYOUT", f"Silver outpatient claim < INR {SILVER_OUTPATIENT_LIMIT:,}"
        # Rulebook gap: outpatient >= 25k or unknown care setting -> human review.
        return "SENIOR_REVIEW", "Silver claim outside auto-approval criteria (outpatient >= INR 25,000 or care setting unknown)"

    if policy_id == GOLD:
        if not s.preauth_id:
            return "AWAITING_DOCS", "Gold claim missing pre-authorization ID"
        if amount <= GOLD_AUTO_LIMIT:
            return "READY_FOR_PAYOUT", f"Gold claim <= INR {GOLD_AUTO_LIMIT:,} with valid pre-auth {s.preauth_id}"
        # Rulebook gap: 50k-100k with pre-auth is not covered -> human review.
        return "SENIOR_REVIEW", f"Gold claim between INR {GOLD_AUTO_LIMIT:,} and {HARD_ESCALATION_LIMIT:,} (pre-auth {s.preauth_id})"

    if policy_id == BRONZE:
        if s.out_of_network:
            return "SIU_HOLD", "Bronze policy out-of-network / provider mismatch flag"
        return "READY_FOR_PAYOUT", "Bronze in-network claim"

    return "INTAKE_ERROR", f"Unrecognized policy tier {policy_id}"


def triage_claim(row: dict, seen_keys: set) -> dict:
    claim_id = (row.get("claim_id") or "").strip().upper()
    claimant = normalize_name(row.get("claimant_name", ""))
    raw_date = (row.get("service_dt") or "").strip()
    service_date = normalize_date(raw_date)
    amount = normalize_amount(row.get("billed_amt", ""))
    policy_id = normalize_policy_id(row.get("policy_ref", ""))

    def record(status: str, reason: str) -> dict:
        return {
            "claim_id": claim_id,
            "policy_id": policy_id,
            "claimant_name": claimant,
            "service_date": service_date or raw_date,
            "amount_inr": amount if amount is not None else 0.0,
            "normalized_status": status,
            "routing_queue": QUEUES[status],
            "triage_reason": reason,
        }

    # Global gate 1: intake quality (missing policy ID, then unusable date/amount)
    if not policy_id:
        return record("INTAKE_ERROR", "Missing or invalid policy_ref (expected POL-XXXX)")
    if service_date is None:
        return record("INTAKE_ERROR", f"Unparseable service date '{raw_date}'")
    if amount is None:
        return record("INTAKE_ERROR", f"Invalid billed amount '{row.get('billed_amt', '')}'")

    # Global gate 2: composite duplicate detection (first occurrence wins)
    key = dedup_key(policy_id, claimant, service_date, amount)
    if key in seen_keys:
        return record("DUPLICATE", "Composite match on (policy_id, claimant_name, service_date, amount_inr)")
    seen_keys.add(key)

    # Hard escalation: never auto-pay a single claim above INR 1,00,000.
    # The rulebook states it under Gold; applied to every tier as a
    # compliance-safe assumption (see generated_discovery_audit.md, M-3).
    if amount > HARD_ESCALATION_LIMIT:
        return record("SENIOR_REVIEW", f"Claim INR {amount:,.2f} exceeds hard escalation limit INR {HARD_ESCALATION_LIMIT:,}")

    status, reason = apply_tier_rules(policy_id, amount, extract_signals(row.get("adjuster_note", "")))
    return record(status, reason)


# --- Schema validation -------------------------------------------------------
SCHEMA_KEYS = ["claim_id", "policy_id", "claimant_name", "service_date", "amount_inr",
               "normalized_status", "routing_queue", "triage_reason"]


def validate_record(rec: dict) -> list[str]:
    """Return a list of schema violations for one payload record (empty = valid)."""
    errors = []
    if list(rec.keys()) != SCHEMA_KEYS:
        errors.append(f"keys {list(rec.keys())} != {SCHEMA_KEYS}")
    if not re.fullmatch(r"CLM-\d{4}", str(rec.get("claim_id"))):
        errors.append("claim_id must be CLM-XXXX")
    if rec.get("policy_id") is not None and not re.fullmatch(r"POL-\d{4}", str(rec["policy_id"])):
        errors.append("policy_id must be POL-XXXX or null")
    if not isinstance(rec.get("claimant_name"), str) or not rec["claimant_name"]:
        errors.append("claimant_name must be a non-empty string")
    if rec.get("normalized_status") != "INTAKE_ERROR" and normalize_date(str(rec.get("service_date"))) != rec.get("service_date"):
        errors.append("service_date must be ISO-8601 YYYY-MM-DD")
    if not isinstance(rec.get("amount_inr"), (int, float)) or isinstance(rec.get("amount_inr"), bool):
        errors.append("amount_inr must be a number")
    if rec.get("normalized_status") not in QUEUES:
        errors.append(f"normalized_status {rec.get('normalized_status')} not in enum")
    elif rec.get("routing_queue") != QUEUES[rec["normalized_status"]]:
        errors.append("routing_queue does not match normalized_status")
    if not rec.get("triage_reason"):
        errors.append("triage_reason must be non-empty")
    return errors


def run(input_csv: Path, output_json: Path) -> list[dict]:
    seen: set = set()
    with open(input_csv, newline="", encoding="utf-8") as f:
        results = [triage_claim(row, seen) for row in csv.DictReader(f)]

    violations = {r["claim_id"]: e for r in results if (e := validate_record(r))}
    if violations:
        raise ValueError(f"Schema violations: {violations}")

    output_json.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Meridian claims triage pipeline")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)

    results = run(args.input, args.output)
    print(f"Processed {len(results)} claims -> {args.output}")
    print(f"{'claim_id':<10} {'status':<17} {'queue':<22} reason")
    for r in results:
        print(f"{r['claim_id']:<10} {r['normalized_status']:<17} {r['routing_queue']:<22} {r['triage_reason']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
