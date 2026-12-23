---
schema_version: 2
id: prompt-engineering-workflow
uid: knowledge-prompt-engineering-workflow
title: Prompt authoring workflow
role: knowledge
status: current
summary: Turn a prompt brief into a testable model interface, then lint and evaluate it.
created: 2026-12-15
updated: 2026-12-15
owner: prompt-engineering
---

# Prompt authoring workflow

## The method (run this every time you author a non-trivial prompt)

1. **State the job in one sentence.** Task + audience + what "good" looks like. If you can't, the
   prompt can't either.
2. **Pick the altitude.** Instructions over constraints; positive over negative ("do X", not "don't
   do Y"). Give the _reason_ behind a rule — the model generalizes from it.
3. **Structure before wording.** Order the components (instruction → context → input → output cue),
   delimit each block (XML tags / clear headers), put long data on top and the ask at the bottom. See
   `structure.md`.
4. **Choose techniques deliberately, don't stack them.** Zero-shot first; add few-shot only where it
   pays; reason step-by-step only when the task genuinely needs it. Catalog: `techniques.md`.
5. **Specify the output contract.** Exact shape, fields, allowed values, and what to do when unsure
   ("say 'I don't have enough information'"). Structured output > "return JSON-ish".
6. **Tune for the model era.** Reasoning/"thinking" models invert several old rules — when NOT to add
   CoT, effort/thinking budgets, literal instruction-following, prefill deprecation. See
   `model-era.md`. For agents/tools/context, see `context-engineering.md`.
7. **Delete the myths and anti-patterns.** No tipping/threats, no politeness-for-accuracy, no
   self-critique-as-verifier, no negative-only rules, no overloaded mega-prompt. See
   `anti-patterns.md`.
8. **Test it.** Run the pre-flight checklist (`checklist.md`); for anything that matters,
   build a tiny eval set — prompting is prompt + eval + regression, because model upgrades shift
   sensitivity.

**The golden rule (Anthropic):** _Show your prompt to a colleague with minimal context and ask them to
follow it. If they'd be confused, the model will be too._

## Lint local edits without grading fragments as whole prompts

These examples assume `skill_root` is the absolute directory holding `SKILL.md`.

```bash
# <!-- illustrative -->
git diff -- AGENTS.md | "$skill_root/scripts/prompt-lint" - --diff
# <!-- illustrative -->
"$skill_root/scripts/prompt-lint" - --fragment < draft.md
```

Whole-document mode includes completeness checks. `--diff`, `--fragment`, and `--lines`
check local smells without requiring a full output contract. Treat findings as advice, not a
quality grade. The [pre-flight checklist](checklist.md) and a small eval decide whether to ship.
