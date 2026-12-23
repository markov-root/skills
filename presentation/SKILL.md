---
name: presentation
description: >-
  Use the presentation standard and its present CLI to scaffold or inspect a talk, check its
  claims, version and approve a spoken script or native PowerPoint deck, or record a delivery.
  The CLI owns layout, pins, receipts, and slide components; use writing for voice and drafting,
  or visuals for graphic rendering.
license: Apache-2.0
compatibility: >-
  Requires Python 3.11+ and uv. Deck PDF and contact-sheet rendering also needs LibreOffice
  and local image tools. A cold offline run cannot resolve uncached dependencies.
metadata:
  version: "0.14.0"
---

# Presentation

The presentation standard ties a talk's brief, outline, claims, script, visuals, deck, and
recorded delivery to the versions that were actually used. The consumer repository owns the talk,
its brand, and its library; the skill owns the standard and the `present` CLI.

## Start here

Use `present` on PATH only after `command -v present` resolves to the launcher from this
artifact (see [the command declaration](assets/cli.json)). Otherwise invoke `scripts/present`
relative to the directory of this file. `present` discovers the repository by walking up to
`presentations.toml`; a missing or ambiguous talk is a diagnostic, not permission to guess.

| Need | Starting point |
| --- | --- |
| Verify the local prerequisites | `present -j doctor` |
| See bundled schema names and paths | `present -j schema list` |
| Inspect supported syntax and effects before invoking a writer | `present explain` | <!-- illustrative -->
| Find the next action on an existing talk | `present talk next` | <!-- illustrative -->
| Check the pinned standard | `present validate` | <!-- illustrative -->

Use `-j` to read the `present.command-result` v1 envelope. Exit 0 is success, 1 is an error or
blocking finding, 2 is invalid use, and 3 is a declared, unimplemented command. Treat anything
marked **declared** in the command inventory as **planned**, not live. Optional integrations can be
unavailable; distinguish that from a completed check.

## Read for the work in front of you

| Need | Knowledge |
| --- | --- |
| Scaffold a talk or coordinate stages and skills | [Lifecycle](knowledge/lifecycle.md) · [Protocol](knowledge/protocol.md) |
| Version sources, pin dependencies, approve or deliver | [Artifact contract](knowledge/artifact-contract.md) · [Redelivery](knowledge/redelivery.md) |
| Write spoken copy; separate notes, cues and checks | [Script standard](knowledge/script-standard.md) · [Script format](knowledge/script-format.md) |
| Track claims, gaps and verification | [Claims](knowledge/claims.md) |
| Build a native deck; use tokens, components or custom slides | [Deck standard](knowledge/deck-standard.md) · [Components](knowledge/components.md) |
| Render and pin a delegated visual | [Visuals integration](knowledge/visuals.md) |
| Record a verified improvement and route it to the owner | [Feedback loop](knowledge/feedback-loop.md) |

See the [knowledge index](knowledge/index.md) for all routes. Edit mutable sources, not version
folders or `latest` pointers. Keep scripts as spoken words only; claims are advisory, and
consumer-repository legacy talks are never migrated implicitly.
