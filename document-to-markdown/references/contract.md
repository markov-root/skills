# Agent contract

This file describes the agent-facing surface. The commands below are implemented and run by the
installed-artifact smoke; result fields marked as target in the sections that follow may not be
populated yet.

## Commands

```text
doc2md convert INPUT [--json] [--output PATH|-] [--profile NAME] [--allow-network]
doc2md plan INPUT [--profile NAME] [--allow-network]
doc2md batch MANIFEST [--resume] [--profile NAME] [--allow-network]
doc2md show RUN_ID
doc2md doctor
doc2md contract
doc2md version
```

`INPUT` is a local path, an HTTP(S) URL, or `-` for stdin. `--profile` (`balanced` by default,
`fast`, `fidelity` or `private`) constrains policy; it does not name an extractor. A URL is fetched
only with `--allow-network`. `--resume` is a flag: it skips inputs this batch already recorded as
converted. `convert` prints the result contract as JSON unless `--output` is given; `--json` asks for
it explicitly.

`plan` may resolve, safely acquire the minimum evidence needed for detection, and report eligible
routes, but it performs no extraction, paid processing, or external processor upload. `doctor`
reports capability readiness and missing requirements without treating ambient credentials as
permission.

Planned, not implemented and not accepted by the parser: `status` (run history and store state),
`cleanup` (artifact retention, a dry run unless applied to an unchanged plan), `benchmark` (routing
evaluations), page/slide/sheet selectors, and `--json` on commands other than `convert`.

`--output -` writes only Markdown to stdout and `--json` is then ignored. The result is still
written to the run bundle under `$DOC2MD_HOME`, but no run ID is printed with the Markdown yet.
Target, not implemented: encrypted-document secrets are to be accepted only through a protected
file/file-descriptor channel or trusted library callback, never as an argv value.

## Conversion result

Every conversion returns one versioned result object:

```json
{
  "schema_version": 1,
  "run_id": "opaque-id",
  "status": "ok|degraded|failed|paused",
  "request": {
    "profile": "balanced",
    "selection": null,
    "retention": "derived"
  },
  "source": {
    "input": "path-or-url",
    "canonical_url": null,
    "media_type": "application/pdf",
    "raw_sha256": "hex",
    "bytes": 12345,
    "retrieved_at": null
  },
  "output": {
    "markdown_path": "document.md",
    "markdown_sha256": "hex",
    "markdown_source_map_path": "document.source-map.json",
    "provenance_tier": "deterministic-extraction",
    "ir_path": "document-ir.json",
    "ir_sha256": "hex",
    "assets_dir": null,
    "coverage": {
      "scope": "whole|requested-subset",
      "fulfilled": [],
      "missing": []
    }
  },
  "route": {
    "profile": "balanced",
    "winner": "adapter-id",
    "attempts": []
  },
  "quality": {
    "usable": true,
    "score": null,
    "metrics": {},
    "flags": []
  },
  "provenance": {
    "doc2md_version": "version",
    "adapter_versions": {},
    "config_digest": "hex"
  },
  "warnings": []
}
```

## Artifact bundle

Runs live under `${DOC2MD_HOME:-~/.local/share/doc2md}/runs/<run-id>/`:

```text
result.json       machine-readable source of truth
document.md       selected Markdown output
raw/              source bytes when retention policy permits
attempts/         candidate outputs and diagnostics
assets/           referenced images or attachments, when requested
```

`result.json` is authoritative. Paths are relative to the run directory. A caller may request an
explicit output file, but the provenance record remains discoverable through `show`.

## Exit codes

```text
0  usable result (`ok` or caller-accepted `degraded`)
1  terminal failure
2  paused/recoverable; use the emitted resume command
3  invalid invocation or unavailable required capability
```

The schema is stable, not frozen. Breaking changes require a schema-version increment and migration
notes for every known consumer.
