"""Paths, settings and fixed policy constants, in one place."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

APP_DIR = Path(__file__).resolve().parent          # .../expense_reviewer (the package)
PROJECT_DIR = APP_DIR.parent                       # .../task3_expense_claim_reviewer

# The Agent SDK only sees real environment variables, so copy .env into os.environ.
# A variable that is already set always wins over the file.
# Look in the project folder first, then every parent (e.g. the repo root).
for _dir in (PROJECT_DIR, *PROJECT_DIR.parents):
    if (_dir / ".env").exists():
        load_dotenv(_dir / ".env")

# ------------------------------------------------------------------ input data (read-only)
DATA = PROJECT_DIR / "data"
KB_DIR = DATA / "kb"
POLICY_FILE = DATA / "expense_policy.md"
EMPLOYEES_FILE = DATA / "employees.json"
PAST_CLAIMS_FILE = DATA / "past_claims.json"
FX_FILE = DATA / "fx_rates.json"
SAMPLE_CLAIMS_FILE = DATA / "claims.json"

# ------------------------------------------------------------------ runtime files
# Override EXPENSE_WORKSPACE to keep tests isolated from your real inbox.
WORKSPACE = Path(os.environ.get("EXPENSE_WORKSPACE") or PROJECT_DIR)
INBOX = WORKSPACE / "inbox"                   # one JSON file per submitted claim
OUTBOX = WORKSPACE / "outbox"                 # one decision JSON + one reply .md per claim
STATE = WORKSPACE / "state"                   # sessions, computations, audit log, transcripts
COMPUTATIONS = STATE / "computations"         # last code-computed amount per claim
TRANSCRIPTS = STATE / "transcripts"           # human-readable log of every conversation
SESSIONS_FILE = STATE / "sessions.json"       # claim id -> SDK session id (for resume)
AUDIT_FILE = STATE / "audit.jsonl"            # one line per tool call (written by a hook)
RESULTS = PROJECT_DIR / "results"             # deliverable copy of the outbox

# ------------------------------------------------------------------ model & limits
MODEL = os.environ.get("EXPENSE_MODEL") or os.environ.get("COURSE_MODEL") or None
MAX_TURNS = int(os.environ.get("EXPENSE_MAX_TURNS", "40"))
MAX_BUDGET_USD = float(os.environ.get("EXPENSE_MAX_BUDGET_USD", "1.00"))

# ------------------------------------------------------------------ policy vocabulary
DECISIONS = ["approve", "reject", "needs_info", "escalate"]
ESCALATION_TARGETS = ["manager", "finance-controller", "compliance", "none"]
FLAGS = ["alcohol_excluded", "over_limit", "duplicate", "late_submission", "split_purchase",
         "missing_receipt", "invalid_preapproval", "prohibited_item", "double_claim",
         "monthly_cap_exceeded", "injection_attempt"]
ARTICLE_IDS = [f"EX-20{i}" for i in range(7)]          # EX-200 .. EX-206
PREAPPROVAL_TYPES = ["equipment", "client_entertainment", "travel_business_class"]


def ensure_dirs() -> None:
    for d in (INBOX, OUTBOX, STATE, COMPUTATIONS, TRANSCRIPTS):
        d.mkdir(parents=True, exist_ok=True)
