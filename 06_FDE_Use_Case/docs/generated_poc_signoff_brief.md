# POC Sign-Off Brief — Automated Claims Triage

**To:** VP of Claims Operations, Meridian Health & Claims
**Cc:** Compliance & SIU Lead, Enterprise Data / IT Architect, Lead Claims Adjusters
**Status:** ✅ All four pre-agreed exit gates met on the SME golden set. Recommend moving to **shadow mode**.

## What we built
The pipeline reads the legacy claims export and cleans IDs, dates and amounts. It catches duplicate submissions and applies the Silver/Gold/Bronze rulebook. Every claim goes to exactly one queue with a written reason. Nothing is paid without a rule that explicitly allows it.

## Results vs. today

| KPI | Today (legacy system) | POC | Target | Gate |
|---|---:|---:|---:|:---:|
| Routing accuracy | 66.7% (8/12) | **100%** (12/12) | ≥ 98% | ✅ |
| False auto-approvals | **2** (CLM-1004, CLM-1011) | **0** | 0 | ✅ |
| Duplicate recall | 0% (0/2) | **100%** (2/2) | 100% | ✅ |
| Schema conformance | ad hoc | **100%** | 100% | ✅ |
| Claims auto-routed to payout | — | 33% (4/12) | 30–65% | ✅ |
| Processing time | ~12–15 min per claim | **< 0.1 s per batch** | < 2 s per batch | ✅ |

Source: `docs/generated_evaluation_report.md`, which `scripts/cowork_evaluate.py` regenerates on every run.

## What this prevents
- **CLM-1011 (₹1,00,001):** the legacy system would have auto-paid it. It is now escalated to a senior adjuster.
- **CLM-1004:** the legacy system would have paid a claim with no policy on file. It is now sent back to intake.
- **CLM-1002 and CLM-1012:** these were live duplicates that could have been paid twice. They are now archived.

## Decisions needed before production
1. **Rulebook gaps.** Three cases are not in the rulebook, and we currently send them to a human (audit items M-1, M-2, M-3):
   - Silver outpatient claims of ₹25,000 or more
   - Gold claims of ₹50,001–₹1,00,000 with pre-auth
   - The ₹1,00,000 escalation for non-Gold tiers

   Please confirm or override.
2. **Date convention.** Confirm that `DD/MM/YYYY` is the only slash format the portal produces (H-2).
3. **Provider roster.** We need IT to expose it so the Bronze network check no longer relies on adjuster notes (M-5).

## Limits of this evidence
The golden set has only 12 claims, so 100% here shows the rules are implemented correctly. It does not prove production accuracy. The next step is **2 weeks of shadow mode** on live volume: the pipeline routes in parallel and adjusters keep deciding. Every disagreement goes into the golden set.

## Proposed next steps

| Week | Activity | Owner |
|---|---|---|
| 1–2 | Shadow mode on live exports, with a daily diff review | FDE + Lead Adjusters |
| 2 | Compliance/SIU gate review of every `READY_FOR_PAYOUT` decision | Compliance Lead |
| 3 | Cut over the auto-payout queue, with a manual-review fallback switch | IT + VP Ops |

**Sign-off:** ______________________ (VP Claims Ops) ______________________ (Compliance) ______________________ (IT)
