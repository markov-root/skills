"""Resolve visual source, manifest, and viewport for the authored engines."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_VIEWPORT = (1920, 1080)
MANIFEST_NAME = "frames.txt"


class RenderError(Exception):
    """A blocking render failure. The message names the cause; never a traceback."""


class RenderInputError(RenderError):
    """The project's own input is invalid (exit 2); fix the named key."""


class RenderUnavailable(RenderError):
    """The environment cannot render (e.g. no browser). Exit code 3, not 1."""


# --------------------------------------------------------------------------
# frame manifest — basenames taken from the manifest, normalised (criterion 5)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Frame:
    name: str  # normalised output basename, WITHOUT extension
    url: str  # frame URL relative to the source directory
    requested: str  # the manifest's original basename field
    line: int  # 1-based manifest line, for failure messages


def normalise_basename(raw: str) -> tuple[str, bool]:
    """Strip trailing extensions from a manifest basename; report that we did.

    The `.png.png` defect class (audit F5: five shipped outputs) comes from
    writing an extension into the manifest's basename field. An
    extension-bearing basename is ACCEPTED and normalised, with a warning —
    the defect becomes unconstructable rather than punished. A `.png`
    suffix is stripped repeatedly (any case, the defect class itself); one
    residual extension of any other kind is then stripped once.
    """
    name = raw
    normalised = False
    while name.lower().endswith(".png"):
        name = name[:-4]
        normalised = True
    stem, dot, ext = name.rpartition(".")
    if dot and stem and ext and normalised is False and ext.isalnum():
        name, normalised = stem, True
    if not name or set(name) <= {".", "_", "-"}:
        raise RenderError(f"malformed output name {raw!r} in frame manifest")
    return name, normalised


def parse_manifest(path: Path) -> tuple[list[Frame], list[str]]:
    """Parse the manifest. Fails loudly (criterion 9): a missing manifest and a
    line naming a frame but carrying no URL each name their cause."""
    if not path.is_file():
        raise RenderError(f"no frame manifest at {path}")
    frames: list[Frame] = []
    warnings: list[str] = []
    seen: dict[str, int] = {}
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        requested = parts[0]
        if len(parts) != 2 or not parts[1].strip():
            raise RenderError(
                f"manifest line {lineno} in {path} names frame {requested!r} "
                "but has no URL"
            )
        name, changed = normalise_basename(requested)
        if changed:
            warnings.append(
                f"manifest line {lineno}: basename {requested!r} carries an extension; "
                f"normalised to {name!r}"
            )
        if name in seen:
            raise RenderError(
                f"manifest line {lineno}: output name {name!r} duplicates line {seen[name]} "
                "(malformed output name)"
            )
        seen[name] = lineno
        frames.append(Frame(name=name, url=parts[1].strip(), requested=requested, line=lineno))
    if not frames:
        raise RenderError(f"manifest {path} contained no frames")
    return frames, warnings


# --------------------------------------------------------------------------
# locating the visual and the web root
# --------------------------------------------------------------------------


def load_config(start: Path):
    """Lazily load task 0003's config interface; honest degradation when absent.

    Returns (module, ResolvedConfig | None). A None module means 'not in this
    build' — the receipt records that with `resolution: unavailable`; it never
    means 'invent a project'. A found-but-invalid config is raised loudly.
    """
    try:
        import config  # noqa: PLC0415
    except ImportError:
        return None, None
    try:
        return config, config.resolve_config(start)
    except Exception as exc:
        raise RenderError(f"project config is invalid: {exc}") from exc


def _fallback_web_root(source_dir: Path) -> Path:
    """Without config: nearest ancestor holding visuals.toml, else the source
    directory itself (approved default; recorded in the receipt)."""
    for base in [source_dir.resolve(), *source_dir.resolve().parents]:
        if (base / "visuals.toml").is_file():
            return base
    return source_dir


def locate_visual(slug: str, start: Path, config_resolved) -> tuple[Path, Path, Path]:
    """Return (visual_dir, source_dir, web_root).

    Task 0017 D2: the slug is resolved through `discovery.discover_visuals` —
    the SAME walk `index` and `validate` use — so a visual any command can
    see is a visual every command can see. With a resolved config the project
    root owns the store and the config's web_root is served; without one,
    ancestors of `start` are searched upward (approved fallback). An
    ambiguous slug names every candidate.
    """
    import discovery  # noqa: PLC0415  (shared capability domain — one definition)

    def resolve_under(root: Path) -> Path | None:
        """One visual under `root` matching `slug`: by unique basename (the
        way index/validate name visuals) or by path relative to the root
        (`slug`, or `visuals/<slug>` for the store's own nesting)."""
        root = root.resolve()
        matches = []
        for d in discovery.discover_visuals(root):
            rel = d.relative_to(root).as_posix()
            if d.name == slug or rel == slug or rel == f"visuals/{slug}":
                matches.append(d)
        if len(matches) == 1:
            return matches[0]
        if not matches:
            return None
        raise RenderError(
            f"ambiguous visual {slug!r} under project root {root}: "
            + ", ".join(str(m) for m in matches)
        )

    if config_resolved is not None:
        found = resolve_under(config_resolved.root)
        if found is None:
            raise RenderError(
                f"no visual directory {slug!r} under project root "
                f"{config_resolved.root} — discovery walks the whole tree, so "
                "a visual index or validate can see cannot be unrenderable"
            )
        return found, found / "source", config_resolved.web_root
    for base in [start.resolve(), *start.resolve().parents]:
        found = resolve_under(base)
        if found is not None:
            return found, found / "source", _fallback_web_root(found / "source")
    raise RenderError(
        f"no visual directory {slug!r} found walking up from {start} "
        "(discovery accepts a directory holding a source master or rendered "
        "versions)"
    )


def check_source_under_root(source_dir: Path, web_root: Path) -> None:
    """Criterion 9: a source directory outside the served web root fails loudly."""
    src = source_dir.resolve()
    root = web_root.resolve()
    if src != root and root not in src.parents:
        raise RenderError(
            f"source directory {source_dir} is outside the web root {web_root} "
            "(the web root is served; the source must live under it)"
        )


def env_viewport() -> tuple[int, int]:
    """Fallback viewport from the render.sh environment contract (RENDER_WIDTH/RENDER_HEIGHT),
    or the corpus default. Used only when config resolution is unavailable."""
    def positive(name: str, default: int) -> int:
        raw = os.environ.get(name, "").strip()
        if not raw:
            return default
        if not raw.isdigit() or int(raw) == 0:
            raise RenderError(f"{name} must be a positive integer, got {raw!r}")
        return int(raw)

    return (positive("RENDER_WIDTH", DEFAULT_VIEWPORT[0]),
            positive("RENDER_HEIGHT", DEFAULT_VIEWPORT[1]))
