"""The source register and footer sources (task 0028; deck standard "One sourcing rule").

`research/sources.yaml` is the talk's register (key, publisher, title, short, date, url, slides).
Every slide's footer `sources:` in a module's `deck/src/slides.yaml` should be a register entry.
Reads only; nothing here edits the register or a deck. URL liveness lives in `liveness`, and is
the one function that touches the network (the command calls it only behind --network).
"""

from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass
class Entry:
    key: str
    short: str
    url: str | None
    title: str = ""
    publisher: str = ""


@dataclass
class Footer:
    slide: str
    module: str
    text: str  # the label as written, or the str source
    short: str  # the footer's de-duplication label
    url: str | None


def norm_url(url: str | None) -> str | None:
    if not url:
        return None
    u = urllib.parse.urlsplit(url.strip())
    path = u.path.rstrip("/")
    return f"{u.scheme.lower()}://{u.netloc.lower()}{path}" + (f"?{u.query}" if u.query else "")


def load_register(path: Path) -> tuple[list[Entry], str | None]:
    """(entries, problem). A missing register is a problem, not an exception."""
    if not path.is_file():
        return [], f"{path.name} does not exist"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        return [], f"{path.name} is not valid YAML: {exc}"
    items = data.get("sources") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return [], f"{path.name} holds no `sources:` list"
    out = []
    for i, it in enumerate(items, 1):
        if not isinstance(it, dict):
            continue
        out.append(
            Entry(
                str(it.get("key") or f"#{i}"),
                str(it.get("short") or it.get("title") or ""),
                it.get("url"),
                str(it.get("title") or ""),
                str(it.get("publisher") or ""),
            )
        )
    return out, None


def _footer_one(slide: str, module: str, s: Any) -> Footer | None:
    if isinstance(s, str):
        return Footer(slide, module, s, s, None)
    if not isinstance(s, dict):
        return None
    url = s.get("url")
    if s.get("short"):
        short = str(s["short"])
    elif "text" in s:
        short = str(s["text"])
    elif "dataset" in s:
        short = f"{s.get('publisher', '')} data to {_month(s.get('data_to'))}"
    else:
        short = f"{s.get('publisher', '')}, {_month(s.get('when'))}"
    text = str(s.get("text") or s.get("title") or s.get("dataset") or short)
    return Footer(slide, module, text, short, url)


_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def _month(when: Any) -> str:
    """The deck library's own short date (`Nov 2026`); a non-ISO value is used as written."""
    s = str(when)
    m = re.fullmatch(r"(\d{4})-(\d{2})(?:-\d{2})?", s)
    return f"{_MONTHS[int(m.group(2)) - 1]} {m.group(1)}" if m else s


def footers(talk: Path) -> tuple[list[Footer], list[str]]:
    """Every footer source of every declarative deck in the talk, and the decks it could not read."""
    out: list[Footer] = []
    skipped: list[str] = []
    for slides_yaml in sorted(talk.glob("modules/*/deck/src/slides.yaml")):
        module = slides_yaml.parts[-4]
        try:
            slides = yaml.safe_load(slides_yaml.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            slides = None
        if not isinstance(slides, list):
            skipped.append(f"{module}: slides.yaml unreadable")
            continue
        for sl in slides:
            if not isinstance(sl, dict):
                continue
            for s in sl.get("sources") or []:
                f = _footer_one(str(sl.get("id", "?")), module, s)
                if f:
                    out.append(f)
    for custom in sorted(talk.glob("modules/*/deck/src/custom*.py")) + sorted(talk.glob("modules/*/deck/src/build.py")):
        skipped.append(f"{custom.relative_to(talk)}: Python deck; its footer sources are not read")
    return out, skipped


def _matches(f: Footer, e: Entry) -> bool:
    if f.url and e.url:
        return norm_url(f.url) == norm_url(e.url)
    return not f.url and f.short.strip().lower() in (e.short.strip().lower(), e.title.strip().lower())


def analyse(entries: list[Entry], feet: list[Footer], max_per_slide: int | None = None) -> dict[str, Any]:
    cited = {e.key: [f for f in feet if _matches(f, e)] for e in entries}
    unused = [e for e in entries if not cited[e.key]]
    uncatalogued = [f for f in feet if not any(_matches(f, e) for e in entries)]
    collisions: list[dict[str, Any]] = []
    by_short: dict[str, list[Entry]] = {}
    for e in entries:
        by_short.setdefault(e.short.strip().lower(), []).append(e)
    for short, group in by_short.items():
        urls = {norm_url(e.url) for e in group}
        if short and len(group) > 1 and len(urls) > 1:
            collisions.append({"scope": "register", "short": group[0].short,
                               "keys": [e.key for e in group], "slides": [],
                               "message": f"register entries {', '.join(e.key for e in group)} share the "
                               f"label {group[0].short!r} but link to different pages; footers that "
                               "de-duplicate by label drop one link"})
    per_slide: dict[tuple[str, str], list[Footer]] = {}
    for f in feet:
        per_slide.setdefault((f.module, f.slide), []).append(f)
    for (module, slide), group in per_slide.items():
        seen: dict[str, Footer] = {}
        for f in group:
            k = f.short.strip().lower()
            if k in seen and norm_url(seen[k].url) != norm_url(f.url):
                collisions.append({"scope": "slide", "short": f.short, "keys": [], "slides": [slide],
                                   "message": f"slide {slide!r} ({module}) has two different sources "
                                   f"labelled {f.short!r}; the footer drops one link"})
            seen.setdefault(k, f)
    crowded = []
    if max_per_slide:
        crowded = [{"module": m, "slide": s, "count": len(g)} for (m, s), g in per_slide.items()
                   if len(g) > max_per_slide]
    return {"cited": {k: len(v) for k, v in cited.items()}, "unused": unused,
            "uncatalogued": uncatalogued, "collisions": collisions, "crowded": crowded}


def liveness(urls: list[str], timeout: float = 15.0) -> list[dict[str, Any]]:
    """HEAD (then GET) each URL once. The only network access in this module."""
    import urllib.error
    import urllib.request

    out = []
    for u in urls:
        status: Any = None
        err = ""
        for method in ("HEAD", "GET"):
            req = urllib.request.Request(u, method=method, headers={"User-Agent": "present-sources/1"})
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    status = r.status
                break
            except urllib.error.HTTPError as exc:
                status, err = exc.code, str(exc)
                if exc.code not in (403, 405, 501):
                    break
            except (urllib.error.URLError, OSError, ValueError) as exc:
                err = str(exc)
                break
        out.append({"url": u, "status": status, "ok": isinstance(status, int) and status < 400,
                    "error": "" if isinstance(status, int) and status < 400 else err})
    return out
