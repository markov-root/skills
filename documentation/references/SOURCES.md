---
schema_version: 2
id: documentation-sources
uid: reference-documentation-sources
title: "Documentation knowledge sources"
role: reference
status: current
summary: "External provenance for the documentation knowledge files, moved from software-engineering with them."
created: 2026-12-15
updated: 2026-12-15
---

# Documentation knowledge sources

This register contains externally owned factual provenance for this skill's knowledge files. The
rows moved here from software-engineering's register with the files they inform (ADR 0008, task
0001 of the documentation skill); software-engineering keeps the same sources for its own
`documentation.md`. `Groups` are the relationship targets named in knowledge frontmatter.

| Source                                  | Publisher / Author | URL                                                                        | Accessed   | Status   | Informs                                                                                                                                               | Groups                                                        | Re-verify when                                           |
| --------------------------------------- | ------------------ | -------------------------------------------------------------------------- | ---------- | -------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------- | -------------------------------------------------------- |
| Diátaxis documentation framework        | Diátaxis project   | <https://diataxis.fr/>                                                     | 2026-07-30 | verified | `documentation-structure`, `documentation-record-content-standards`, `documentation-living-content-standards`, `documentation-meta-content-standards` | `src-documentation-structures`, `src-documentation-practices` | Changing an externally attributed documentation model.   |
| Documenting Architecture Decisions      | Michael Nygard     | <https://cognitect.com/blog/2011/11/15/documenting-architecture-decisions> | 2026-07-30 | verified | `documentation-structure`, `documentation-record-content-standards`                                                                                   | `src-documentation-structures`, `src-documentation-practices` | Changing an externally attributed decision-record model. |
| Markdown Architectural Decision Records | MADR project       | <https://adr.github.io/madr/>                                              | 2026-07-30 | verified | `documentation-structure`, `documentation-record-content-standards`                                                                                   | `src-documentation-structures`, `src-documentation-practices` | Changing an externally attributed decision-record model. |
| Keep a Changelog 2.0                    | Keep a Changelog   | <https://keepachangelog.com/en/2.0.0/>                                     | 2026-07-30 | verified | `documentation-living-content-standards`                                                                                                              | `src-documentation-structures`, `src-documentation-practices` | Changing a current version claim or changelog model.     |
