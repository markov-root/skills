---
schema_version: 2
id: cli-engineering-sources
uid: reference-cli-engineering-sources
title: "Sources"
role: reference
status: current
summary: "Provenance for the cli-engineering knowledge and schemas: portfolio records, sibling-skill artifacts, XDG and JSON Schema."
created: 2026-12-15
updated: 2026-12-18
---

# Sources

The knowledge in this skill is synthesised from the portfolio's own records and tools; the
external sources are background for conventions the portfolio already follows.

| Source                                                                                      | Publisher / Author                                                         | URL                                                         | Accessed   | Status     | Informs                                                | Re-verify when                                                     |
| ------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------- | ----------------------------------------------------------- | ---------- | ---------- | ------------------------------------------------------ | ------------------------------------------------------------------ |
| Portfolio CLI house-style survey (2026-11-23)                                               | Skills monorepo, `docs/research/0010-crew-cli-house-style-survey-2026-11-23.md` | private record                                              | 2026-12-15 | verified   | all knowledge files                                    | a portfolio CLI changes its envelope, exit codes or discovery verb |
| software-engineering `knowledge/agent-skills.md` (tool-backed half, before ADR 0008 step 4) | software-engineering skill 0.13.3                                          | private record                                              | 2026-12-15 | verified   | tool-backed-skills, state-and-records                  | — (moved here; this skill is now the authority)                    |
| Portfolio hygiene standard rev. 4 (R1–R6, C5, M2, N5, V4)                                   | Skills monorepo, `docs/hygiene-standard.md`                                | private record                                              | 2026-12-15 | verified   | cli-json-contract, mutation-safety, grammar-and-naming | the standard's revision changes                                    |
| Portfolio ADR 0008 (decompose software-engineering)                                         | Skills monorepo, `docs/adr/0008-…`                                         | private record                                              | 2026-12-15 | verified   | scope; D8 one home for CLI rules                       | ADR superseded                                                     |
| skill-feedback CLI envelope v1 schema and `wrapper` command                                 | skill-feedback skill 0.20.0                                                | private artifact                                            | 2026-12-15 | verified   | json-envelope, instrumentation                         | skill-feedback changes its envelope or adapter format              |
| skill-manager `launchers.py` (cli.json reader)                                              | skill-manager skill 0.3.1                                                  | private artifact                                            | 2026-12-15 | verified   | cli-json-contract, `assets/schemas/cli.schema.json`    | skill-manager accepts new command keys or runners                  |
| team `exits.py` (control states 10–12)                                                      | team skill 0.4.3                                                           | private artifact                                            | 2026-12-15 | verified   | exit-codes                                             | —                                                                  |
| XDG Base Directory Specification                                                            | freedesktop.org                                                            | https://specifications.freedesktop.org/basedir-spec/latest/ | 2026-12-15 | unverified | state-and-records                                      | the specification revises its variables                            |
| JSON Schema 2020-12                                                                         | json-schema.org                                                            | https://json-schema.org/draft/2020-12/schema                | 2026-12-15 | unverified | the bundled schemas                                    | a new JSON Schema draft is adopted                                 |
