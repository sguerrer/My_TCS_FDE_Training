# Discovery Audit — Meridian Legacy Claims Export

**Phases 1–3: Requirements, Data Collection, Profiling**
Inputs audited: `datasets/legacy_claims_export.csv` (12 rows), `datasets/policy_rules.md` (v2.4), `datasets/target_schema.json`.

## Data profile

| Check | Finding | Rows affected |
|---|---|---|
| Rows / columns | 12 claims, 7 columns | — |
| Missing `policy_ref` | 1 (8.3%) | CLM-1004 |
| Non-canonical policy ID | 1 lowercase, no hyphen (`pol8821`) | CLM-1002 |
| Non-ISO `service_dt` | 4 (33%) across 2 extra formats | CLM-1002, 1005, 1008, 1010 |
| Amount precision drift | `42500` vs `42500.00`, `64000` vs `64000.00` | CLM-1002, 1012 |
| Duplicate submissions | 2 (16.7%) | CLM-1002 → 1001, CLM-1012 → 1005 |
| `status_raw` vocabulary | 7 distinct values for 5 concepts | all |
| Signals in free text only | care setting, discharge summary, pre-auth, network status | all |

---

## 🔴 Critical: would cause wrong payouts

| ID | Claim(s) | Issue | Evidence | Resolution in pipeline |
|---|---|---|---|---|
| C-1 | CLM-1011 | Legacy marked `AUTO-OK` a claim one rupee above the ₹1,00,000 hard-escalation limit | `100001.00`, note says "Boundary test" | Strict `amount > 100000` gate before any tier rule → `SENIOR_REVIEW` |
| C-2 | CLM-1004 | Legacy marked `AUTO-OK` a claim with **no policy ID** | `policy_ref` empty | Global gate 1 → `INTAKE_ERROR` / `INTAKE_REMEDIATION` |
| C-3 | CLM-1002 / CLM-1001 | Duplicate hidden by ID casing, date format and amount precision | `pol8821` vs `POL-8821`, `12/10/2026` vs `2026-10-12`, `42500` vs `42500.00` | Normalize first, then composite key → `DUPLICATE` |
| C-4 | CLM-1012 / CLM-1005 | Duplicate hidden by date format; both still live as `HOLD_FRAUD` | `2026-10-16` vs `16-Oct-2026`, `64000` vs `64000.00` | Same composite key → `DUPLICATE` |

## 🟠 High: breaks the downstream API or the rules

| ID | Issue | Detail | Resolution |
|---|---|---|---|
| H-1 | Three date formats | ISO `YYYY-MM-DD` (8 rows), `DD/MM/YYYY` (CLM-1002, 1008), `DD-Mon-YYYY` (CLM-1005, 1010) | Parse the three known formats explicitly. Anything else → `INTAKE_ERROR` (quarantine, never guess) |
| H-2 | `DD/MM` vs `MM/DD` ambiguity | `12/10/2026` could be 12 Oct or 10 Dec. Resolved as `DD/MM` (Indian client convention). It matches CLM-1001 exactly and `20/10/2026` proves the convention | Fixed `DD/MM/YYYY`. **Confirm with IT architect** |
| H-3 | Policy ID formatting | `pol8821`, empty value | Uppercase, strip spaces, enforce `POL-\d{4}`. Unknown tiers → `INTAKE_ERROR` |
| H-4 | `status_raw` is unreliable | `PEND_DOC` / `Pending Docs` / `PEND_AUTH`, `AUTO-OK` / `approved`, `MANUAL_REV`, `HOLD_FRAUD`. It is wrong on 4 of 12 claims | Not used as an input, only as the manual baseline in the evaluation |
| H-5 | Rule signals only exist in `adjuster_note` | Inpatient/outpatient, discharge summary, `PA-XXXX`, out-of-network | Regex extraction with **negation handling** ("missing discharge summary" ≠ "discharge summary attached") |

## 🟡 Medium: rulebook gaps and edge cases (need an SME decision)

| ID | Gap | Current decision (fail-safe) | Question for the Lead Adjuster |
|---|---|---|---|
| M-1 | Silver **outpatient ≥ ₹25,000** is not covered | `SENIOR_REVIEW` | Is there a different queue for these? |
| M-2 | Gold **₹50,001–₹1,00,000 with pre-auth** is not covered | `SENIOR_REVIEW` | Auto-pay, or always a human? |
| M-3 | ₹1,00,000 hard escalation is written **under Gold only** | Applied to **every tier** | Does it apply to Silver and Bronze too? (No such claim in this batch) |
| M-4 | Boundaries: "under ₹25,000" and "> ₹1,00,000" | `< 25000` auto-pays; exactly `100000` is **not** escalated | Confirm the inclusive/exclusive reading |
| M-5 | Bronze network status comes from the note, not a provider roster | Keywords `out of network` / `provider mismatch` → `SIU_HOLD` | Can IT expose the network roster so this check stops relying on text? |
| M-6 | Silver claim with no care setting in the note | `SENIOR_REVIEW` | — |
| M-7 | Duplicate "winner" depends on file order | First occurrence is kept, later ones archived | Should the earliest `service_dt` win instead? |
| M-8 | Schema has no field for the raw value on intake errors | Raw date kept in `service_date` and explained in `triage_reason` | Add `quarantine_details` to the contract? |
| M-9 | PII (`claimant_name`) in plaintext CSV/JSON | Out of scope for the POC | Encryption at rest and masking in logs before production |

## Data-vs-SME discrepancies to raise in the next working session
1. The legacy system auto-approved **2 claims that must never be paid** (C-1, C-2). That is a 2/12 false-approval rate against the 0% target.
2. Both duplicates were still **active** in legacy (`Pending Docs`, `HOLD_FRAUD`). Duplicate recall today is 0%.
3. Three of the seven rule paths are not defined in the rulebook (M-1, M-2, M-3).
