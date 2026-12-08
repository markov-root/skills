"""Check registry: concern-named checks, engines as implementations (ADR 0010 §1)."""

from __future__ import annotations

DEFAULT_SET = ("copyedit", "grammar", "spelling", "markdown", "sources")
PROOFING = ("copyedit", "grammar", "spelling", "markdown", "links", "sources", "ai")
ANALYTICAL = ("quality", "logic", "citations", "reading-map")
ALL = PROOFING + ANALYTICAL


def catalogue(name):
    if name == "sources":
        from ..emissions import SOURCE_CATALOGUE
        return SOURCE_CATALOGUE
    if name == "quality":
        from .quality_policy import QUALITY_CATALOGUE
        return QUALITY_CATALOGUE
    if name == "logic":
        from .logic import LOGIC_CATALOGUE
        return LOGIC_CATALOGUE
    if name == "reading-map":
        from . import reading_map
        return getattr(reading_map, "READING_CATALOGUE", {})
    if name == "citations":
        from .citations import KEYS, _catalogue
        return {key: _catalogue(key) for key in KEYS}
    return {}


def get(name: str):
    if name == "sources":
        from .sources import Sources

        return Sources()
    if name in ("grammar", "spelling"):
        from .languagetool import LanguageTool

        return LanguageTool(name)
    if name == "copyedit":
        from .copyedit import Copyedit

        return Copyedit()
    if name == "markdown":
        from .markdown import Markdown

        return Markdown()
    if name == "links":
        from .links import Links

        return Links()
    if name == "ai":
        from .ai import AI

        return AI()
    if name == "quality":
        from .quality import Quality
        return Quality()
    if name == "logic":
        from .logic import Logic
        return Logic()
    if name == "citations":
        from .citations import Citations
        return Citations()
    if name == "reading-map":
        from .reading_map import ReadingMap
        return ReadingMap()
    raise KeyError(name)
