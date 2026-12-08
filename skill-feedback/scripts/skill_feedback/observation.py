"""Structured observations and the nine-level utility scale (ADR 0023 decisions 2-3).

A rating places one use of a capability on one of nine named levels, judged against a
fixed counterfactual: the same task done with the best alternative available without
the capability. Levels are ordinal; the codes order them and carry no further precision.
``unknown`` is a separate answer and never 0.

Every structured observation carries evidence (what happened, observable) plus the
field its kind needs: ``preserve`` names the property to guard and a candidate guard,
``friction``/``bug`` the smallest useful fix, ``wish``/``idea`` the outcome wanted and
who benefits. The linter here is deterministic and content-local: it reads only the
text it is given and the same session's earlier texts the caller passes in.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .model import UsageError

STRUCTURE_VERSION = 3
UNKNOWN = "unknown"


@dataclass(frozen=True)
class Level:
    code: int
    slug: str
    anchor: str

    @property
    def label(self) -> str:
        return self.slug.replace("-", " ")

    @property
    def signed(self) -> str:
        return f"{self.code:+d}" if self.code else "0"


LEVELS: tuple[Level, ...] = (
    Level(
        4, "indispensable", "The task could not have been done correctly without it."
    ),
    Level(
        3,
        "major-gain",
        "Large saving (roughly an hour or more) or a clearly more correct result.",
    ),
    Level(2, "clear-gain", "Noticeably faster or better; any friction was minor."),
    Level(
        1, "slight-gain", "Marginally better; friction nearly cancelled the benefit."
    ),
    Level(
        0,
        "no-effect",
        "Same result for the same effort, or it was not actually needed.",
    ),
    Level(-1, "slight-cost", "Friction slightly outweighed the benefit."),
    Level(
        -2,
        "clear-cost",
        "A workaround was needed; doing without would have been better.",
    ),
    Level(
        -3,
        "major-cost",
        "Significant time lost or the result degraded, then recovered.",
    ),
    Level(
        -4,
        "harmful",
        "A wrong or damaging result, or a blocked task, that had to be undone.",
    ),
)
LEVEL_BY_SLUG = {level.slug: level for level in LEVELS}
LEVEL_BY_CODE = {level.code: level for level in LEVELS}
LEVEL_SLUGS = tuple(level.slug for level in LEVELS)

COUNTERFACTUAL = (
    "the same task done with the best alternative available without this capability"
)

PROCEDURE: tuple[str, ...] = (
    "Did it produce a wrong or damaging result, or block the task, so work had to be "
    "undone? -> harmful (-4).",
    "Did it cost more than doing without? Choose slight-cost, clear-cost or major-cost "
    "by the anchors (a workaround means at least clear-cost; significant recovery means "
    "major-cost).",
    "Did it make no difference, or was it not needed? -> no-effect (0).",
    "Could the task not have been done correctly without it? -> indispensable (+4).",
    "Otherwise choose slight-gain, clear-gain or major-gain by the size of the gain.",
)

# The field each kind needs beside evidence. ``praise`` and ``rating`` need none of
# their own: a rating carries its level, and praise is the legacy unstructured kind.
KIND_FIELDS: dict[str, tuple[str, ...]] = {
    "preserve": ("property", "guard"),
    "friction": ("fix",),
    "bug": ("fix",),
    "wish": ("outcome_wanted", "beneficiary"),
    "idea": ("outcome_wanted", "beneficiary"),
    "rating": (),
    "praise": (),
}
FIELD_FLAGS = {
    "evidence_text": "--what-happened",
    "property": "--property",
    "guard": "--guard",
    "fix": "--fix",
    "outcome_wanted": "--outcome-wanted",
    "beneficiary": "--beneficiary",
}
FIELD_LABELS = {
    "evidence_text": "What happened",
    "property": "Property to preserve",
    "guard": "Candidate guard",
    "fix": "Smallest useful fix",
    "outcome_wanted": "Outcome wanted",
    "beneficiary": "Who benefits",
}


def parse_level(value: str | None) -> Level | None:
    """Accept a slug (clear-gain), a label (clear gain), or a code (+2, 2, -1).

    Returns None for ``unknown``; raises UsageError for anything else.
    """
    if value is None:
        raise UsageError(
            "a level is required: one of " + ", ".join(LEVEL_SLUGS) + ", unknown"
        )
    text = value.strip().lower()
    if text == UNKNOWN:
        return None
    slug = text.replace(" ", "-").replace("_", "-")
    if slug in LEVEL_BY_SLUG:
        return LEVEL_BY_SLUG[slug]
    if re.fullmatch(r"[+-]?[0-4]", text):
        return LEVEL_BY_CODE[int(text)]
    raise UsageError(
        f"level {value!r} is not one of the nine levels: "
        + ", ".join(f"{lvl.slug} ({lvl.signed})" for lvl in LEVELS)
        + "; or unknown (never 0). See `skill-feedback scale`."
    )


def missing_fields(kind: str, fields: dict[str, str | None]) -> list[str]:
    """Names of required structured fields that are absent or blank for *kind*."""
    required = ("evidence_text", *KIND_FIELDS.get(kind, ()))
    return [name for name in required if not (fields.get(name) or "").strip()]


def missing_fields_message(kind: str, missing: list[str]) -> str:
    flags = ", ".join(
        f"{FIELD_FLAGS[name]} ({FIELD_LABELS[name].lower()})" for name in missing
    )
    return f"a structured {kind} observation needs: {flags}"


def render_body(note: str, fields: dict[str, str | None]) -> str:
    """Note text followed by one labelled line per structured field, in a fixed order."""
    lines = [note.rstrip()] if note.strip() else []
    for name in (
        "evidence_text",
        "property",
        "guard",
        "fix",
        "outcome_wanted",
        "beneficiary",
    ):
        value = (fields.get(name) or "").strip()
        if value:
            lines.append(f"{FIELD_LABELS[name]}: {' '.join(value.split())}")
    return "\n".join(lines)


# ---- linter ----------------------------------------------------------------------

_STOCK_OPENINGS = re.compile(
    r"^\s*(great|excellent|awesome|amazing|perfect|nice|smooth|solid|helpful|useful|"
    r"very (useful|helpful|good)|really (useful|helpful)|"
    r"(it|this|the) (skill|tool|cli|capability) (was|is|worked) "
    r"(great|helpful|useful|well|perfectly|as expected)|"
    r"worked (well|perfectly|great|as expected|flawlessly)|"
    r"(everything|all) worked|no (issues|problems))\b",
    re.IGNORECASE,
)
_GENERIC_PHRASES = re.compile(
    r"\b(worked (well|perfectly|great|as expected|as intended|flawlessly)|"
    r"very (useful|helpful)|super (useful|helpful)|really (useful|helpful)|"
    r"made (it|things|this) (easy|easier|simple)|saved (a lot of|lots of) time|"
    r"as expected|as intended|no issues|no problems|smooth(ly)?|seamless(ly)?)\b",
    re.IGNORECASE,
)
_SPECIFIC_TOKEN = re.compile(
    r"(`[^`]+`|--[a-z][\w-]*|\b\w+\.(py|md|json|sh|ts|js|toml|yaml|jsonl)\b|"
    r"\b\d+(\.\d+)*\s*(ms|s|kb|mb|%|x|tests?|notes?|files?|calls?|lines?|min)?\b|"
    r"\b(exit|error|traceback|exception|timeout|regression)\b)",
    re.IGNORECASE,
)
_WORD = re.compile(r"[a-z0-9][a-z0-9_.-]*", re.IGNORECASE)
MIN_WORDS = 8
NEAR_DUPLICATE = 0.8


def _words(text: str) -> list[str]:
    return [w.lower() for w in _WORD.findall(text)]


def _shingles(text: str, size: int = 3) -> set[tuple[str, ...]]:
    words = _words(text)
    if len(words) < size:
        return {tuple(words)} if words else set()
    return {tuple(words[i : i + size]) for i in range(len(words) - size + 1)}


def similarity(a: str, b: str) -> float:
    """Jaccard similarity of word trigrams (deterministic, order-sensitive)."""
    left, right = _shingles(a), _shingles(b)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def lint(
    text: str,
    *,
    capability: str,
    feature: str | None = None,
    earlier_texts: list[str] | tuple[str, ...] = (),
) -> list[dict]:
    """Findings that mark a note formulaic or unspecific; empty means it passes.

    Codes: ``too_short``, ``stock_opening``, ``generic_phrase``, ``no_specific_noun``,
    ``near_duplicate``. A note passes the specificity check when it names the
    capability or feature, or carries a concrete token (a flag, file, number with a
    unit, backticked command, or an error word).
    """
    findings: list[dict] = []
    words = _words(text)
    if len(words) < MIN_WORDS:
        findings.append(
            {
                "code": "too_short",
                "message": f"{len(words)} words; say what happened in at least {MIN_WORDS}",
            }
        )
    if _STOCK_OPENINGS.search(text):
        findings.append(
            {
                "code": "stock_opening",
                "message": "opens with a stock phrase; lead with what happened",
            }
        )
    generic = _GENERIC_PHRASES.findall(text)
    if generic and not _SPECIFIC_TOKEN.search(text):
        findings.append(
            {
                "code": "generic_phrase",
                "message": "generic praise wording with no concrete detail beside it",
            }
        )
    lowered = text.lower()
    names = {capability.lower(), capability.lower().split(":")[-1]}
    if feature:
        names.add(feature.lower())
    if not any(
        name and name in lowered for name in names
    ) and not _SPECIFIC_TOKEN.search(text):
        findings.append(
            {
                "code": "no_specific_noun",
                "message": "names no command, flag, file, number, or the capability/feature",
            }
        )
    for earlier in earlier_texts:
        if similarity(text, earlier) >= NEAR_DUPLICATE:
            findings.append(
                {
                    "code": "near_duplicate",
                    "message": "nearly the same as an earlier note in this session",
                }
            )
            break
    return findings


def scale() -> dict:
    """The scale, counterfactual, and procedure as data (for `scale --json`)."""
    return {
        "structure_version": STRUCTURE_VERSION,
        "counterfactual": COUNTERFACTUAL,
        "levels": [
            {"code": level.code, "slug": level.slug, "anchor": level.anchor}
            for level in LEVELS
        ],
        "unknown": "a separate answer when the effect cannot be judged; never 0",
        "procedure": list(PROCEDURE),
        "statistics": "ordinal: report counts per level and the median level, never a mean",
        "kind_fields": {
            kind: [FIELD_FLAGS[name] for name in ("evidence_text", *fields)]
            for kind, fields in KIND_FIELDS.items()
            if kind != "praise"
        },
    }


def scale_text() -> str:
    lines = [f"Compared with {COUNTERFACTUAL}:", ""]
    for level in LEVELS:
        lines.append(f"  {level.signed:>3}  {level.slug:<14} {level.anchor}")
    lines.append("       unknown        The effect cannot be judged (never 0).")
    lines += ["", "Procedure (stop at the first yes):"]
    lines += [f"  {i}. {step}" for i, step in enumerate(PROCEDURE, start=1)]
    lines += [
        "",
        'Every level cites evidence: --what-happened "<observable facts>".',
        "Levels are ordinal: report counts and the median, never a mean.",
    ]
    return "\n".join(lines)


def median_level(codes: list[int]) -> int | None:
    """Lower median of ordinal codes (an observed level, never an interpolated value)."""
    if not codes:
        return None
    ordered = sorted(codes)
    return ordered[(len(ordered) - 1) // 2]
