"""Worker side of `present deck build` (tasks 0008, 0017): slides.yaml (or src/build.py) → pptx,
speaker notes from the resolved script version, slide-ID bookkeeping. Runs with the brand bound.

job = {"src": <deck src dir>, "out": <pptx path>, "build": "slides.yaml"|"build.py",
       "notes": {slide_id: text}}
Returns {"slides": [{"id", "step"}], "data": [files used], "custom": [ids], "versions": {...}}.

`component: custom` calls `render(prs, base, slide, cx, dk)` in src/custom.py; `build: build.py`
calls `build(prs, base, cx, dk)` in src/build.py, which returns [(slide_id, [slides])].
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

from .. import customs, library
from . import brand, components as cx, declare, frame, kit as dk


class SlideError(Exception):
    """A declared slide that cannot be built; raised before anything renders."""


def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def validate_slides(
    slides: list[dict[str, Any]], src: Path, uses: dict[str, str] | None = None
) -> list[str]:
    """Every problem in a slides.yaml, each naming the slide ID and field; [] when buildable.

    `uses` maps a `use:` slide's ID to its resolved, frozen library version folder."""
    from .. import schemas

    errs = [f"slides.yaml: {e}" for e in schemas.errors("slides", slides)]
    if errs:
        return errs
    seen: set[str] = set()
    for sl in slides:
        sid = sl["id"]
        if sid in seen:
            errs.append(f"{sid}: duplicate slide id")
        seen.add(sid)
        if "use" in sl:
            if sid not in (uses or {}):
                errs.append(f"{sid}: use: {sl['use']} was not resolved")
                continue
            frag = library.fragment(Path(uses[sid]))
            fe = library.fragment_errors(sid, frag)
            errs += fe or validate_slides(frag, Path(uses[sid]))
            continue
        comp = sl["component"]
        if comp == "custom":
            errs += customs.slide_errors([sl], src)  # module present; with: keys (task 0029)
            continue
        if comp not in declare.CATALOGUE:
            errs.append(
                f"{sid}: unknown component {comp!r} (present components gallery lists them)"
            )
            continue
        errs += customs.key_errors(sid, sl.get("with"))
        v = Draft202012Validator(declare.schema_for(comp))
        for e in sorted(
            v.iter_errors(sl.get("with", {})), key=lambda e: list(e.absolute_path)
        ):
            field = "/".join(str(p) for p in e.absolute_path) or "(with)"
            errs.append(f"{sid}: with.{field}: {e.message}")
    return errs


def select_only(only: list[str], entries: list[dict[str, Any]]) -> tuple[set[str], list[str]]:
    """Resolve `--only` selectors (task 0026) against slide entries: a slide id, or `group:<g>`
    for every `component: custom` slide whose `with.group` is <g>. -> (ids, unknown selectors)."""
    ids: set[str] = set()
    unknown: list[str] = []
    for sel in only:
        if sel.startswith("group:"):
            g = sel[len("group:"):]
            hit = {e["id"] for e in entries if (e.get("with") or {}).get("group") == g}
        else:
            hit = {e["id"] for e in entries if e["id"] == sel}
        if hit:
            ids |= hit
        else:
            unknown.append(sel)
    return ids, unknown


def _render_custom(prs, base, sl, src: Path, cache: dict[str, Any], images: set[str]):
    """One `component: custom` slide (task 0029): the module is `custom_<group>.py` when
    `with.group` names one, else `custom.py`; the slide handed over carries `sources` already
    converted (`cx.src` objects; `with.sources` stays as written); the declared sources get
    the footer unless the module opted out (`declare["sources"] = "manual"`) or drew its own;
    every picture the module places is recorded in `images`."""
    from pptx.shapes.shapetree import _BaseGroupShapes

    w = sl.get("with") or {}
    path = customs.module_path(src, w)
    key = str(path)
    if key not in cache:
        cache[key] = _load_module(path, f"deck_custom_{path.stem}")
    mod = cache[key]
    srcs = declare.sources(w.get("sources"))
    slide = dict(sl)
    slide["sources"] = srcs
    real = _BaseGroupShapes.add_picture

    def spy(self, image_file, *a, **kw):
        if isinstance(image_file, (str, Path)):
            images.add(str(Path(image_file).resolve()))
        return real(self, image_file, *a, **kw)

    _BaseGroupShapes.add_picture = spy
    try:
        made = list(mod.render(prs, base, slide, cx, dk))
    finally:
        _BaseGroupShapes.add_picture = real
    if srcs and customs.sources_mode(path) != "manual":
        for s in made:
            names = {sh.name for sh in s.shapes}
            if "frame-left" in names and not any(n.startswith("source-footer") for n in names):
                cx.source_footer(s, *srcs)
    return made, srcs


