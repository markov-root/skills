"""English spelling-variant detection for `language = "auto"` (task 0074).

Counts words that have a distinct US and British spelling and picks the variant
the text already uses, so a consistently British draft is not proofed as en-US
(or the reverse). -ize/-yze count at half weight: Oxford spelling is British
with -ize, and LanguageTool's en-GB accepts it. Too little evidence keeps the
fallback (en-US) and says so.
"""

from __future__ import annotations

import re

FALLBACK = "en-US"
MIN_MARKERS = 3  # weighted markers needed before overriding the fallback
MARGIN = 2.0  # winner must outscore the loser by this factor

# Stems whose -our (GB) / -or (US) forms are both words; suffixes cover inflections.
_OUR = (
    "behavi col fav flav harb hon hum lab neighb rum vig endeav "
    "arm clam od parl splend sav tum vap val glam"
).split()
_OUR_RE = re.compile(
    r"\b(?:%s)(our|or)(s|ed|ing|ful|fully|ite|ites|al|ally|less|able|ably|ism|ist|ists)?\b"
    % "|".join(_OUR),
    re.IGNORECASE,
)
# -ise/-ize verbs with a real counterpart (bare -ise is too ambiguous: rise, wise).
_ISE = (
    "organ recogn real priorit summar emphas minim maxim optim character "
    "standard util critic apolog special final normal categor general "
    "author capital central civil custom digit famili harmon "
    "industrial legal local memor mobil modern monet neutral popular "
    "rational stabil symbol synchron vapor visual operational contextual "
    "conceptual internal formal hospital initial jeopard penal subsid "
    "sympath theor token"
).split()
_ISE_RE = re.compile(
    r"\b(?:%s)i(s|z)(e|ed|es|ing|ation|ations|er|ers)\b" % "|".join(sorted(_ISE)),
    re.IGNORECASE,
)
_YSE_RE = re.compile(
    r"\b(?:anal|paral|catal|dial)y(s|z)(e|ed|es|ing|er|ers)\b", re.IGNORECASE
)
# Fixed word pairs: GB form, US form.
_PAIRS = (
    ("centre", "center"),
    ("centres", "centers"),
    ("centred", "centered"),
    ("metre", "meter"),
    ("metres", "meters"),
    ("litre", "liter"),
    ("litres", "liters"),
    ("theatre", "theater"),
    ("fibre", "fiber"),
    ("calibre", "caliber"),
    ("defence", "defense"),
    ("offence", "offense"),
    ("licence", "license"),
    ("pretence", "pretense"),
    ("artefact", "artifact"),
    ("artefacts", "artifacts"),
    ("grey", "gray"),
    ("programme", "program"),
    ("programmes", "programs"),
    ("catalogue", "catalog"),
    ("catalogues", "catalogs"),
    ("dialogue", "dialog"),
    ("travelled", "traveled"),
    ("travelling", "traveling"),
    ("traveller", "traveler"),
    ("modelling", "modeling"),
    ("modelled", "modeled"),
    ("labelled", "labeled"),
    ("labelling", "labeling"),
    ("cancelled", "canceled"),
    ("cancelling", "canceling"),
    ("signalling", "signaling"),
    ("fuelled", "fueled"),
    ("counselling", "counseling"),
    ("judgement", "judgment"),
    ("judgements", "judgments"),
    ("ageing", "aging"),
    ("aluminium", "aluminum"),
    ("cheque", "check"),
    ("tyre", "tire"),
    ("plough", "plow"),
    ("sceptical", "skeptical"),
    ("sceptic", "skeptic"),
    ("manoeuvre", "maneuver"),
    ("enrol", "enroll"),
    ("fulfil", "fulfill"),
    ("whilst", "while"),
    ("amongst", "among"),
)
_GB_WORDS = {gb for gb, _us in _PAIRS}
# US forms that are also ordinary words in British English never count.
_US_WORDS = {us for _gb, us in _PAIRS} - {
    "meter",
    "meters",
    "program",
    "programs",
    "check",
    "tire",
    "while",
    "among",
    "license",
    "dialog",
}
_WORD_RE = re.compile(r"[A-Za-z]+")


def detect(text: str) -> dict:
    """Return {"language", "detected", "gb", "us", "examples"} for `text`."""
    gb = us = 0.0
    ex_gb: dict[str, int] = {}
    ex_us: dict[str, int] = {}

    def hit(word: str, is_gb: bool, weight: float = 1.0) -> None:
        nonlocal gb, us
        w = word.lower()
        if is_gb:
            gb += weight
            ex_gb[w] = ex_gb.get(w, 0) + 1
        else:
            us += weight
            ex_us[w] = ex_us.get(w, 0) + 1

    for m in _OUR_RE.finditer(text):
        hit(m.group(0), m.group(1).lower() == "our")
    for m in _ISE_RE.finditer(text):
        is_gb = m.group(1).lower() == "s"
        hit(m.group(0), is_gb, 1.0 if is_gb else 0.5)
    for m in _YSE_RE.finditer(text):
        is_gb = m.group(1).lower() == "s"
        hit(m.group(0), is_gb, 1.0 if is_gb else 0.5)
    for m in _WORD_RE.finditer(text):
        w = m.group(0).lower()
        if w in _GB_WORDS:
            hit(w, True)
        elif w in _US_WORDS:
            hit(w, False)

    if gb >= MIN_MARKERS and gb >= MARGIN * us:
        lang, detected = "en-GB", True
    elif us >= MIN_MARKERS and us >= MARGIN * gb:
        lang, detected = "en-US", True
    else:
        lang, detected = FALLBACK, False

    def top(d: dict) -> list[str]:
        return [w for w, _n in sorted(d.items(), key=lambda kv: -kv[1])[:5]]

    return {
        "language": lang,
        "detected": detected,
        "gb": round(gb, 1),
        "us": round(us, 1),
        "examples": {"en-GB": top(ex_gb), "en-US": top(ex_us)},
    }
