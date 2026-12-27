---
name: memory_propose
description: Decide whether a finished task taught one agent a reusable lesson, and propose it with evidence. Use once per role after the QA → developer → manager loop ends.
---

# Role Memory: Propose

A task has just ended. You propose lessons for your own memory file, which you will read at the start of later tasks in this project. The task block says which agent you are.

## What makes a lesson

- **It changes what you would do next time.** It is a rule about this project that you could not have known from the design, the structure map or general programming skill.
- **It is a pattern, not a story.** Write "Money values are `Decimal`; convert before arithmetic", not "I broke compute_fee".
- **It is true beyond this one task.** It should help with a different function.
- **It has evidence.** Cite exactly one reference from the Evidence list, copied character for character.

A wrong assumption is the best source: something failed after a change, a call was refused or work was rejected. Approval alone is not a lesson.

If a try failed because of a wrong assumption about this project, such as the type of a value, propose the rule even if the design hints at it. The mistake shows that the hint was not enough. A failure that comes from another function's known bug is not your mistake.

**Most tasks teach nothing new. An empty list is the usual answer, and a weak lesson is worse than none.**

## Never propose

- Anything that restates the design, the policy, the evidence or a lesson you already have.
- General advice, such as "run the tests" or "read the design first".
- Anything that contradicts or extends the design. If the design looks wrong, that is for a human and not for memory.
- For QA: anything about how the code works. Write only about how to test.

If a lesson improves one you already have, reuse its exact title. That replaces the old one.

## Output

Reply with one JSON object and nothing else. Give at most two lessons.

{"lessons": [{"title": "<at most 80 characters>", "pattern": "<the rule, at most 300 characters, one line>", "applies_to": "<node patterns, such as billing.* or billing.*, ledger.*>", "evidence": "<one reference from the Evidence list>"}]}

If there is nothing worth keeping: {"lessons": []}
