"""Check registry: concern-named checks, engines as implementations (ADR 0010 §1)."""

from __future__ import annotations

DEFAULT_SET = ("copyedit", "grammar", "spelling", "markdown", "sources")
ALL = ("copyedit", "grammar", "spelling", "markdown", "links", "sources", "ai")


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
    raise KeyError(name)
