"""Regression tests for the Meridian triage pipeline (Phase 8).

Run from the 06_FDE_Use_Case folder:
    python -m unittest discover -s tests -v
"""

import csv
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR / "scripts"))

from cowork_triage_pipeline import (  # noqa: E402
    DEFAULT_INPUT, extract_signals, normalize_amount, normalize_date,
    normalize_policy_id, run, triage_claim, validate_record,
)

GOLDEN = BASE_DIR / "datasets" / "golden_ground_truth.csv"


def claim(**overrides):
    row = {"claim_id": "CLM-9000", "policy_ref": "POL-9044", "claimant_name": "Test User",
           "service_dt": "2026-10-01", "billed_amt": "10000", "status_raw": "",
           "adjuster_note": "Outpatient visit; pre-auth PA-1234"}
    row.update(overrides)
    return row


class NormalizationTests(unittest.TestCase):
    def test_dates(self):
        for raw in ("2026-10-12", "12/10/2026", "12-Oct-2026", " 2026-10-12 "):
            self.assertEqual(normalize_date(raw), "2026-10-12", raw)
        self.assertIsNone(normalize_date("Oct 12th"))
        self.assertIsNone(normalize_date(""))

    def test_policy_ids(self):
        for raw in ("POL-8821", "pol8821", " pol-8821 ", "POL 8821"):
            self.assertEqual(normalize_policy_id(raw), "POL-8821", raw)
        for raw in ("", "   ", "8821", "POL-88", "XYZ-8821"):
            self.assertIsNone(normalize_policy_id(raw), raw)

    def test_amounts(self):
        self.assertEqual(normalize_amount("42,500.00"), 42500.0)
        self.assertEqual(normalize_amount("₹42500"), 42500.0)
        self.assertIsNone(normalize_amount("abc"))
        self.assertIsNone(normalize_amount("-5"))

    def test_note_signals(self):
        s = extract_signals("Inpatient stay; missing discharge summary; hospital bill attached")
        self.assertEqual((s.care_setting, s.discharge_summary), ("inpatient", "missing"))
        s = extract_signals("Inpatient day-care surgery; discharge summary attached")
        self.assertEqual(s.discharge_summary, "attached")
        self.assertEqual(extract_signals("pre-auth PA-9912 attached").preauth_id, "PA-9912")
        self.assertIsNone(extract_signals("missing pre-authorization ID").preauth_id)
        self.assertTrue(extract_signals("Provider mismatch - out of network").out_of_network)


class RuleTests(unittest.TestCase):
    def status(self, **overrides):
        return triage_claim(claim(**overrides), set())["normalized_status"]

    def test_hard_escalation_boundary(self):
        self.assertEqual(self.status(billed_amt="100000.00", adjuster_note="PA-1"), "AWAITING_DOCS")
        self.assertEqual(self.status(billed_amt="100001.00"), "SENIOR_REVIEW")
        # Applied to every tier, not only Gold (compliance-safe assumption).
        self.assertEqual(self.status(policy_ref="POL-7712", billed_amt="150000",
                                     adjuster_note="in-network"), "SENIOR_REVIEW")

    def test_gold(self):
        self.assertEqual(self.status(billed_amt="50000"), "READY_FOR_PAYOUT")
        self.assertEqual(self.status(billed_amt="50000.01"), "SENIOR_REVIEW")
        self.assertEqual(self.status(adjuster_note="Outpatient MRI; missing pre-authorization ID"), "AWAITING_DOCS")

    def test_silver(self):
        out = dict(policy_ref="POL-8821", adjuster_note="Outpatient consultation")
        self.assertEqual(self.status(billed_amt="24999.99", **out), "READY_FOR_PAYOUT")
        self.assertEqual(self.status(billed_amt="25000", **out), "SENIOR_REVIEW")
        self.assertEqual(self.status(policy_ref="POL-8821", adjuster_note="Inpatient stay"), "AWAITING_DOCS")

    def test_bronze(self):
        self.assertEqual(self.status(policy_ref="POL-7712", adjuster_note="In-network pharmacy"), "READY_FOR_PAYOUT")
        self.assertEqual(self.status(policy_ref="POL-7712", adjuster_note="out-of-network clinic"), "SIU_HOLD")

    def test_intake_gates(self):
        self.assertEqual(self.status(policy_ref=""), "INTAKE_ERROR")
        self.assertEqual(self.status(policy_ref="POL-1111"), "INTAKE_ERROR")
        self.assertEqual(self.status(service_dt="sometime"), "INTAKE_ERROR")
        self.assertEqual(self.status(billed_amt="n/a"), "INTAKE_ERROR")

    def test_cross_format_duplicate(self):
        seen = set()
        first = triage_claim(claim(policy_ref="POL-8821", service_dt="2026-10-12", billed_amt="42500.00"), seen)
        second = triage_claim(claim(claim_id="CLM-9001", policy_ref="pol8821", claimant_name="test  user",
                                    service_dt="12/10/2026", billed_amt="42500"), seen)
        self.assertNotEqual(first["normalized_status"], "DUPLICATE")
        self.assertEqual(second["normalized_status"], "DUPLICATE")


class GoldenSetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        out = Path(cls.tmp.name) / "payload.json"
        start = time.perf_counter()
        run(DEFAULT_INPUT, out)
        cls.elapsed = time.perf_counter() - start
        cls.preds = {p["claim_id"]: p for p in json.loads(out.read_text(encoding="utf-8"))}
        with open(GOLDEN, newline="", encoding="utf-8") as f:
            cls.golden = list(csv.DictReader(f))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_golden_set_100_percent(self):
        for g in self.golden:
            p = self.preds[g["claim_id"]]
            with self.subTest(claim=g["claim_id"]):
                self.assertEqual((p["normalized_status"], p["routing_queue"]),
                                 (g["expected_status"], g["expected_queue"]))

    def test_zero_false_auto_approvals(self):
        expected = {g["claim_id"]: g["expected_status"] for g in self.golden}
        leaks = [c for c, p in self.preds.items()
                 if p["normalized_status"] == "READY_FOR_PAYOUT" and expected[c] != "READY_FOR_PAYOUT"]
        self.assertEqual(leaks, [])

    def test_schema_conformance(self):
        for cid, p in self.preds.items():
            self.assertEqual(validate_record(p), [], cid)

    def test_batch_runtime(self):
        self.assertLess(self.elapsed, 2.0)


if __name__ == "__main__":
    unittest.main()
