"""Authored-render engine — serve the web root, drive headless Chrome over
the frame manifest, wait on an explicit readiness signal, capture frames.

Ported from the reference corpus's `_shared/render/render.sh`, whose
load-bearing behaviour is preserved exactly: the server binds a
kernel-allocated port (never a fixed one, never a killed process), the WEB
ROOT (task 0017: declared in visuals.toml, independent of the project root,
so masters can reference shared assets by absolute path) is served, and every
failure is loud and names its cause.

The one deliberate departure is criterion 2: rendering waits on an explicit
readiness signal on `document.documentElement` — `dataset.ready === "true"`
or `dataset.rendered === "true"`, the corpus's own existing convention —
with a real-time deadline, not a fixed virtual-time budget — the corpus's
`--virtual-time-budget=6000` is a timeout masquerading as readiness. The
transport is CDP over `--remote-debugging-pipe` (fd 3/4, NUL-delimited JSON):
stdlib-only, no websocket, no extra dependency.

Three readiness outcomes, exactly as criterion 2 splits them:

- the page implements the signal and fires it in time -> capture; the receipt
  records `readiness: "signal"`;
- the page implements the signal but never fires it -> loud failure naming the
  frame, the attributes polled, and that no value appeared (AC-5: a stuck
  page and a detection error are indistinguishable here, so the message
  asserts neither);
- the page does not implement the signal -> bounded `--virtual-time-budget`
  fallback (the corpus budget); the receipt records `readiness:
  "fallback-budget"`, so the fallback is never silent.

Whether a page implements the signal is decided BEFORE rendering, by a static
scan of the served master and its bounded same-origin scripts for the
documentElement-qualified marker — element-qualified, not a substring scan:
`_shared/source-credit.js` sets `this.dataset.ready` on its own custom
element, which a substring scan matched and then misdiagnosed the whole page
(task 0017 D3).

Task 0005 owns this module. `config.py` (task 0003) and `theme.py` (task 0004)
are consumed lazily inside the functions that need them, with honest
degradation when absent — they are never created here (seam contract).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from browser import Chrome, DEFAULT_READINESS_TIMEOUT_S, StaticServer, find_chrome, page_implements_signal
from render_inputs import (
    MANIFEST_NAME, Frame, RenderError, RenderInputError, RenderUnavailable as RenderUnavailable,
    check_source_under_root, env_viewport, load_config, locate_visual, normalise_basename as normalise_basename, parse_manifest,
)
from release_version import VersionError, load_version
from store import (
    FrameReceipt,
    VERSION_RE,
    build_receipt,
    chrome_version_of,
    derive_next_version,
    emit_previews,
    repository_state,
    repoint_latest,
    sha256_file,
    stage_and_commit,
    write_receipt,
)

# Compatibility: remove after one shipped release and confirming no external users.
_Chrome = Chrome
_Server = StaticServer

DEFAULT_BUDGET_MS = 6000  # corpus compatibility fallback
PREVIEW_FALLBACK_WIDTH = 640

_CSS_LINK_RE = re.compile(
    r"<link[^>]*\brel=[\"']stylesheet[\"'][^>]*\bhref=[\"']([^\"']+)[\"']", re.I
)
_ABS_REF_RES = (
    re.compile(r"\b(?:src|href)\s*=\s*[\"'](/[^\"'#?]+)[\"']", re.I),
    re.compile(r"url\(\s*[\"']?(/[^\"')]+)[\"']?\s*\)", re.I),
)
#: Bound on the per-frame asset scan (AC-2): the master plus its local
#: stylesheets, each probed once. A transitive crawl of every referenced
#: asset is a different feature — this scan answers only "would the frame's
#: absolute references resolve under the web root".
MAX_SCANNED_ASSETS = 60


def skill_version() -> str:
    """Use the same installed release metadata as the CLI."""
    try:
        return load_version()
    except VersionError as exc:
        raise RenderError(str(exc)) from None


def _collect_absolute_refs(text: str, into: dict[str, str]) -> None:
    """Collect web-root-absolute references ('/…') from one document into
    `into` keyed by path (dedup), ignoring protocol-relative and external
    absolute URLs (those are outside the render's contract)."""
    for regex in _ABS_REF_RES:
        for ref in regex.findall(text):
            if ref.startswith("//"):
                continue
            into.setdefault(ref, ref)


def unresolved_absolute_references(server: StaticServer, src_rel: str, frame: Frame) -> list[str]:
    """Absolute references the served web root cannot answer (task 0017 AC-2).

    Bounded: the frame master plus its local stylesheets, each scanned once,
    up to MAX_SCANNED_ASSETS references — a transitive crawl of every asset
    is a different feature. Reports the reference AND the web root it was
    resolved against, because 'brand.css not found' sends someone hunting
    for a missing file when the actual mistake is the wrong web root. Used by
    the render pipeline to emit a loud, NAMED, non-blocking finding (ADR 0004:
    the blocking set stays at four) — a degraded frame must never be silent.
    """
    refs: dict[str, str] = {}
    try:
        html = server.fetch(src_rel, frame.url).decode("utf-8", "replace")
    except RenderError:
        return []  # the frame render itself reports the fetch failure
    _collect_absolute_refs(html, refs)
    for link in _CSS_LINK_RE.findall(html)[:MAX_SCANNED_ASSETS]:
        if link.startswith(("http://", "https://", "//", "data:")):
            continue  # external stylesheets are outside the render's contract
        try:
            css = server.fetch(src_rel, link).decode("utf-8", "replace")
        except RenderError:
            continue  # a missing local stylesheet is caught via the url refs
        _collect_absolute_refs(css, refs)
    return [ref for ref in sorted(refs) if not server.serves(ref)]


def _asset_warning(frame: Frame, ref: str, web_root: Path) -> str:
    return (
        f"absolute reference {ref!r} in frame {frame.name!r} does not resolve "
        f"under web root {web_root.resolve()} — the frame may render degraded "
        "(fallback fonts, missing colours or logos); reported, not blocked (ADR 0004)"
    )


def budget_render(
    chrome: str, url: str, out_path: Path, width: int, height: int,
    budget_ms: int, name: str,
) -> None:
    """The bounded-budget fallback: the corpus renderer's exact invocation.

    Used only for pages that do not implement the readiness signal; the receipt
    records `readiness: "fallback-budget"` so the fallback path is never silent.
    """
    profile = Path(tempfile.mkdtemp(prefix="visuals-budget-"))
    try:
        proc = subprocess.run(
            [chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
             f"--user-data-dir={profile}",
             f"--window-size={width},{height}", "--force-device-scale-factor=1",
             f"--virtual-time-budget={budget_ms}", "--default-background-color=FFFFFFFF",
             f"--screenshot={out_path}", url],
            capture_output=True, text=True, timeout=300,
        )
    except subprocess.TimeoutExpired as exc:
        raise RenderError(f"chrome timed out on {url} for frame {name!r}") from exc
    finally:
        shutil.rmtree(profile, ignore_errors=True)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()
        detail = tail[-1] if tail else f"exit {proc.returncode}"
        raise RenderError(f"chrome failed on {url} for frame {name!r}: {detail}")
    if not out_path.is_file() or out_path.stat().st_size == 0:
        raise RenderError(f"empty render for frame {name!r} ({url})")


# --------------------------------------------------------------------------
# the render pipeline
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class RenderOutcome:
    version: str
    version_dir: Path
    receipt: dict
    frames: list[FrameReceipt]
    warnings: list[str]
    deterministic: bool | None  # None = not checked; False = reported non-deterministic


def render_visual(
    *,
    slug: str,
    start: Path,
    level: str = "patch",
    into: str | None = None,
    check: bool = False,
    readiness_timeout: float = DEFAULT_READINESS_TIMEOUT_S,
    budget_ms: int = DEFAULT_BUDGET_MS,
    renderer_version: str = "",
    publish: bool = True,
) -> RenderOutcome:
    """Render every frame of a visual's manifest into a new immutable version.

    Pipeline (task 0005): resolve config lazily, locate the visual, parse and
    normalise the manifest, derive the version (an explicit migration target is
    accepted but refused if it exists), render each frame on the readiness
    signal or the bounded-budget fallback (recorded per frame), emit previews
    automatically, write the hashed receipt, commit atomically, and repoint
    `latest` only after every frame succeeded.
    """
    start = Path(start)
    config, config_resolved = load_config(start)
    visual_dir, source_dir, web_root = locate_visual(slug, start, config_resolved)
    check_source_under_root(source_dir, web_root)
    manifest_path = source_dir / MANIFEST_NAME
    frames, warnings = parse_manifest(manifest_path)

    profile_name: str | None = None
    delivery_scale: float | None = None
    if config_resolved is not None:
        profile = config_resolved.canvas_profiles[config_resolved.default_profile]
        width, height = profile.width, profile.height
        profile_name = profile.name
        delivery_scale = profile.delivery_scale
    else:
        width, height = env_viewport()
    viewport = f"{width}x{height} @1x"

    src_rel = source_dir.resolve().relative_to(web_root.resolve()).as_posix()
    if into is not None:
        if not VERSION_RE.match(into):
            raise RenderError(f"malformed version {into!r} (expected vX.Y.Z)")
        version = into
    else:
        version = derive_next_version(visual_dir, level)
    if config_resolved is None:
        warnings.append(
            "config resolution unavailable: canvas profile, theme, and project root "
            "resolved by fallback (receipt fields null with resolution 'unavailable')"
        )

    chrome = find_chrome()
    theme_receipt = _resolve_theme_receipt(config, config_resolved)
    # Repository state must be captured BEFORE staging creates untracked
    # artifacts inside the repo — otherwise the render pollutes its own
    # measurement of the source tree (the thing the receipt is about).
    repository = repository_state(web_root)

    outcome: dict = {}

    def builder(staging: Path) -> None:
        asset_warnings: list[str] = []
        frame_receipts = _render_frames(
            web_root=web_root, src_rel=src_rel, frames=frames, out_dir=staging,
            chrome=chrome, width=width, height=height,
            readiness_timeout=readiness_timeout, budget_ms=budget_ms,
            asset_warnings=asset_warnings,
        )
        warnings.extend(asset_warnings)  # AC-2: loud, named, non-blocking
        deterministic: bool | None = None
        if check:
            second = _render_second_pass(
                visual_dir=staging.parent, src_rel=src_rel, frames=frames,
                chrome=chrome, web_root=web_root, width=width, height=height,
                readiness_timeout=readiness_timeout, budget_ms=budget_ms,
            )
            mismatches = [
                f.name for f, s in zip(frame_receipts, second) if f.sha256 != s.sha256
            ]
            deterministic = not mismatches
            outcome["deterministic"] = deterministic
            if mismatches:
                warnings.append(
                    "NON-DETERMINISTIC: frames " + ", ".join(mismatches)
                    + " produced different content hashes across two identical-input "
                    "renders — reported, not silently accepted"
                )
        preview_width = _preview_width(width, delivery_scale)
        sheet_colors = _sheet_colors(config, config_resolved)
        if sheet_colors is None and config_resolved is not None:
            warnings.append(
                "contact sheet uses non-hex defaults (white/black): theme tokens "
                "unavailable for sheet colours"
            )
        emit_previews(staging, [f.name for f in frames], preview_width,
                      colors=sheet_colors)
        receipt = build_receipt(
            rendered_at=datetime.now().astimezone().isoformat(timespec="seconds"),
            source=src_rel,
            manifest=os.path.relpath(manifest_path, staging),
            root_rel=web_root.name,
            canvas_profile=(
                {"name": profile_name, "width": width, "height": height,
                 "delivery_scale": delivery_scale, "resolution": "resolved"}
                if profile_name else
                {"resolution": "unavailable", "width": width, "height": height}
            ),
            viewport=viewport,
            renderer={"engine": "visuals render", "skill": renderer_version or skill_version(),
                      "chrome": chrome_version_of(chrome)},
            repository=repository,
            theme=theme_receipt,
            frames=frame_receipts,
            warnings=warnings,
        )
        write_receipt(staging, receipt)
        outcome["receipt"] = receipt

    stage_and_commit(visual_dir, version, builder)
    if publish:
        repoint_latest(visual_dir, version)
    return RenderOutcome(
        version=version,
        version_dir=visual_dir / version,
        receipt=outcome["receipt"],
        frames=frame_receipts_from(outcome),
        warnings=warnings,
        deterministic=outcome.get("deterministic"),
    )


def frame_receipts_from(outcome: dict) -> list[FrameReceipt]:
    """Per-frame receipts from the committed render, for callers that report them."""
    return [
        FrameReceipt(name=f["name"], bytes_=f["bytes"], sha256=f["sha256"],
                     readiness=f["readiness"])
        for f in outcome["receipt"]["frames"]
    ]


def _render_second_pass(
    *,
    visual_dir: Path,
    src_rel: str,
    frames: list[Frame],
    chrome: str,
    web_root: Path,
    width: int,
    height: int,
    readiness_timeout: float,
    budget_ms: int,
) -> list[FrameReceipt]:
    """Second identical-input pass for the criterion-8 determinism check.

    Lands in a private directory NEXT TO the staging — never inside it, because
    a version directory contains only delivered artifacts — and is removed
    afterwards, including on failure.
    """
    check_dir = visual_dir / f".staging-check-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    check_dir.mkdir(parents=True)
    try:
        return _render_frames(
            web_root=web_root, src_rel=src_rel, frames=frames, out_dir=check_dir,
            chrome=chrome, width=width, height=height,
            readiness_timeout=readiness_timeout, budget_ms=budget_ms,
        )
    finally:
        shutil.rmtree(check_dir, ignore_errors=True)


def _sheet_colors(config, config_resolved) -> dict[str, str] | None:
    """Contact-sheet colours from the resolved theme's background/text roles.

    Hex values only ever come from the theme token vocabulary — never hardcoded
    here. Returns None when the theme is unavailable, letting the store use its
    non-hex mechanical defaults (the fallback is recorded as a warning).
    """
    if config is None or config_resolved is None:
        return None
    try:
        import theme  # noqa: PLC0415  (task 0004's interface, consumed lazily)
    except ImportError:
        return None
    try:
        resolved_theme = theme.resolve_theme(config_resolved.theme, config_resolved)
        flat = theme.flatten_tokens(resolved_theme.tokens)
        background = flat.get("colour.roles.background.surface.hex")
        label = flat.get("colour.roles.text.body.hex")
        if background and label:
            return {"background": background, "label": label}
    except Exception:
        return None
    return None


def _resolve_theme_receipt(config, config_resolved) -> dict:
    """Receipt section for the resolved theme, or honest unavailability.

    The theme module (task 0004) and ResolvedConfig.theme (task 0003) are both
    consumed lazily per the seam contract. The receipt records the theme's name,
    its resolution steps, and a digest of the tokens — never the tokens
    themselves, which would make the receipt a second copy of the theme
    (audit F7).
    """
    if config is None or config_resolved is None:
        return {"resolution": "unavailable",
                "note": "config resolution unavailable; theme not resolvable"}
    try:
        import theme  # noqa: PLC0415  (task 0004's interface, consumed lazily)
    except ImportError:
        return {"resolution": "unavailable",
                "note": "theme resolution module not present in this build"}
    theme_ref = config_resolved.theme  # str name/path or inline Mapping (ruling 2)
    try:
        resolved_theme = theme.resolve_theme(theme_ref, config_resolved)
    except theme.ThemeSchemaError as exc:
        # An invalid theme is an input error, not an unavailable capability:
        # recording `resolution: unavailable` would ship a render that silently
        # ignored the project's declared theme (task 0027).
        raise RenderInputError(
            f"the project theme is invalid: {exc}; run `visuals theme check` "
            "for every problem in it"
        ) from None
    except Exception as exc:
        return {"resolution": "unavailable", "note": f"theme could not be resolved: {exc}"}
    tokens_json = json.dumps(resolved_theme.tokens, sort_keys=True, default=str)
    return {
        "name": resolved_theme.name,
        "steps_consulted": list(resolved_theme.steps_consulted),
        "resolution_steps": dict(resolved_theme.resolution_steps),
        "tokens_digest": hashlib.sha256(tokens_json.encode()).hexdigest(),
        "token_count": len(resolved_theme.tokens),
    }


def _render_frames(
    *,
    web_root: Path,
    src_rel: str,
    frames: list[Frame],
    out_dir: Path,
    chrome: str,
    width: int,
    height: int,
    readiness_timeout: float,
    budget_ms: int,
    asset_warnings: list[str] | None = None,
) -> list[FrameReceipt]:
    """Render every frame into `out_dir`; fail loudly naming the frame.

    One Chrome process serves the whole pass; each frame gets its own CDP
    target (created at its final URL) or a bounded-budget fallback shot. The
    CDP chrome launches lazily — a manifest whose frames all take the budget
    fallback never launches one. When `asset_warnings` is given, each frame's
    absolute references are probed against the web root first (task 0017
    AC-2) and every unresolvable one is reported loudly there — the second
    determinism pass omits the scan (identical warnings, already reported).
    """
    server = StaticServer(web_root)
    holder: list = [None]  # the lazy Chrome session, closed in finally
    results: list[FrameReceipt] = []
    try:
        if asset_warnings is not None:
            seen: set[str] = set()
            for frame in frames:
                for ref in unresolved_absolute_references(server, src_rel, frame):
                    key = f"{frame.name}\x00{ref}"
                    if key not in seen:
                        seen.add(key)
                        asset_warnings.append(_asset_warning(frame, ref, web_root))
        for frame in frames:
            results.append(_render_frame(
                server=server, frame=frame, src_rel=src_rel, out_dir=out_dir,
                chrome=chrome, session_holder=holder, width=width, height=height,
                readiness_timeout=readiness_timeout, budget_ms=budget_ms,
            ))
        return results
    finally:
        if holder[0] is not None:
            holder[0].close()
        server.close()


def _render_frame(
    *,
    server: StaticServer,
    frame: Frame,
    src_rel: str,
    out_dir: Path,
    chrome: str,
    session_holder: list,
    width: int,
    height: int,
    readiness_timeout: float,
    budget_ms: int,
) -> FrameReceipt:
    """One frame: decide the readiness path, capture, validate, record.

    Criterion 9's zero-byte condition is checked on BOTH paths; a Chrome error
    or a timeout names the frame and its URL. The CDP chrome is launched
    lazily via `session_holder[0]` — a manifest whose frames all take the
    budget fallback never launches one.
    """
    out_path = out_dir / f"{frame.name}.png"
    if page_implements_signal(server, src_rel, frame.url):
        if session_holder[0] is None:
            session_holder[0] = Chrome(chrome)
        url = server.url(src_rel, frame.url)
        data = session_holder[0].render_frame(url, frame.name, width, height,
                                              readiness_timeout)
        out_path.write_bytes(data)
        readiness = "signal"
    else:
        budget_render(chrome, server.url(src_rel, frame.url), out_path,
                      width, height, budget_ms, frame.name)
        readiness = "fallback-budget"
    if not out_path.is_file() or out_path.stat().st_size == 0:
        raise RenderError(f"empty render for frame {frame.name!r} ({frame.url})")
    return FrameReceipt(name=f"{frame.name}.png", bytes_=out_path.stat().st_size,
                        sha256=sha256_file(out_path), readiness=readiness)


def _preview_width(width: int, delivery_scale: float | None) -> int:
    """Preview width from the profile's delivery scale; 640 for a 1920 canvas."""
    if delivery_scale:
        return max(1, round(width * delivery_scale))
    return PREVIEW_FALLBACK_WIDTH
