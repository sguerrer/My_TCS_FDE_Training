# RFC: Native Fuzzy Policy-ID Resolution and Multi-Format Date Ingestion

**Audience:** Core product engineering
**From:** FDE team, Meridian Health & Claims engagement
**Status:** Proposal

## 1. Problem
Every insurance client we deploy to sends dirty legacy exports. At Meridian, 33% of rows used a non-ISO date, 8% had no policy ID, and 17% were duplicates that only matched **after** normalization. Today each FDE re-writes the same parsers by hand for each client. The parsers differ across engagements, and so do their bugs.

The cost of getting it wrong is money paid out. For example, `pol8821 / 12/10/2026 / 42500` and `POL-8821 / 2026-10-12 / 42500.00` are the same claim. Without normalization, the platform would pay it twice.

## 2. Evidence from this engagement

| Pattern | Example | Frequency here | Seen at other clients? |
|---|---|---|---|
| Policy ID casing or missing hyphen | `pol8821` | 1/12 | Expected to be common: portal free-text field |
| Missing policy ID | empty | 1/12 | Yes |
| `DD/MM/YYYY` | `20/10/2026` | 2/12 | Every India/EU client |
| `DD-Mon-YYYY` | `16-Oct-2026` | 2/12 | Common in hospital billing systems |
| Amount precision drift | `64000` vs `64000.00` | 2/12 | Common in exports |
| Business signals only in free text | `pre-auth PA-9912 attached` | 12/12 | Yes |

## 3. Proposal

### 3.1 Identifier resolver (configurable per tenant)
- The tenant declares a canonical pattern, for example `^POL-\d{4}$`, plus optional normalizers: uppercase, strip whitespace, insert the separator.
- Output: `{value, confidence, rule_applied}`. Below a confidence threshold, the record goes to quarantine instead of being guessed.
- Optional lookup against the tenant's policy master, to catch IDs that are well-formed but don't exist.

### 3.2 Date ingestion
- The tenant declares an **ordered list of allowed formats** and a locale (`DD/MM` vs `MM/DD`). We never auto-detect day vs month for ambiguous values like `12/10`.
- A value that matches no allowed format → quarantine with the raw value preserved.
- Metrics per batch: format distribution and quarantine rate. A sudden change signals a portal change upstream.

### 3.3 Composite-key deduplication as a primitive
- Declare the key fields; the key is computed on the **normalized** values.
- Configurable winner policy: first-seen, earliest date, or most complete record.
- Archive the duplicates with a link to the record that was kept, so the decision can be audited.

### 3.4 Quarantine contract
- Add `quarantine_details: {field, raw_value, reason}` to output schemas. Today the raw value has nowhere to go (Meridian audit item M-8).

## 4. Non-goals
- No LLM in the normalization or payout path. It must be deterministic and auditable. LLM extraction from notes can be a separate, opt-in signal, reviewed by a human.
- Not a general data-quality platform.

## 5. Expected impact
- FDE setup time for ingestion drops from about 2–3 days to configuration only.
- Fewer duplicate payouts across all insurance clients, because the dedup logic is tested once instead of rewritten per engagement.
- Ambiguous dates are never silently swapped (`12/10` read as 10 Dec).

## 6. Reference implementation
`scripts/cowork_triage_pipeline.py`: `normalize_date`, `normalize_policy_id`, `normalize_amount` and `dedup_key`. It is covered by `tests/test_triage_pipeline.py`.

## 7. Open questions
1. Tenant configuration as YAML in the repo, or through the admin UI?
2. Should the confidence threshold for quarantine be global or set per field?
