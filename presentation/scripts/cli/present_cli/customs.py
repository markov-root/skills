"""Custom-module contract for `component: custom` slides (task 0029). Brand-free: the static
checks here run in `deck check` and in the build worker alike.

A custom slide's module is `src/custom_<group>.py` when its `with: {group: <name>}` names an
existing file, otherwise `src/custom.py`. A module may declare, as a module-level LITERAL (read
with `ast`, never imported, so `deck check` needs no brand):

    declare = {
        "with": ["fn", "title", "lit"],            # or {"*": [...common], "<fn>": [...own]}
        "sources": "auto",                         # "manual": the module draws its own footer
    }

`with:` keys are then validated (a typo fails `deck check` naming the key). Keys that are not
strings are always rejected: YAML 1.1 reads an unquoted `on:`/`yes:` as True and `off:`/`no:` as
False. `group` and `sources` are always accepted.
"""

from __future__ import annotations

import ast
import difflib
import subprocess
from pathlib import Path
from typing import Any

ALWAYS = ("group", "fn", "sources")


def module_path(src: Path, w: dict[str, Any] | None) -> Path | None:
    group = (w or {}).get("group")
    if isinstance(group, str) and (src / f"custom_{group}.py").is_file():
        return src / f"custom_{group}.py"
    return src / "custom.py" if (src / "custom.py").is_file() else None


def declared(path: Path | None) -> dict[str, Any] | None:
    """The module's literal `declare = {...}`, or None (absent or not a literal)."""
    if path is None:
        return None
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id in ("declare", "DECLARE") for t in node.targets
        ):
            try:
                val = ast.literal_eval(node.value)
            except ValueError:
                return None
            return val if isinstance(val, dict) else None
    return None


def sources_mode(path: Path | None) -> str:
    return str((declared(path) or {}).get("sources", "auto"))


def key_errors(sid: str, mapping: Any, where: str = "with") -> list[str]:
    errs = []
    if isinstance(mapping, dict):
        for k in mapping:
            if not isinstance(k, str):
                errs.append(
                    f"{sid}: {where} key {k!r} is not a string (YAML 1.1 reads an unquoted "
                    "on/yes as True and off/no as False; quote the key, e.g. 'on':)"
                )
    return errs


def _allowed(decl: dict[str, Any], fn: Any) -> tuple[set[str], str | None]:
    spec = decl.get("with")
    if spec is None:
        return set(), None  # nothing declared: nothing to validate against
    if isinstance(spec, (list, tuple)):
        return set(spec) | set(ALWAYS), None
    if isinstance(spec, dict):
        common = set(spec.get("*", []))
        if fn is None or fn in spec:
            return common | set(spec.get(fn, [])) | set(ALWAYS), None
        return common | set(ALWAYS), f"unknown fn {fn!r} (declared: {', '.join(k for k in spec if k != '*')})"
    return set(), None


def slide_errors(slides: list[dict[str, Any]], src: Path) -> list[str]:
    """Every custom-module problem in a slides list, naming the slide and the key."""
    errs: list[str] = []
    for sl in slides:
        if not isinstance(sl, dict):
            continue
        sid = sl.get("id", "?")
        w = sl.get("with")
        errs += key_errors(sid, w)
        if "use" in sl or sl.get("component") != "custom":
            continue
        w = w if isinstance(w, dict) else {}
        path = module_path(src, w)
        if path is None:
            errs.append(
                f"{sid}: component custom needs src/custom.py (or src/custom_<group>.py via "
                "with.group) defining render(prs, base, slide, cx, dk)"
            )
            continue
        decl = declared(path)
        if decl is None:
            continue
        allowed, bad_fn = _allowed(decl, w.get("fn"))
        if bad_fn:
            errs.append(f"{sid}: with.fn: {bad_fn}")
        if decl.get("with") is None:
            continue
        for k in w:
            if isinstance(k, str) and k not in allowed:
                near = difflib.get_close_matches(k, sorted(allowed), n=1)
                hint = f"; did you mean {near[0]!r}?" if near else ""
                errs.append(
                    f"{sid}: with.{k}: not a key {path.name} declares{hint} "
                    f"(declared: {', '.join(sorted(allowed))})"
                )
        for i, s in enumerate(w.get("sources") or []):
            if isinstance(s, str):
                continue
            ok = isinstance(s, dict) and (
                {"publisher", "dataset", "data_to"} <= s.keys()
                or "text" in s
                or {"publisher", "title", "when"} <= s.keys()
            )
            if not ok:
                errs.append(
                    f"{sid}: with.sources[{i}]: needs a string, {{text, url}}, "
                    "{publisher, title, when, url} or {publisher, dataset, data_to, url}"
                )
    return errs


def ignored(root: Path, files: list[Path]) -> set[Path]:
    """Of `files`, those git ignores (empty when `root` is not in a git work tree)."""
    if not files:
        return set()
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "check-ignore", "--stdin", "-z"],
            input="\0".join(str(p) for p in files) + "\0",
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    if out.returncode not in (0, 1):
        return set()
    return {Path(x) for x in out.stdout.split("\0") if x}


def _num(node: ast.AST) -> float | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    return None


def explicit_sizes(path: Path | None) -> list[tuple[int, float]]:
    """Point sizes a custom module writes as numbers (components 2.0.0, R-5): `size=` keywords,
    the sixth-positional `size` of `text(...)`, and `"size": N` in run dicts. A size read from a
    role (`cx.type("body").size`) is an expression, never listed. [(line, size)]."""
    if path is None:
        return []
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return []
    out: list[tuple[int, float]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fname = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            for kw in node.keywords:
                if kw.arg in ("size", "font_size", "label_size", "cat_size") and _num(kw.value) is not None:
                    out.append((kw.value.lineno, _num(kw.value)))
            if fname == "text" and len(node.args) > 6 and _num(node.args[6]) is not None:
                out.append((node.args[6].lineno, _num(node.args[6])))
        elif isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and k.value == "size" and _num(v) is not None:
                    out.append((v.lineno, _num(v)))
    return sorted(set(out))


def type_off_scale(slides: list[dict[str, Any]], src: Path) -> dict[str, list[tuple[int, float]]]:
    """module file name -> its explicit point sizes, for each custom module the slides use."""
    seen: dict[str, list[tuple[int, float]]] = {}
    for sl in slides:
        if sl.get("component") != "custom":
            continue
        path = module_path(src, sl.get("with"))
        if path is not None and path.name not in seen:
            found = explicit_sizes(path)
            if found:
                seen[path.name] = found
    return seen
