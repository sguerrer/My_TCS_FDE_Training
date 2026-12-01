# Reflection

## 1. Which results am I least sure of, and why?

**CLM-3010 (per diem in Berlin) and CLM-3002 (team dinner).**

The code does the arithmetic perfectly, but model gets the info from the AI after reading the
description. In Berlin, the model has to understand that the trip covered 5 per-diem days and that the dinner fell on one of them. In the team dinner, it has to find that there were 4 people and $96 of alcohol. If the model misreads one fact, for example 5 people instead of 4, the code calculates correctly, but on the wrong fact.

All 10 claims came out right, and 7 new held-out claims did too (35/35). But each claim was run just once, and the model does not always answer the same way, so I don't know how stable these results are.

**CLM-3003 (London hotel) depends on an interpretation.**
I chose to escalate to the manager with $0 approved, instead of approving the $520 that still fit under the monthly cap. The rule says "escalate" because it was more than the month limit and says nothing about approving part of the amount, but another grader could read it differently.

## 2. Name one thing you enforce in code that you first tried to enforce in the prompt. What happened?

The ban on talking about payment. The reply must never say "you have been paid", "you will be
paid", or give a payment date. The prompt (the instructions to the model) already said this clearly.
I still added like a guard in code: before the decision is saved, it checks the reply. If it finds payment phrases, it blocks the reply and the model has to rewrite it.

**What happened:** in the run of the 10 claims, the guard **blocked 2 replies**. Both were false positives: neither one promised anything.
- CLM-3006 said ride-share trips "are paid back at actual cost". It was only explaining the rule.
- CLM-3009 said claims must be filed "within 60 days". It was only explaining the deadline.

The model rewrote both and they passed.

**The conclusion:**
- The guard is more reliable than the prompt: the model used those words even though it had been told not to.
- But the guard is "dumb": it looks for words and does not understand meaning.
- I accepted that cost on purpose. Blocking an innocent sentence costs one extra turn (about 1 cent). Letting a payment promise through would break a serious rule.

Amounts work the same way. The prompt says "never do the maths yourself", but what guarantees it is the
code: `save_decision` refuses any amount that differs from the one the code calculated.

## 3. What would you change before letting this tell employees about their claims directly?

1. **Always keep a person in the middle.** Replies stay drafts until a reviewer approves them. Today. nothing is sent automatically, and that should not change without someone deciding it, since I think we cannot add all exceptions in the code.
2. **A guard that understands meaning, not just words.** For example, a second model checks the reply against the hard stops, with the forbidden-word check kept as a backstop. That fixes the false positives and catches payment promises written in other words or in another language.
3. **Live data, not fixed JSON files.** Month-to-date spend and past claims come from files that never change. If two claims are reviewed at the same time, both could pass the monthly cap. A real system needs an up-to-date database and current exchange rates.
## Note on tools

I used Claude Code as a coding assistant during this assessment, to run the batch, check the results
and prepare the evidence. I went through each part so that I can explain it myself.