def run(job: dict[str, Any]) -> dict[str, Any]:
    src, out = Path(job["src"]), Path(job["out"])
    sys.dont_write_bytecode = True  # a build leaves no __pycache__ in src/ (task 0029)
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))  # custom modules import their siblings' helpers
    images: set[str] = set()
    custom_cache: dict[str, Any] = {}
    notes: dict[str, str] = job.get("notes") or {}
    prs, base = frame.new_deck()
    order: list[Any] = []
    pages: list[dict[str, Any]] = []
    data_used: set[str] = set()
    declare.VISUALS = {k: Path(v) for k, v in (job.get("visuals") or {}).items()}  # task 0009
    custom: list[str] = []
    entries: list[dict[str, Any]] = []  # slides.yaml entries, for --only selectors
    custom_srcs: dict[str, list[Any]] = {}
    wraps: list[str] = []
    cx.NOTES.clear()
    brand.set_scale(job.get("scale"))  # deck.yaml `scale:` (components 2.0.0)
    cx.set_parts(job.get("parts"))  # deck.yaml `parts:`: the contents slide and the progress strips
    if job.get("build", "slides.yaml") == "build.py":
        mod = _load_module(src / "build.py", "deck_build")
        made = mod.build(prs, base, cx, dk)
        for sid, slides in made:
            for k, s in enumerate(slides, 1):
                order.append(s)
                pages.append({"id": sid, "step": k})
    else:
        slides = yaml.safe_load((src / "slides.yaml").read_text(encoding="utf-8")) or []
        if job.get("datasets"):  # dataset: references → their snapshots (task 0022)
            from ..datasnap import substitute

            try:
                slides, used = substitute(slides, job["datasets"], src)
            except ValueError as exc:
                return {"error": "slides_invalid", "problems": [str(exc)]}
            data_used |= used
        entries = slides
        uses: dict[str, str] = job.get("library") or {}
        problems = validate_slides(slides, src, uses)
        if problems:
            return {"error": "slides_invalid", "problems": problems}
        if job.get("only"):  # unknown selectors fail before anything renders
            _, unknown = select_only(job["only"], slides)
            if unknown:
                return {"error": "slides_invalid",
                        "problems": [f"--only: no slide or group named {u!r}" for u in unknown]}
        section = None  # (number, name) of the current one-row contents section
        for sl in slides:
            if "use" in sl:  # a library slide: its frozen fragment, under this slide's ID
                made = []
                for fsl in library.fragment(Path(uses[sl["id"]])):
                    try:
                        made += declare.render_slide(
                            prs, base, fsl, src=Path(uses[sl["id"]]), data_used=None
                        )
                    except (ValueError, KeyError, TypeError) as exc:
                        return {
                            "error": "slide_failed",
                            "problems": [f"{sl['id']} ({sl['use']}): {type(exc).__name__}: {exc}"],
                        }
            elif sl["component"] == "custom":
                try:
                    made, custom_srcs[sl["id"]] = _render_custom(
                        prs, base, sl, src, custom_cache, images
                    )
                except (ValueError, KeyError, TypeError) as exc:
                    return {
                        "error": "slide_failed",
                        "problems": [f"{sl['id']}: {type(exc).__name__}: {exc}"],
                    }
                custom.append(sl["id"])
            else:
                try:
                    made = declare.render_slide(
                        prs, base, sl, src=src, data_used=data_used
                    )
                except (ValueError, KeyError, TypeError) as exc:
                    return {
                        "error": "slide_failed",
                        "problems": [f"{sl['id']}: {type(exc).__name__}: {exc}"],
                    }
            wraps += [f"{sl['id']}: {n_}" for n_ in cx.NOTES]
            cx.NOTES.clear()
            if sl.get("component") == "section_divider":
                w_ = sl.get("with", {})
                mods, on = w_.get("modules"), w_.get("module_on")
                if isinstance(mods, list) and isinstance(on, int):
                    if on < 0:  # an overview contents slide: no section is current
                        section = None
                    else:
                        name_ = mods[on]
                        parts_, pon = w_.get("parts"), w_.get("part_on")
                        if isinstance(parts_, list) and isinstance(pon, int) and 0 <= pon < len(parts_):
                            name_ = f"{name_} · {parts_[pon]}"
                        section = (on + 1, name_)
            elif section is not None:
                for s in made:
                    frame.section_kicker(s, *section)
            for k, s in enumerate(made, 1):
                order.append(s)
                page = {"id": sl["id"], "step": k}
                if custom_srcs.get(sl["id"]):
                    page["sources"] = [str(x) for x in custom_srcs[sl["id"]]]
                pages.append(page)
    for s, p in zip(order, pages):
        if p["id"] in notes:
            dk.set_notes(s, notes[p["id"]])
    keep = None
    total_pages = len(order)
    if job.get("only"):  # a preview of some slides: numbered against the whole deck (task 0026)
        want, unknown = select_only(job["only"], entries or [{"id": p["id"]} for p in pages])
        if unknown:
            return {"error": "slides_invalid",
                    "problems": [f"--only: no slide or group named {u!r}" for u in unknown]}
        for i, p in enumerate(pages, 1):
            p["position"] = i
        keep_idx = [i for i, p in enumerate(pages) if p["id"] in want]
        keep = [order[i] for i in keep_idx]
        frame.finish(prs, order, keep)
        order = keep
        pages = [pages[i] for i in keep_idx]
    else:
        frame.finish(prs, order)
    overruns = []  # advisory: shapes that run into the clearance above the footer (1.2.0)
    limit = cx.Y1 + int(0.02 * cx.IN)
    for s, p in zip(order, pages):
        names = {sh.name for sh in s.shapes}
        if "frame-left" not in names:
            continue  # full-bleed slides have no footer
        for sh in s.shapes:
            if sh.name.startswith(("frame-", "source-footer")) or sh.top is None:
                continue
            if sh.top < dk.FOOTER_TOP and sh.top + sh.height > limit:
                overruns.append(
                    {"id": p["id"], "step": p["step"], "shape": sh.name,
                     "by_in": round((sh.top + sh.height - cx.Y1) / cx.IN, 2)}
                )
    for i in images:  # a picture a custom module placed from src/ is a used data file
        try:
            data_used.add(Path(i).relative_to(src.resolve()).as_posix())
        except ValueError:
            pass
    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out))
    return {
        "slides": pages,
        "total_pages": total_pages,
        "data": sorted(data_used),
        "custom": custom,
        "images": sorted(images),
        "notes": wraps,
        "overruns": overruns,
        "versions": {
            "engine": dk.ENGINE_VERSION,
            "components": cx.COMPONENTS_VERSION,
            "tokens": brand.identity(),
        },
    }
