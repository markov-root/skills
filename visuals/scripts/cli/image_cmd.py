# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "pillow>=10",
# ]
# ///
"""Raster workflow facade and generative store integration."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from pathlib import Path

from image_common import ImageGenerationError, InputError
from image_lineage import write_manifest, write_prompt_sidecar
from image_prompt import PROFILES, compile_prompt, resolve_refs
from image_provider import BACKEND, codex_generate
from image_workflows import provider_flags, build_parser


def _store_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("slug", help="visual directory name")
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--ref", action="append", default=[])
    parser.add_argument("--profile", choices=PROFILES, default="auto")
    parser.add_argument("--label")
    parser.add_argument(
        "--into", metavar="vX.Y.Z", help="otherwise derive the next version"
    )
    provider_flags(parser)
    parser.set_defaults(func=_store_image)


def _parse(argv: list[str]) -> argparse.Namespace:
    parser, commands = build_parser(configure_store=_store_parser)
    if argv and not argv[0].startswith("-") and argv[0] not in commands:
        argv = ["store", *argv]  # legacy `visuals image <slug>` spelling
    return parser.parse_args(argv)


def _store_image(args: argparse.Namespace) -> int:
    import config
    import store

    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", args.slug):
        raise InputError("slug must contain letters, numbers, hyphens or underscores")
    try:
        cfg = config.resolve_config(Path.cwd())
    except config.ConfigError as exc:
        print(f"visuals image: project config is invalid: {exc}", file=sys.stderr)
        return 3
    if cfg is None:
        print(
            "visuals image: not an adopted project; run 'visuals init' first",
            file=sys.stderr,
        )
        return 3

    visual_dir = cfg.visuals_dir / args.slug
    at_root = cfg.root / args.slug
    if not store.existing_versions(visual_dir) and store.existing_versions(at_root):
        visual_dir = at_root
    if args.into and not store.VERSION_RE.fullmatch(args.into):
        raise InputError("--into must be a version directory name (expected vX.Y.Z)")
    version = args.into or store.derive_next_version(visual_dir)
    profile = "one-off" if args.profile == "auto" else args.profile
    prompt = compile_prompt({}, args.prompt, profile)
    refs = resolve_refs(args.ref, {}, Path.cwd())
    if not args.execute:
        codex_generate(
            visual_dir / version / "frame-01.png",
            prompt,
            refs,
            dry_run=True,
            timeout=args.timeout,
        )
        print(
            f"would write: {visual_dir / version} (frame-01.png + receipt.json + preview)"
        )
        print("dry-run only: nothing was written and nothing was billed")
        return 0

    def builder(staging: Path) -> None:
        out = staging / "frame-01.png"
        codex_generate(out, prompt, refs, dry_run=False, timeout=args.timeout)
        write_prompt_sidecar(out, prompt, refs, args.label)
        manifest = write_manifest(
            out,
            profile=profile,
            prompt=prompt,
            refs=refs,
            backend=BACKEND,
            source=out,
            relative_path=True,
        )
        previews = store.emit_previews(staging, ["frame-01"], 640)
        store.write_receipt(
            staging,
            {
                "schema_version": 1,
                "engine": "generative",
                "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "visual": args.slug,
                "version": version,
                "generation": {
                    "prompt": args.prompt,
                    "compiled_prompt": prompt,
                    "profile": profile,
                    "label": args.label,
                    "refs": refs,
                    "provider": BACKEND,
                    "manifest": manifest.name,
                },
                "frames": [
                    {
                        "name": "frame-01",
                        "bytes": out.stat().st_size,
                        "sha256": store.sha256_file(out),
                        "verification": "visual-only",
                    }
                ],
                "previews": [p.name for p in previews],
            },
        )

    try:
        target = store.stage_and_commit(visual_dir, version, builder)
        store.repoint_latest(visual_dir, version)
    except store.StoreError as exc:
        print(f"visuals image: error: {exc}", file=sys.stderr)
        return 1
    print(f"generated {args.slug} -> {target}")
    print(f"receipt: {target / 'receipt.json'}")
    print(f"latest -> {version}")
    return 0


def main(argv: list[str]) -> int:
    if not argv:
        argv = ["--help"]
    try:
        args = _parse(argv)
        return args.func(args)
    except SystemExit as exc:
        return exc.code
    except ImageGenerationError as exc:
        print(f"visuals image: error: {exc}", file=sys.stderr)
        return exc.exit_code
    except subprocess.CalledProcessError as exc:
        print(
            f"visuals image: tool failed ({exc.returncode}): {exc.cmd[0]}",
            file=sys.stderr,
        )
        return 4
    except OSError as exc:
        print(f"visuals image: {exc}", file=sys.stderr)
        return 4


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
