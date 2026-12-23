---
name: prompt-engineering
description: >-
  Write and improve prompts, system prompts, personas, agent instructions,
  CLAUDE.md/AGENTS.md files, tool descriptions, few-shot templates, and
  LLM-as-judge rubrics using sourced provider guidance and current research.
  Use when authoring or substantially revising an LLM-facing instruction,
  diagnosing an underperforming prompt, answering "how should I prompt X?", or
  safely converging AGENTS.md and CLAUDE.md on one canonical instruction file.
  Includes structure, output contracts, reasoning-era model guidance,
  anti-patterns, evaluation, vision/OCR grounding, and a prompt linter. Do not
  use for non-prompt prose, provider API mechanics, or image-generation
  prompting. Use
  `visuals image` for image briefs, visual references, edits, and assets.
license: Apache-2.0
compatibility: Requires Python 3.10+; agents-link additionally requires a POSIX shell.
metadata:
  author: markov-root
  version: "0.4.0"
---

# Prompt Engineering

Use this skill to make an LLM-facing instruction testable. Select the route before loading
knowledge. For substantive authoring, follow the [prompt workflow](knowledge/workflow.md):
state the job, define the output and uncertainty contract, and test changes with representative
cases. Check provider-specific assumptions against the [source register](references/SOURCES.md)
before committing to a model knob.

## Route the task, then load only what it needs

Classify the request once. Read the required references; add optional ones only when the task needs
that concern. A capability delegation ends this skill's routing—do not duplicate modality guidance.

| Route                      | Task class                                                                           | Required                                                                      | Optional / delegation                                           |
| -------------------------- | ------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------- | --------------------------------------------------------------- |
| `agent_system`             | System prompts, AGENTS.md/CLAUDE.md, personas, single-agent instructions             | `knowledge/context-engineering.md`, `knowledge/structure.md`                  | `knowledge/model-era.md`, `knowledge/checklist.md`              |
| `agentic_tools`            | Tool descriptions/policy, delegation, handoffs, subagents, multi-agent orchestration | `knowledge/agentic-tools.md`, `knowledge/agentic-contracts.md`                | context, structured-output, and judge modules as needed         |
| `prompt_security`          | Prompt injection, jailbreaks, tool-output poisoning, exfiltration controls           | `knowledge/prompt-security.md`                                                | context, agentic-tools, RAG, structured-output, checklist       |
| `llm_judge`                | LLM judges, graders, scoring rubrics                                                 | `knowledge/llm-as-judge.md`, `knowledge/checklist.md`                         | technique, anti-pattern, and model-era modules as needed        |
| `prompt_evaluation`        | Prompt eval sets, A/B tests, optimizers, release gates, model-upgrade regression     | `knowledge/prompt-evaluation.md`, `knowledge/prompt-eval-templates.md`        | judge, checklist, and model-era modules as needed               |
| `vision_understanding`     | Image/screenshot analysis, OCR, visual tables, document QA, bounding boxes           | `knowledge/vision-understanding.md`, `knowledge/vision-templates.md`          | structured-output, RAG, and checklist modules as needed         |
| `structured_output`        | Extraction, classification, schemas, enums                                           | `knowledge/structured-output.md`, `knowledge/structured-output-templates.md`  | shared structure/model/technique/checklist modules as needed    |
| `rag`                      | RAG, retrieval/query construction, grounded answers, citations                       | `knowledge/rag-retrieval.md`, `knowledge/rag-templates.md`                    | context-engineering, structure, and checklist modules as needed |
| `translation_localization` | Translation, localization, transcreation, terminology and multilingual QA            | `knowledge/translation-localization.md`, `knowledge/translation-templates.md` | structured-output, judge, and checklist modules as needed       |
| `technique_selection`      | Few-shot/CoT/tool/reasoning-technique choice                                         | `knowledge/techniques.md`, `knowledge/model-era.md`                           | `knowledge/anti-patterns.md`                                    |
| `general_prompt`           | Author, diagnose, or substantially revise another LLM-facing prompt                  | `knowledge/structure.md`, `knowledge/checklist.md`                            | technique/model/anti-pattern modules as needed                  |
| `delegate_image`           | Generate or edit an image                                                            | —                                                                             | Use `visuals image`; stop here                               |
| `delegate_animate`         | Turn a still into a finished loop                                                    | —                                                                             | Use `visuals` (`image --animate`, planned: task 0031); stop here                                        |
| `delegate_video`           | Raw/custom text-to-video or image-to-video                                           | —                                                                             | Use `visuals` (`video`, planned: task 0031); stop here                               |

The machine-readable route contract is `knowledge/routes.json`; the focused-module convention is in
`knowledge/domains.md`.

## Command map

Set `skill_root` to the absolute directory holding this `SKILL.md`. Use a PATH command only after
checking its resolved launcher against [the CLI declaration](assets/cli.json); otherwise use the
bundled target. A skills.sh install does not by itself register PATH commands.

| Operator command | Bundled target | Outcome |
| --- | --- | --- |
| `prompt-lint` | `scripts/prompt-lint` | Advisory prompt findings, not a quality grade. Exit 0: clean; 1: findings; 2: input or usage error. |
| `agents-link` | `scripts/agents-link` | Converge to real `AGENTS.md` plus relative `CLAUDE.md` symlink. Refuses two real files; reconcile them first. |

```bash
"$skill_root/scripts/prompt-lint" draft.md --json
"$skill_root/scripts/prompt-lint" draft.md --lines 40:70
# <!-- illustrative -->
"$skill_root/scripts/agents-link" /path/to/project
```

See the [workflow](knowledge/workflow.md#lint-local-edits-without-grading-fragments-as-whole-prompts)
for diff and fragment examples. Contract validators remain bundled support tools, not PATH commands.

## Related boundary

Use `visuals image` for prompts whose output is an image. Image generation
depends on reference roles, composition, provider image controls, iterative
editing, inspection, and post-processing; duplicating that material here would
make both skills drift. Prompts whose input is an image and output is grounded
text or structured evidence use the `vision_understanding` route above.
