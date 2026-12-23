"""Standalone raster workflows behind the visuals image command family."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import time
from pathlib import Path

from image_common import (
    ImageGenerationError,
    InputError,
    eprint,
    run,
    safe_output,
    sha256,
    tool_report,
)
from image_lineage import write_manifest, write_prompt_sidecar
from image_processing import image_info, process_vector, process_web, validate_svg
from image_prompt import PROFILES, compile_prompt, list_value, load_spec, resolve_refs
from image_provider import BACKEND, codex_generate
from release_version import read_version


def find_imgtree(workspace: Path) -> tuple[Path, Path, str]:
    workspace = workspace.resolve()
    if not workspace.is_dir():
        raise InputError(f"workspace not found: {workspace}")
    repo = workspace.parent
    script = repo / "bin" / "imgtree.sh"
    standard = repo / "STANDARD.md"
    if not script.is_file() or not standard.is_file():
        raise InputError(f"not an imgtree workspace: {workspace}")
    return repo, script, workspace.name


def explore_target(
    workspace: Path, parent: str | None
) -> tuple[Path, str, Path, Path, str]:
    repo, script, concept = find_imgtree(workspace)
    command = ("bash", str(script), "next", concept)
    if parent:
        command += (parent,)
    result = run(command, cwd=repo, capture=True, check=False)
    if result.returncode != 0:
        raise InputError(result.stderr.strip() or "imgtree could not allocate a node")
    node = result.stdout.strip()
    if not re.fullmatch(r"\d+(?:\.\d+)*", node):
        raise ImageGenerationError(f"imgtree returned invalid node id: {node!r}")
    output = workspace / "images" / f"{node}.png"
    return output, node, repo, script, concept


def command_doctor(args: argparse.Namespace) -> int:
    report = tool_report()
    required_missing = [
        item["name"] for item in report if item["required"] and not item["executable"]
    ]
    payload = {
        "skill": "visuals",
        "version": read_version(),
        "ok": not required_missing,
        "required_missing": required_missing,
        "tools": report,
        "notes": {
            "convertx": "manual fallback only; no supported automation API",
            "vector": "optional; requires VTracer, with resvg recommended for independent rendering",
        },
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        for item in report:
            state = item["version"] or "MISSING"
            requirement = "required" if item["required"] else "optional"
            print(f"{item['name']:<14} {requirement:<8} {state}")
        if required_missing:
            eprint("missing required tools:", ", ".join(required_missing))
    return 0 if not required_missing else 2


def command_compile(args: argparse.Namespace) -> int:
    spec_path = Path(args.spec).resolve() if args.spec else None
    spec = load_spec(spec_path)
    prompt = compile_prompt(spec, args.prompt, args.profile)
    print(prompt)
    return 0


def command_generate(args: argparse.Namespace) -> int:
    spec_path = Path(args.spec).resolve() if args.spec else None
    spec = load_spec(spec_path)
    profile = (
        args.profile if args.profile != "auto" else str(spec.get("profile", "one-off"))
    )
    if args.command == "cutout":
        args.transparent = True
    if profile not in PROFILES:
        raise InputError(f"invalid profile: {profile}")
    prompt = compile_prompt(spec, args.prompt, profile)
    base = spec_path.parent if spec_path else Path.cwd()
    refs = resolve_refs(args.ref, spec, base)

    explore: tuple[str, Path, Path, str] | None = None
    if profile == "explore" and args.workspace:
        output, node, repo, script, concept = explore_target(
            Path(args.workspace), args.parent
        )
        explore = (node, repo, script, concept)
    elif args.out:
        output = Path(args.out)
    else:
        raise InputError("--out is required except for an imgtree explore workspace")
    return _generate(args, output, prompt, refs, profile, explore=explore)


def _generate(args, output, prompt, refs, profile, *, explore=None, source=None):
    if not args.execute:
        codex_generate(
            output,
            prompt,
            refs,
            dry_run=True,
            timeout=args.timeout,
            transparent=getattr(args, "transparent", False),
        )
        return 0
    output = safe_output(output, args.force)
    prompt = codex_generate(
        output,
        prompt,
        refs,
        dry_run=False,
        timeout=args.timeout,
        force=args.force,
        transparent=getattr(args, "transparent", False),
    )
    sidecar = write_prompt_sidecar(output, prompt, refs, args.label)
    manifest = write_manifest(
        output,
        profile=profile,
        prompt=prompt,
        refs=refs,
        backend=BACKEND,
        source=source or output,
    )
    if explore:
        node, repo, script, concept = explore
        manifest_dir = output.parent.parent / "docs" / "manifests"
        manifest_dir.mkdir(parents=True, exist_ok=True)
        final_manifest = manifest_dir / f"{node}.json"
        if final_manifest.exists() and not args.force:
            raise InputError(
                f"refusing to overwrite existing manifest: {final_manifest}"
            )
        manifest.replace(final_manifest)
        manifest = final_manifest
        run(("bash", str(script), "sync", concept), cwd=repo)
        print(
            json.dumps(
                {
                    "output": str(output),
                    "node": node,
                    "prompt": str(sidecar),
                    "manifest": str(manifest),
                }
            )
        )
    else:
        print(
            json.dumps(
                {
                    "output": str(output),
                    "prompt": str(sidecar),
                    "manifest": str(manifest),
                }
            )
        )
    return 0


def command_edit(args: argparse.Namespace) -> int:
    spec_path = Path(args.spec).resolve() if args.spec else None
    spec = load_spec(spec_path)
    profile = (
        args.profile if args.profile != "auto" else str(spec.get("profile", "one-off"))
    )
    constraints = dict(spec.get("constraints", {}))
    constraints["preserve"] = list_value(constraints.get("preserve")) + args.preserve
    spec["constraints"] = constraints
    prompt_text = args.prompt if hasattr(args, "prompt") else args.change
    prompt = compile_prompt(spec, prompt_text, profile)
    base = spec_path.parent if spec_path else Path.cwd()
    refs = resolve_refs(args.ref, spec, base)
    source = Path(args.input).resolve()
    if not source.is_file():
        raise InputError(f"edit source not found: {source}")
    refs.insert(
        0, {"path": str(source), "role": "edit-source", "sha256": sha256(source)}
    )
    return _generate(args, Path(args.out), prompt, refs, profile, source=source)


def command_inspect(args: argparse.Namespace) -> int:
    info = image_info(Path(args.input).resolve())
    if shutil.which("exiftool"):
        result = run(("exiftool", "-j", args.input), capture=True, check=False)
        if result.returncode == 0:
            try:
                info["metadata"] = json.loads(result.stdout)[0]
            except (json.JSONDecodeError, IndexError):
                pass
    print(json.dumps(info, indent=2))
    return 0


def command_process(args: argparse.Namespace) -> int:
    source = Path(args.input).resolve()
    source_info = image_info(source)
    if args.recipe == "web":
        if not args.out_dir:
            raise InputError("--out-dir is required for the web recipe")
        try:
            widths = [int(item) for item in args.widths.split(",") if item.strip()]
        except ValueError as exc:
            raise InputError(
                "--widths must be a comma-separated list of integers"
            ) from exc
        out_dir = Path(args.out_dir).resolve()
        outputs = process_web(source, out_dir, widths, args.force)
        manifest_path = safe_output(out_dir / "asset.manifest.json", args.force)
        manifest = {
            "schema_version": 1,
            "skill": {"name": "visuals", "version": read_version()},
            "recipe": "web",
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "source": source_info,
            "outputs": [image_info(item) for item in outputs],
            "transformations": [
                {"operation": "resize", "tool": "libvips", "widths": widths},
                {"operation": "encode", "formats": ["png", "webp", "avif"]},
            ],
            "tools": {
                item["name"]: item["version"]
                for item in tool_report()
                if item["version"]
            },
        }
        manifest_path.write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )
        print(
            json.dumps(
                {
                    "outputs": [str(item) for item in outputs],
                    "manifest": str(manifest_path),
                },
                indent=2,
            )
        )
    elif args.recipe == "vector":
        if not args.out:
            raise InputError("--out is required for the vector recipe")
        output, difference = process_vector(
            source, Path(args.out).resolve(), args.force
        )
        manifest_path = safe_output(output.with_suffix(".manifest.json"), args.force)
        manifest = {
            "schema_version": 1,
            "skill": {"name": "visuals", "version": read_version()},
            "recipe": "vector",
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "source": source_info,
            "output": {
                "path": str(output),
                "bytes": output.stat().st_size,
                "sha256": sha256(output),
            },
            "normalized_rmse": difference,
            "warnings": validate_svg(output),
        }
        manifest_path.write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )
        print(
            json.dumps(
                {
                    "output": str(output),
                    "manifest": str(manifest_path),
                    "warnings": manifest["warnings"],
                    "normalized_rmse": difference,
                },
                indent=2,
            )
        )
    else:
        raise InputError(f"unsupported recipe: {args.recipe}")
    return 0


def command_validate(args: argparse.Namespace) -> int:
    path = Path(args.input).resolve()
    if path.suffix.lower() == ".svg":
        warnings = validate_svg(path)
        payload = {"ok": True, "path": str(path), "warnings": warnings}
    else:
        info = image_info(path)
        errors: list[str] = []
        warnings = []
        if args.width and info["width"] != args.width:
            errors.append(f"width is {info['width']}, expected {args.width}")
        if args.height and info["height"] != args.height:
            errors.append(f"height is {info['height']}, expected {args.height}")
        if args.max_bytes and info["bytes"] > args.max_bytes:
            errors.append(f"file is {info['bytes']} bytes, budget is {args.max_bytes}")
        if info["colorspace"].lower() not in {"srgb", "rgb"}:
            warnings.append(f"delivery colorspace is {info['colorspace']}")
        payload = {
            "ok": not errors,
            "profile": args.profile,
            "image": info,
            "errors": errors,
            "warnings": warnings,
        }
    print(json.dumps(payload, indent=2))
    return 0 if payload["ok"] else 4


def command_round(args: argparse.Namespace) -> int:
    repo, script, concept = find_imgtree(Path(args.workspace))
    run(("bash", str(script), "sync", concept), cwd=repo)
    return 0


def build_parser(configure_store) -> tuple[argparse.ArgumentParser, frozenset[str]]:
    parser = argparse.ArgumentParser(prog="visuals image", description=__doc__)
    parser.add_argument("--version", action="version", version=read_version())
    subparsers = parser.add_subparsers(dest="command", required=True)

    doctor = subparsers.add_parser(
        "doctor", help="report generation and processing capabilities"
    )
    doctor.add_argument("--json", action="store_true")
    doctor.set_defaults(func=command_doctor)

    compile_parser = subparsers.add_parser(
        "compile", help="compile a profile-aware prompt"
    )
    compile_parser.add_argument("--profile", choices=PROFILES, default="one-off")
    compile_parser.add_argument("--spec")
    compile_parser.add_argument("--prompt")
    compile_parser.set_defaults(func=command_compile)

    generate = subparsers.add_parser(
        "generate",
        aliases=["codex", "cutout"],
        help="generate an image through the Codex backend",
    )
    generate.add_argument("--profile", choices=PROFILES, default="auto")
    generate.add_argument("--spec")
    generate.add_argument("--prompt")
    generate.add_argument("--out")
    generate.add_argument("--ref", action="append", default=[])
    generate.add_argument("--workspace")
    generate.add_argument("--parent")
    generate.add_argument("--label")
    provider_flags(generate)
    generate.add_argument("--force", action="store_true")
    generate.set_defaults(func=command_generate)
    generate.add_argument(
        "--transparent", action="store_true", help="require a real PNG alpha cutout"
    )

    edit = subparsers.add_parser(
        "edit", help="edit an image while preserving named invariants"
    )
    edit.add_argument("--input", required=True)
    edit.add_argument("--out", required=True)
    edit.add_argument("--profile", choices=PROFILES, default="auto")
    edit.add_argument("--spec")
    edit.add_argument("--prompt", required=True)
    edit.add_argument("--ref", action="append", default=[])
    edit.add_argument("--preserve", action="append", default=[])
    edit.add_argument("--label")
    provider_flags(edit)
    edit.add_argument("--force", action="store_true")
    edit.set_defaults(func=command_edit)

    variant = subparsers.add_parser(
        "variant", help="make one controlled change to an image"
    )
    variant.add_argument("--input", required=True)
    variant.add_argument("--out", required=True)
    variant.add_argument("--profile", choices=PROFILES, default="auto")
    variant.add_argument("--spec")
    variant.add_argument("--change", required=True)
    variant.add_argument("--ref", action="append", default=[])
    variant.add_argument("--preserve", action="append", default=[])
    variant.add_argument("--label")
    provider_flags(variant)
    variant.add_argument("--force", action="store_true")
    variant.set_defaults(func=command_edit)

    inspect = subparsers.add_parser("inspect", help="inspect an image and emit JSON")
    inspect.add_argument("--input", required=True)
    inspect.set_defaults(func=command_inspect)

    process = subparsers.add_parser(
        "process", help="run a deterministic delivery recipe"
    )
    process.add_argument("--input", required=True)
    process.add_argument("--recipe", choices=("web", "vector"), required=True)
    process.add_argument("--out-dir")
    process.add_argument("--out")
    process.add_argument("--widths", default="640,1280")
    process.add_argument("--force", action="store_true")
    process.set_defaults(func=command_process)

    validate = subparsers.add_parser(
        "validate", help="validate technical delivery requirements"
    )
    validate.add_argument("--input", required=True)
    validate.add_argument("--profile", choices=PROFILES, default="one-off")
    validate.add_argument("--width", type=int)
    validate.add_argument("--height", type=int)
    validate.add_argument("--max-bytes", type=int)
    validate.set_defaults(func=command_validate)

    round_parser = subparsers.add_parser(
        "round", help="synchronize an imgtree exploration round"
    )
    round_parser.add_argument("action", choices=("sync",))
    round_parser.add_argument("--workspace", required=True)
    round_parser.set_defaults(func=command_round)
    grid = subparsers.add_parser(
        "grid", help="generate labelled candidates and a contact sheet"
    )
    grid.add_argument("--out-dir", required=True)
    grid.add_argument("--prompt", required=True)
    grid.add_argument("--count", "--n", type=int, default=4)
    grid.add_argument("--slug")
    grid.add_argument("--vary", help="deliberate variants separated by ||")
    grid.add_argument("--ref", action="append", default=[])
    grid.add_argument("--label")
    grid.add_argument("--force", action="store_true")
    provider_flags(grid)
    grid.set_defaults(func=command_grid)
    configure_store(
        subparsers.add_parser(
            "store", help="generate into a project version and receipt"
        )
    )
    return parser, frozenset(subparsers.choices)


def provider_flags(parser: argparse.ArgumentParser) -> None:
    gate = parser.add_mutually_exclusive_group()
    gate.add_argument(
        "--execute", action="store_true", help="run the paid provider call"
    )
    gate.add_argument("--dry-run", action="store_true", help="show the plan (default)")
    parser.add_argument(
        "--timeout",
        type=float,
        help="provider wall seconds; defaults to VISUALS_IMAGE_TIMEOUT or 600",
    )


def command_grid(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir).expanduser().resolve()
    slug = args.slug or out_dir.name
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", slug):
        raise InputError(
            "grid slug must contain letters, numbers, hyphens or underscores"
        )
    if args.count < 1:
        raise InputError("grid count must be positive")
    variations = args.vary.split("||") if args.vary else [""] * args.count
    refs = resolve_refs(args.ref, {}, Path.cwd())
    outputs = [out_dir / f"{slug}-v{i:02}.png" for i in range(1, len(variations) + 1)]
    sheet = out_dir / f"{slug}-grid.png"
    if args.execute:
        if not shutil.which("montage"):
            raise InputError("grid requires ImageMagick montage")
        safe_output(sheet, args.force)
        for path in outputs:
            safe_output(path, args.force)
    for variant, path in zip(variations, outputs, strict=True):
        prompt = args.prompt + (f". Deliberate variant: {variant}" if variant else "")
        _generate(args, path, compile_prompt({}, prompt, "one-off"), refs, "one-off")
    if args.execute:
        run(
            (
                "montage",
                "-label",
                "%f",
                *map(str, outputs),
                "-tile",
                f"{int((len(outputs) - 1) ** 0.5) + 1}x",
                "-geometry",
                "400x400+6+6",
                "-background",
                "black",
                "-fill",
                "white",
                str(sheet),
            )
        )
        print(sheet)
    else:
        print(f"would write contact sheet: {sheet}")
    return 0
