"""Submit every held-out claim through the normal intake (`submit --review --no-chat`).

Each claim gets a new id (CLM-4001, ...), is saved to inbox/, and is reviewed by the agent.
Usage:  python heldout/run_heldout.py      (then: python heldout/score.py)
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIELDS = ["employee", "expense_date", "category", "vendor", "amount", "currency", "receipt",
          "pre_approval", "description"]

for c in json.loads((ROOT / "heldout" / "claims.json").read_text(encoding="utf-8")):
    cmd = [sys.executable, "-m", "expense_reviewer", "submit", "--review", "--no-chat"]
    for f in FIELDS:
        if c.get(f):
            cmd += [f"--{f.replace('_', '-')}", str(c[f])]
    print(f"\n######## {c['key']}", flush=True)
    print("$ python -m expense_reviewer submit " + " ".join(
        f'--{f.replace("_", "-")} "{c[f]}"' for f in FIELDS if c.get(f)) + " --review --no-chat", flush=True)
    subprocess.run(cmd, cwd=ROOT, check=False)
