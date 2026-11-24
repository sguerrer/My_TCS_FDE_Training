# My Solution — Meridian FDE Use Case

The pipeline, evaluation and tests are built from the instructions in `docs/03_claude_cowork_prompts.md`, phase by phase.

## Result

| Metric | Legacy `status_raw` | My pipeline | Target |
|---|---:|---:|---:|
| Routing accuracy | 66.7% | **100%** (12/12) | ≥ 98% |
| False auto-approvals | 2 | **0** | 0 |
| Duplicate recall | 0% | **100%** (2/2) | 100% |
| Schema conformance | — | **100%** | 100% |

## Deliverables by phase

| Phase | Deliverable |
|---|---|
| 1–3 Discovery & profiling | [docs/generated_discovery_audit.md](docs/generated_discovery_audit.md) |
| 4–6 ELT, features, rules engine | [scripts/cowork_triage_pipeline.py](scripts/cowork_triage_pipeline.py) → `datasets/cleaned_claims_payload.json` |
| 7 Evaluation | [scripts/cowork_evaluate.py](scripts/cowork_evaluate.py) → [docs/generated_evaluation_report.md](docs/generated_evaluation_report.md) |
| 8 Regression tests (CI-ready) | [tests/test_triage_pipeline.py](tests/test_triage_pipeline.py): 14 tests |
| 9 POC sign-off | [docs/generated_poc_signoff_brief.md](docs/generated_poc_signoff_brief.md) |
| 10 Handoff & product feedback | [docs/generated_operator_runbook.md](docs/generated_operator_runbook.md), [docs/generated_product_feedback_memo.md](docs/generated_product_feedback_memo.md) |

## How to run

```bash
cd 06_FDE_Use_Case
python scripts/cowork_triage_pipeline.py      # writes datasets/cleaned_claims_payload.json
python scripts/cowork_evaluate.py             # writes docs/generated_evaluation_report.md; exit 1 if a gate fails
python scripts/evaluate_pipeline.py           # original instructor evaluator, same result
python -m unittest discover -s tests -v       # 14 regression tests
```

## What I changed compared with `reference_triage_pipeline.py`

- **Fail-safe quarantine.** An unparseable date or invalid amount goes to `INTAKE_ERROR`. The reference script passed the raw value through.
- **Negation-aware note parsing.** "missing discharge summary" and "discharge summary attached" are told apart explicitly. Pre-auth must match `PA-XXXX`.
- **Hard ₹1,00,000 escalation applied to all tiers.** The rulebook only states it under Gold. Applying it everywhere is the safer choice, and it is flagged for SME confirmation.
- **Rulebook gaps go to `SENIOR_REVIEW`.** Examples are Silver outpatient claims of ₹25,000 or more and Gold claims of ₹50,000–₹1,00,000. They never auto-pay.
- **Schema validation** before writing the payload. The run fails loudly on any violation.
- **Legacy baseline in the evaluation.** It shows the legacy system would have paid CLM-1004 and CLM-1011.
- A single `status → queue` map, so a status can never be paired with the wrong queue.
