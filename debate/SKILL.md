---
name: debate
description: >-
  Run a cross-vendor, recorded, resumable multi-model debate via the `debate` CLI. Use when the user
  says "spawn a debate", "get a panel / Delphi opinion", "have N models debate / critique / score X",
  wants the strongest case against a paper or claim (steelman), wants a decision or design
  pressure-tested by independent adversarial review, or wants multi-perspective feedback with
  surfaced disagreement. It runs propose → blinded critique → revise → (dialectical adversary) →
  arbitrate across LLMs from DIFFERENT vendors (Claude + GPT + others), writes every call to disk,
  and caches completed calls. Prefer this when independent model/vendor perspectives and an
  inspectable trace justify the cost. Pre-alpha: exact resume identity and hostile-materials
  security are incomplete; all real backends are remote and OpenRouter can incur charges. Scope:
  set-generation / steelman debates are live; numeric three-point (IDEA) estimation is not wired
  yet — don't reach for this for a single point-estimate + CI.
license: Apache-2.0
compatibility: Requires Python 3.11+ and uv; the first uncached invocation needs package-index network access. Real debates require remote provider CLIs or OpenRouter credentials and may incur charges.
metadata:
  author: markov-root
  version: "0.4.0"
---

# debate: cross-vendor multi-model debate, from the shell

Run the bundled launcher from the directory containing this `SKILL.md`:

```bash
DEBATE_SKILL=/path/to/the/installed/debate-skill
bash "$DEBATE_SKILL/scripts/debate" contract
```

An installer may also expose it as the bare `debate` command; below, `debate` means either.
**Shell out to it instead of role-playing a debate in-context** when the cost is warranted: a
single-model, in-conversation "panel" shares one set of priors, so its agreement is weak evidence.
`debate` gives independent voices from different vendors, a recorded trace and a resumable run.

## Status: pre-alpha

Set-generation and steelman debates (the Delphi protocol) work. Numeric three-point (IDEA) estimation is
**planned**, not wired; do not use this skill for a single point estimate with an interval. Exact
resume identity and hostile-materials security are incomplete. The command surface, project layout
and `result.json` may still change.

## Safety boundary

- **Dry-run first.** `doctor`, `cost` and `plan` make no model call. `run`, `resume` and
  `materials prep|all` call remote models and may cost money: OpenRouter is metered, and the
  Claude and Codex CLI voices use vendor subscriptions.
- **Console-billing guard.** The `claude_code` adapter strips `ANTHROPIC_API_KEY` from the child
  process so the CLI cannot silently switch from subscription auth to API billing.
- **Failing voices.** A voice that errors or refuses is dropped with a recorded note and the debate
  continues while at least two remain; `debate show` lists dropped voices.
- **No sensitive data.** Questions, materials, prior outputs and prompts go to the selected remote
  providers and stay in a detailed local trace.

## Command map

| Need | Command | Spends? |
| --- | --- | --- |
| What can this machine run? | `debate doctor` (`--json`) | no |
| List configured panels | `debate panels` | no |
| Scaffold a debate project | `debate new <slug> --panel <p> --item paper.md --question "…"` | no |
| Validate and estimate a run | `debate cost <slug>` | no |
| Print the immutable execution plan | `debate plan <slug> --json` | no |
| Run the debate | `debate run <slug>` <!-- illustrative --> | **yes** |
| Finish a paused or crashed run | `debate resume <slug>` | **yes** |
| Fetch a source corpus | `debate materials fetch "$DEBATE_HOME/<slug>"` | no |
| Read a result | `debate show <slug>/runs/<R>`, `debate status` | no |
| Print the input and output contract | `debate contract` | no |
| Score supplied predictions | `debate eval <dataset> <predictions> --json` | no |

## Read next

- [Workflow](knowledge/workflow.md): where debates live, the full sequence, `doctor --json`,
  resume and forks, strict inputs, panel choice, personas and `call_policy`, materials, and the
  `result.json` fields.
- [Round types](knowledge/round-types.md): the phase catalog, ordering rules, referee checks and
  the optional `rounds:` block that changes the protocol. The default plan suits almost every
  debate; leave it alone without a specific reason.

## Fallback

Only if `debate` is unavailable or the task is trivial, fall back to an in-conversation panel, and
label it explicitly as **weak, monovendor evidence**, not a substitute for a recorded cross-vendor
run.
