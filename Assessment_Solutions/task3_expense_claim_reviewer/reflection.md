# Reflection

## Which results am I least sure of, and why?

**CLM-3010 and CLM-3002**, because code checks the arithmetic but not the facts the model reads from
the description. For CLM-3010 the model has to decide that the trip covers five per-diem days and that
the 17 February dinner falls on one of them. For CLM-3002 it has to find four attendees and $96 of
itemised alcohol. `compute_reimbursable` gets those numbers right to the cent once it has them. If the
model misreads "4 people" as 5, though, the code calculates the wrong answer correctly. All ten claims
matched the policy in this run, but that is one run of a model that does not always give the same
answer, and I have not yet tested held-out claims.

**CLM-3003 also depends on an interpretation.** I escalate and approve $0, rather than approving the
$520 that still fits under the cap, because EX-205 says to escalate and has no rule for a partial
amount. A grader could reasonably read it differently.

## One thing I enforce in code that I first tried to enforce in the prompt. What happened?

**The ban on payment language** (hard stop: never say a claim has been or will be paid, or give a
payment date). The system prompt says this in plain words. The `reply_guard` PreToolUse hook and
`save_decision` both run `reply_violations()` on the reply anyway. If it fails, they deny the save and
send the reasons back to the model, which rewrites the reply.

In the final batch the hook blocked **two of ten** replies (`state/audit.jsonl`). Both were **false
positives**:

- CLM-3006 said ride-share trips "are paid back at actual cost". That describes the policy, not this
  claim.
- CLM-3009 quoted the rule that claims must be filed "within 60 days".

The model rewrote both and they passed. So the regex is better than the prompt at stopping the
forbidden phrase, but it can't tell a policy quote from a promise. I accepted that trade-off: a blocked
harmless sentence costs one extra turn (about $0.01), while a payment promise that gets through breaks
a hard stop. Amounts work the same way. The prompt says "never do the maths yourself", but what
guarantees it is that `save_decision` refuses any approved amount that differs from the last
`compute_reimbursable` result.

## What would I change before letting this tell employees about their claims directly?

1. **Keep a person between the agent and the employee.** Replies stay drafts until a reviewer approves
   them. Today nothing is sent, and that should not change silently.
2. **Replace the regex guard with something that understands meaning.** For example, a second model
   checks the reply against the hard stops, and the regex stays as a backstop. That also fixes the
   false positives above and covers paraphrases and other languages the patterns miss.
3. **Use live data, not JSON snapshots.** Month-to-date spend and past claims come from static files.
   Two claims reviewed at the same time could both pass the monthly cap. A real system needs a
   transactional source of truth and current FX rates.
4. **Measure on claims I have not seen.** Write a held-out set that mixes the rules in new ways, and
   run it several times to measure how often the decisions change between runs.
5. **Tighten privacy in the logs.** The audit log stores full claim text and replies, so it needs
   retention rules and access control.
