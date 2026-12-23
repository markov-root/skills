# Changelog

## 0.4.1 — 2026-12-18

- The rubric's task frame names the process stage and allocation priorities, with a falsifiable allocation entry in the assumption log (task 0002).

## 0.4.0 — 2026-12-15

- `SKILL.md` is a router (149 to 101 lines); `knowledge/forward-questions.md` is the one place that says when to ask closing questions and when to ask none (tasks: 0003, 0004).

## 0.3.0 — 2026-08-19

Add an evaluation & feedback contract (ADR 0003) — this skill has no
deterministic anchor, so it must be improved on user-anchored evidence, not agent
self-judgment.

- New `knowledge/evaluation.md` — why the skill can't grade itself, the
  evidence-trust order (deterministic outcome → observed → explicit → independent),
  a per-episode calibration log (question→answer divergence, later-falsified
  assumptions) that distinguishes over- from under-asking, and the policy that
  `agent_judgment` is low-trust here.
- `SKILL.md` — new "Improving this skill" section routing to it; instructs honest
  `skill-feedback --source` and no self-praise. (task: 0001)

## 0.2.0 — 2026-08-18

Broadened scope from coding-specific requirements to **domain-general
latent-knowledge elicitation**, informed by a literature pass (research 0002;
ADR 0002).

- Reframed `SKILL.md` around eliciting tacit knowledge from novice/imprecise
  users, with an up-front answer/ask/assume triage and a precision-vs-speed mode.
- New `knowledge/latent-knowledge.md` — tacit-knowledge technique catalog
  (laddering, CDM, scenarios, think-aloud, teach-back), anti-distortion question
  design (Pew/AAPOR/SHELF/Delphi), and finding the real task (XY problem, 5
  Whys, JTBD).
- New `knowledge/precision-vs-speed.md` — precision-first default, override to
  speed, probe-triage table, satisficing stopping rule.
- New `knowledge/teaching.md` — teach the user mid-task without derailing
  (permissioned better-way note, ZPD calibration, Socratic types, worked
  examples, metacognitive nudge).
- Added question-hygiene rules to `SKILL.md`; expanded `references/SOURCES.md`
  with the elicitation, survey-methodology, expert-elicitation, LLM
  clarifying-question, and learning-science literature. (task: 0001)

## 0.1.0 — 2026-08-18

Initial scaffold. Instruction-only skill: comprehend a task before acting,
re-verify comprehension on evidence, close with forward-looking questions.

- `SKILL.md` routing the three moments (comprehend / re-verify / advance) with an
  explicit trigger table and stopping rule.
- `knowledge/elicitation-rubric.md` — impact×uncertainty ranking, the ≤5 cap,
  question-quality bar, task frame, and assumption-log format.
- `knowledge/reverification.md` — evidence-triggered, single-question re-checks;
  no timed check-ins.
- `knowledge/forward-questions.md` — the task-exit pass and named techniques
  (pre-mortem, inversion, Socratic laddering, stakeholder framing).
- `references/SOURCES.md` — provenance from the 2026-08-18 market scan (Spec Kit,
  Kiro, BMAD, OpenAI model spec, clarifying-question research). (task: 0001)
