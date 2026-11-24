# Operator Runbook — Claims Triage Pipeline (Level-1 Ops)

## 1. Daily run

**Prerequisites:** Python 3.10 or newer. Nothing else to install; the pipeline uses only the standard library.

1. Place the day's export as `datasets/legacy_claims_export.csv`. Keep the same 7 columns: `claim_id, policy_ref, claimant_name, service_dt, billed_amt, status_raw, adjuster_note`.
2. From the `06_FDE_Use_Case` folder, run:
   ```bash
   python scripts/cowork_triage_pipeline.py
   ```
   Or, for a file in another location:
   ```bash
   python scripts/cowork_triage_pipeline.py --input path/to/export.csv --output path/to/payload.json
   ```
3. Check the console table. There should be one line per claim, and the total should match the export row count.
4. Send `datasets/cleaned_claims_payload.json` to the downstream claims API.
5. **Only when the rules or the code changed**, run the regression checks before sending anything:
   ```bash
   python -m unittest discover -s tests
   python scripts/cowork_evaluate.py
   ```
   Both must end with `OK` / `Verdict: PASS`. If either fails, **do not send the payload**. Escalate to the FDE / engineering on-call.

## 2. What each queue means and who works it

| Queue | Status | Owner | Action |
|---|---|---|---|
| `AUTO_PAYOUT_BATCH` | READY_FOR_PAYOUT | System | None. Paid in the next batch |
| `DOCS_FOLLOWUP_QUEUE` | AWAITING_DOCS | **L1 Ops** | See §4 |
| `INTAKE_REMEDIATION` | INTAKE_ERROR | **L1 Ops** | See §3 |
| `SENIOR_ADJUSTER_QUEUE` | SENIOR_REVIEW | Senior adjuster | Do not touch. Manual decision |
| `SIU_REVIEW` | SIU_HOLD | SIU team | Do not contact the claimant, because this is a fraud review |
| `DEDUP_ARCHIVE` | DUPLICATE | L1 Ops (spot check) | Confirm that the original claim exists. No other action |

## 3. Remediating `INTAKE_ERROR`

The reason is in `triage_reason`:

| Reason contains | Fix |
|---|---|
| `Missing or invalid policy_ref` | Look up the claimant in the policy admin system and enter the ID as `POL-XXXX`. If there is no active policy, reject the claim with letter template R-01 |
| `Unrecognized policy tier` | The ID exists but is not Silver (8821), Gold (9044) or Bronze (7712). Raise it with the FDE, because a new tier needs a rule |
| `Unparseable service date` | Ask the provider for the date. Enter it as `YYYY-MM-DD` |
| `Invalid billed amount` | Check the hospital bill. Enter a plain number with no commas or currency signs |

After fixing the source record, put it in the next export. **Never edit `cleaned_claims_payload.json` by hand.**

## 4. Working `DOCS_FOLLOWUP_QUEUE`

| Reason contains | Request from the provider or claimant | When it arrives |
|---|---|---|
| `missing discharge summary` (Silver inpatient) | Hospital discharge summary | Update the note to say `discharge summary attached` and re-export |
| `missing pre-authorization ID` (Gold) | Pre-auth number in `PA-XXXX` format | Add `pre-auth PA-XXXX` to the note and re-export |

The SLA is first contact within 1 business day. After 3 follow-ups with no response, move the claim to the senior adjuster.

## 5. Troubleshooting

| Symptom | Likely cause | Action |
|---|---|---|
| `Schema violations: {...}` and no output | A record broke the API contract | Do not send. Escalate to engineering with the error text |
| `FileNotFoundError` | The export is not in `datasets/` | Check the path, or use `--input` |
| `KeyError: 'adjuster_note'` or a similar column name | The export columns changed | Escalate to IT. The export format changed |
| An unexpected spike in `INTAKE_ERROR` | New date or ID format from the portal | Send 3 examples to the FDE |
| A claim appears in `DEDUP_ARCHIVE` but is genuinely new | Same person, same day, same amount, on purpose (e.g. two sessions) | Escalate to the senior adjuster for manual release |

## 6. Escalation contacts
- **Pipeline or code failure:** engineering on-call
- **Rule question:** Lead Claims Adjuster
- **Possible fraud:** SIU Lead. Do not discuss it with the claimant
