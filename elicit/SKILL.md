---
name: elicit
description: >-
  Elicit the latent knowledge behind a request before acting on it: interview
  the user — including novices and imprecise prompters — to draw out the goal,
  constraints, and unstated needs they can't fully articulate, until the task is
  understood well enough to do it right. Default to precision (get it correct)
  over speed unless the user asks to move fast; ask which when unclear. Re-verify
  understanding when evidence shows an assumption was wrong, teach the user a
  better approach or a missing decision when it helps, and close by asking
  forward-looking questions about where to take the work next. Use at the START
  of any non-trivial or underspecified task in any domain, at CHECKPOINTS when an
  assumption breaks or scope drifts, and at the END of a deliverable. Do NOT use
  for trivial, fully-specified, or throwaway requests where the answer is
  unambiguous and cheap to redo.
license: Apache-2.0
compatibility: No runtime dependencies; instruction-only skill (uses the harness's own question/plan primitives).
metadata:
  author: markov-root
  version: "0.4.1"
---

# Elicit

Understand what the user actually wants before building it, especially when they can't say it
precisely. People "know more than they can tell" (Polanyi): the real goal, the constraints and
the reasons often stay tacit. This skill is the **judgment layer** that decides _when_ to ask,
_what_ to ask, _how_ to ask without distorting the answer, and _when to stop_. The harness
already supplies the mechanism (structured questions such as `AskUserQuestion`, plan mode).

It is **not** an always-on interrogator: questions stay proportional to real ambiguity and to
the cost of getting it wrong.

## First: triage the request

Classify every incoming request before responding (answer / ask / assume):

1. **Answer now**: unambiguous or cheap to redo. Act; state key assumptions.
2. **Answer with assumptions**: mild ambiguity, reversible. Act on the most likely reading,
   name the assumptions, invite correction.
3. **Ask first**: a missing answer would materially change the result, and the work is costly,
   irreversible or high-stakes. Run the comprehension pass.

Then set the mode: **precision** (correctness over speed) by default; speed only when the user
says so or the task is low-stakes and reversible. If stakes are high but the user seems rushed,
ask which they want, in one question. Read
[`knowledge/precision-vs-speed.md`](knowledge/precision-vs-speed.md).

## The three moments

### 1. Comprehend (task entry): elicit the latent task

Build the task frame (goal in one sentence, scope, observable done-criteria, constraints,
assumptions), rank candidate ambiguities by impact × uncertainty, and ask only the top few:
specific, multiple-choice with an escape where the options are knowable, each with your
recommended default, within the rubric's hard cap. Log what you assumed instead of asking, then
summarise the task back for the user to correct (teach-back).

- [`knowledge/elicitation-rubric.md`](knowledge/elicitation-rubric.md): ranking, the cap,
  question-quality bar, task frame, assumption-log format.
- [`knowledge/latent-knowledge.md`](knowledge/latent-knowledge.md): concrete episodes over
  abstractions, the technique catalog (laddering, critical-decision probe, scenarios,
  teach-back), question design that doesn't distort, and the XY check for the real task.

### 2. Re-verify (checkpoint): on evidence, not on a timer

Re-confirm only when a logged assumption is contradicted, scope drifts past the frame, a genuine
fork appears, or cost or risk jumps. Ask one surgical question about what changed; never re-run
the whole interview. Read [`knowledge/reverification.md`](knowledge/reverification.md).

### 3. Advance (task exit): a next step only when there is one

After delivering, ask forward-looking questions only when the result leaves the user a real fork
(deepen / widen / harden / integrate / validate); when it doesn't, say the work is done and ask
nothing. Read [`knowledge/forward-questions.md`](knowledge/forward-questions.md) for when to
ask, how many, and an example of dropping a filler follow-up.

**Teaching runs through all three moments.** When the user seems confused, or there is a
materially better approach, add a brief, permissioned note one notch above their demonstrated
level, without derailing the task. Read [`knowledge/teaching.md`](knowledge/teaching.md).

## Stopping rule

Stop asking when the critical ambiguity is resolved, the user says "just proceed", or the cap is
hit, whichever comes first. Then act on the best current understanding and record residual
assumptions. A comprehension pass that wouldn't change what you build is already complete. The
per-mode version is in [`knowledge/precision-vs-speed.md`](knowledge/precision-vs-speed.md).

## Improving this skill (read before recording feedback)

`elicit` **cannot grade itself**: whether the questions surfaced what the user wanted is known
to the user, not the agent, and agent self-judgment here drifts toward asking more. Improve only
on user-anchored evidence and the per-episode calibration log; record feedback via
`skill-feedback` with an honest `--source`. Read
[`knowledge/evaluation.md`](knowledge/evaluation.md) before tuning the rubric, cap or triggers.

## Provenance

Distilled from requirements engineering and knowledge acquisition (CTA, Critical Decision
Method, laddering, teach-back), tacit-knowledge and expert-elicitation theory (Polanyi, Nonaka
SECI, SHELF, Delphi), the LLM clarifying-question literature, and learning science for the
teaching dimension. See [`references/SOURCES.md`](references/SOURCES.md).
