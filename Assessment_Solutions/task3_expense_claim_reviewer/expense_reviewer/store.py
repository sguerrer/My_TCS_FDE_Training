"""File storage: claims in inbox/, decisions in outbox/, session ids and computations in state/.

Everything is a plain file so it survives restarts and can be inspected by hand.
No front-end or agent code lives here.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from . import config

CLAIM_ID_RE = re.compile(r"^CLM-\d{4,6}$")
FIRST_NEW_ID = 4001          # sample claims use CLM-3001..3010; new ones start after


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def valid_claim_id(claim_id: Any) -> bool:
    """Also the path-traversal guard: only CLM-#### can ever become a file name."""
    return isinstance(claim_id, str) and bool(CLAIM_ID_RE.match(claim_id.strip()))


def _read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def _write_json(path: Path, data: Any) -> None:
    """Write via a temp file + rename, so a crash never leaves half a file behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


# ------------------------------------------------------------------ reference data
def employees() -> dict[str, dict]:
    return _read_json(config.EMPLOYEES_FILE, {})


def find_employee(name: str) -> tuple[str, dict] | None:
    """(canonical name, record), matching the full name case-insensitively."""
    wanted = " ".join(str(name or "").split()).casefold()
    for full, rec in employees().items():
        if full.casefold() == wanted:
            return full, rec
    return None


def past_claims() -> list[dict]:
    return _read_json(config.PAST_CLAIMS_FILE, [])


def fx_rates() -> dict[str, float]:
    return {k: v for k, v in _read_json(config.FX_FILE, {}).items() if not k.startswith("_")}


# ------------------------------------------------------------------ intake validation
REQUIRED = ["employee", "expense_date", "category", "vendor", "amount", "currency",
            "receipt", "description"]


def validate_claim_input(raw: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Clean a user-entered claim. Returns (claim, errors); the claim is only saved if errors is empty.

    Intake only checks FORM (types, formats, required fields). Whether the claim is
    reimbursable is the agent's job; e.g. an unsupported currency is accepted here.
    """
    errors: list[str] = []
    c: dict[str, Any] = {}
    for key in REQUIRED:
        val = raw.get(key)
        if val is None or (isinstance(val, str) and not val.strip()):
            errors.append(f"'{key}' is required.")
    if errors:
        return c, errors

    c["employee"] = " ".join(str(raw["employee"]).split())
    try:
        exp = date.fromisoformat(str(raw["expense_date"]).strip())
        c["expense_date"] = exp.isoformat()
        if exp > date.today():
            errors.append("expense_date is in the future.")
    except ValueError:
        errors.append("expense_date must be YYYY-MM-DD.")
    c["category"] = str(raw["category"]).strip().lower()
    c["vendor"] = str(raw["vendor"]).strip()
    try:
        amount = round(float(raw["amount"]), 2)
        if amount <= 0:
            errors.append("amount must be greater than zero.")
        c["amount"] = amount
    except (TypeError, ValueError):
        errors.append("amount must be a number.")
    cur = str(raw["currency"]).strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", cur):
        errors.append("currency must be a 3-letter code such as USD, EUR, GBP.")
    c["currency"] = cur
    receipt = str(raw["receipt"]).strip().lower()
    if receipt in ("yes", "y", "true", "attached"):
        c["receipt"] = "attached"
    elif receipt in ("no", "n", "false", "missing"):
        c["receipt"] = "missing"
    else:
        errors.append("receipt must be yes/attached or no/missing.")
    pa = raw.get("pre_approval")
    c["pre_approval"] = str(pa).strip().upper() if pa and str(pa).strip() else None
    c["description"] = str(raw["description"]).strip()[:4000]
    sub = raw.get("submitted_at")
    c["submitted_at"] = str(sub) if sub else now_iso()
    return c, errors


# ------------------------------------------------------------------ inbox
def claim_path(claim_id: str) -> Path:
    return config.INBOX / f"{claim_id}.json"


def _next_id() -> int:
    nums = [int(p.stem.split("-")[1]) for p in config.INBOX.glob("CLM-*.json") if valid_claim_id(p.stem)]
    return max([FIRST_NEW_ID - 1, *nums]) + 1


def save_new_claim(claim: dict[str, Any], claim_id: str | None = None) -> str:
    """Write the claim as inbox/<id>.json. Exclusive create: an existing claim is never overwritten."""
    config.ensure_dirs()
    if claim_id is not None:
        if not valid_claim_id(claim_id):
            raise ValueError(f"invalid claim id {claim_id!r}")
        candidates = [claim_id]
    else:
        start = _next_id()
        candidates = [f"CLM-{n}" for n in range(start, start + 50)]
    for cid in candidates:
        record = {"id": cid, **{k: v for k, v in claim.items() if k != "id"},
                  "saved_at": now_iso()}
        try:
            with claim_path(cid).open("x", encoding="utf-8") as fh:
                fh.write(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
            return cid
        except FileExistsError:
            if claim_id is not None:
                raise
    raise RuntimeError("could not allocate a claim id")


def load_claim(claim_id: str) -> dict[str, Any] | None:
    if not valid_claim_id(claim_id):
        return None
    return _read_json(claim_path(claim_id.strip()))


def list_claims() -> list[dict[str, Any]]:
    config.ensure_dirs()
    rows = []
    for p in sorted(config.INBOX.glob("CLM-*.json")):
        c = _read_json(p, {})
        d = load_decision(p.stem)
        rows.append({**c, "status": "reviewed" if d else "pending",
                     "decision": (d or {}).get("decision")})
    return rows


# ------------------------------------------------------------------ outbox
def decision_path(claim_id: str) -> Path:
    return config.OUTBOX / f"{claim_id}.json"


def load_decision(claim_id: str) -> dict[str, Any] | None:
    if not valid_claim_id(claim_id):
        return None
    return _read_json(decision_path(claim_id))


def save_decision(decision: dict[str, Any]) -> Path:
    """Overwrite the current decision, keep every version in a history file, write the reply as .md."""
    cid = decision["claim_id"]
    previous = load_decision(cid)
    version = (previous or {}).get("version", 0) + 1
    record = {**decision, "version": version, "saved_at": now_iso()}
    _write_json(decision_path(cid), record)
    with (config.OUTBOX / f"{cid}.history.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    (config.OUTBOX / f"{cid}.reply.md").write_text(record["reply_to_employee"].strip() + "\n",
                                                   encoding="utf-8")
    return decision_path(cid)


# ------------------------------------------------------------------ state
def save_computation(claim_id: str, comp: dict[str, Any]) -> None:
    _write_json(config.COMPUTATIONS / f"{claim_id}.json", comp)


def load_computation(claim_id: str) -> dict[str, Any] | None:
    return _read_json(config.COMPUTATIONS / f"{claim_id}.json")


def remember_session(claim_id: str, session_id: str) -> None:
    config.ensure_dirs()
    data = _read_json(config.SESSIONS_FILE, {})
    data[claim_id] = session_id
    _write_json(config.SESSIONS_FILE, data)


def session_for(claim_id: str) -> str | None:
    return _read_json(config.SESSIONS_FILE, {}).get(claim_id)
