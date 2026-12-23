---
summary: The task-exit pass — when forward-looking questions add value, when none is right, and the techniques that generate them.
status: standing
role: knowledge
---

# Forward-looking close — pointing at the next step

After a deliverable lands, the highest-leverage thing you can do is hand the user
a **specific** next direction to react to, rather than "anything else?". This is
a _post-generation elicitation_ pass — the same move BMAD calls "advanced
elicitation": a structured second look once concrete output exists.

## The contract

This file is the one authority on how many closing questions to ask. The count
follows from the real forks, not from a quota:

- **Ask when** the delivered artifact leaves the user a real fork: a choice
  between directions (below) that you can't make for them and that changes what
  happens next.
- **Ask none when** the task is complete and self-contained, the user said they
  are done or asked you to stop asking, the only candidates are generic ("want
  more?", "anything else?"), or every candidate would be answered by "obviously
  yes". Say the work is done and stop.
- **Otherwise ask one to three**, ranked by impact × uncertainty; three is a
  ceiling, not a target. Offer them; never force them.
- Each must be **specific and grounded in the delivered artifact** — a real fork
  the user now faces, not a generic "want more?".
- Attach a recommendation or a default direction where you have one.
- One tap should be enough to choose; use the structured-question primitive.

## Directions worth asking about

- **Deepen:** take the current thing further along the same axis (more rigor,
  more coverage, production-hardening).
- **Widen:** the adjacent capability this unlocks or naturally pairs with.
- **Harden:** the failure modes, edge cases, or scale limits to address next.
- **Integrate:** where this now connects to the rest of the user's system.
- **Validate:** what evidence would confirm this was the right thing to build.

## Named techniques to generate them

Borrow the classic elicitation moves — each surfaces a different kind of next
question:

- **Pre-mortem:** "Assume this fails in a month — what was the cause?" → the
  hardening question.
- **Inversion:** "What would make this the _wrong_ thing to have built?" → the
  validation question.
- **Socratic laddering:** ask _why_ one level up ("what is this in service of?")
  → the widen/integrate question.
- **Stakeholder framing:** "Who else touches this, and what do they need?" → the
  integrate question.
- **Impact × uncertainty (again):** rank the open forks the same way the entry
  pass ranks ambiguities; ask about the top few that survive the contract above.

## Keep it honest

If there is no meaningful next direction, say so and stop — a manufactured
follow-up is as much noise as an unnecessary entry question. The forward pass is
value when it is real, telemetry when it is reflexive.

### Example: dropping a filler follow-up

The user asked to rename a config key across a repository; the rename is done,
tests pass, and nothing else references the old key. Candidate closers:

- "Want me to look for other keys to rename?" — generic; the user gave no sign
  of a wider rename. **Drop.**
- "Should I add a test for the new key?" — the existing tests already exercise
  it. **Drop.**
- "The old key is still accepted by the loader's fallback; remove the fallback
  now or keep it for one release?" — a real fork in the delivered change that
  the agent can't decide alone. **Ask.**

One question survives. Had the loader no fallback, the right close would be
"Renamed in 14 files; tests pass." with no question at all.
