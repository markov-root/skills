"""Conservative local screens. Semantic defects require a separate judgment."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

WORD = re.compile(r"[^\W\d_]+(?:[’'-][^\W\d_]+)*", re.UNICODE)
QUOTED = re.compile(r'“[^”]*”|"[^"\n]*"|(?<!\w)‘[^’]*’|(?<!\w)\'[^\'\n]*\'(?!\w)')
COPULA = r"is|are|was|were"
NEGATED_COPULA = rf"(?:(?:{COPULA})\s+not|(?:is|are|was|were)n['’]t)"
NEGATION = r"not|never"
MODIFIER = r"just|only|simply|merely"
PHRASE = r"[^,;:.!?—]{1,90}?"
BUT = re.compile(
    rf"\bnot\s+(?:(?P<modifier>{MODIFIER})\s+)?(?P<left>{PHRASE})\s*,?\s+"
    rf"but\s+(?:also\s+)?(?P<right>{PHRASE})(?=[,;:.!?—]|$)",
    re.I,
)
COMMA_NEGATIVE = re.compile(
    rf"(?P<left>{PHRASE}),\s+(?:and\s+)?(?:{NEGATION})\s+"
    rf"(?P<right>{PHRASE})(?=[,;:.!?—]|$)",
    re.I,
)
RATHER_THAN = re.compile(
    rf"(?P<left>{PHRASE})\s+rather\s+than\s+(?P<right>{PHRASE})(?=[,;:.!?—]|$)",
    re.I,
)
PAIRED = re.compile(
    rf"^(?P<subject>(?:[\w’-]+\s+){{1,4}}){NEGATED_COPULA}\s+"
    rf"(?P<left>{PHRASE})[,;]\s*(?P<second>[\w’ -]+?)\s+(?:{COPULA})\s+"
    rf"(?P<right>{PHRASE})(?=[.!?]|$)",
    re.I,
)
NEGATIVE_SENTENCE = re.compile(
    rf"^(?P<subject>(?:[\w’-]+\s+){{1,4}}){NEGATED_COPULA}\s+"
    rf"(?P<alternative>{PHRASE})[.!?]$",
    re.I,
)
POSITIVE_SENTENCE = re.compile(
    rf"^(?P<subject>(?:[\w’-]+\s+){{1,4}})(?:{COPULA})\s+"
    rf"(?P<alternative>{PHRASE})[.!?]$",
    re.I,
)
ITEM = r"[^\W\d_]+(?:[’'-][^\W\d_]+)*(?: [^\W\d_]+(?:[’'-][^\W\d_]+)*){0,2}"
TRICOLON = re.compile(
    rf"(?P<a>{ITEM}), (?P<b>{ITEM})(?P<oxford>,?) (?:and|or) (?P<c>{ITEM})\b", re.I
)
COORDINATION = re.compile(
    r"\b(?:and|or|but|nor|which|who|because|though|while|if|when)\b", re.I
)
FINITE = re.compile(
    r"\b(?:is|are|was|were|be|has|have|had|does?|did|will|shall|can|may|should|must)\b",
    re.I,
)
DETERMINER = re.compile(
    r"^(?:an?|the|this|that|these|those|such|some|our|their|its)\b", re.I
)
FIGURE = re.compile(
    r"(?<![\w.])\d+(?:,\d{3})*(?:\.\d+)?(?:\s*[%‰]|\s*(?:million|billion|per cent|percent)\b)?"
    r"(?:\s*[-–—]\s*\d+(?:\.\d+)?%?)?(?!\w)",
    re.I,
)
MONTH = r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
DATE = re.compile(
    rf"\b(?:\d{{1,2}}\s+(?:{MONTH})\s+\d{{4}}|(?:{MONTH})\s+\d{{1,2}},?\s+\d{{4}})\b",
    re.I,
)
BILL = re.compile(
    r"\b(?:S\.?\s*B\.?|A\.?\s*B\.?|H\.?\s*B\.?|H\.?\s*R\.?)\s+\d+[A-Z]?\b"
)
ACRONYM = re.compile(r"(?<![\w-])(?:[A-Z]{2,}|[A-Z]{2,}[a-z]?[A-Z0-9]+)(?![\w-])")
COMMON = frozenset(
    "AI CEO EU GDP NASA NATO OECD PDF UK UN UNESCO URL US USA WHO".split()
)
BRACKET_REFERENCE = (
    r"\[(?:the\s+)?(?:[\w’'-]+\s+){1,6}"
    r"(?:chapters?|sections?|appendices|appendix|figures?|tables?)\]"
)
PLACEHOLDER = re.compile(
    r"\[(?:TODO|TBD|FIXME|TK|XXX)(?::[^\[\]\n]{1,80})?\]"
    r"|\b(?:section|chapter|figure|table|appendix)\s+(?:X{1,3}|\?{2,})(?!\w)"
    rf"|{BRACKET_REFERENCE}|\b(?:TODO|TBD|FIXME|XXX|TK)\b",
    re.I,
)
SOURCE_MARKER = re.compile(r"\[\[SOURCE NEEDED\b[^\n]*?\]\]", re.I)
REFERENCE = re.compile(
    r"\b(section|chapter|figure|table|appendix)\s+(\d+(?:\.\d+)*|[A-Z])\b", re.I
)

PILOT_COUNTS = {"goal_announcement", "closing_announcement"}
COUNT_KEYS = (
    "contrastive_negation",
    "contrast_comma_negative",
    "contrast_bare_not_but",
    "contrast_rather_than",
    "is_not_a_it_is_b_xsent",
    "rule_of_three",
    *sorted(PILOT_COUNTS),
)
LONG_WORDS = 36
LONG_BOUNDARIES = 2
FIGURES_MIN = 3
PAIR_WORDS = 10
PAIR_SIMILARITY = 0.6


@dataclass(frozen=True)
class Screen:
    verdict: str
    spans: tuple[tuple[int, int], ...] = ()
    measurements: tuple[tuple[str, int | float, str], ...] = ()
    reason: str = ""
    related: str | None = None


def mask(text, pattern=QUOTED):
    return pattern.sub(lambda match: "\0" * len(match.group()), text)


def aligned(left, right):
    """Recognize bounded parallel phrases. Leave ambiguous clauses uncounted."""
    alternatives = [part.strip().casefold() for part in (left, right)]
    if any(
        "\0" in part or not part or len(WORD.findall(part)) > 8 for part in alternatives
    ):
        return False
    if alternatives[0] == alternatives[1]:
        return False
    if any(COORDINATION.search(part) or FINITE.search(part) for part in alternatives):
        return False
    if any(
        re.match(r"^(?:not|never|until|only|even|yet|necessarily)\b", part)
        for part in alternatives
    ):
        return False
    left_words, right_words = (WORD.findall(part) for part in alternatives)
    if not left_words or not right_words:
        return False
    prepositions = {
        "by",
        "during",
        "for",
        "from",
        "in",
        "on",
        "through",
        "to",
        "under",
        "with",
        "without",
    }
    if left_words[0] in prepositions or right_words[0] in prepositions:
        return left_words[0] == right_words[0]
    return len(left_words) == len(right_words) == 1 or (
        bool(DETERMINER.match(alternatives[0]))
        == bool(DETERMINER.match(alternatives[1]))
        and abs(len(left_words) - len(right_words)) <= 1
    )


def same_subject(first, second):
    a, b = first.strip().casefold(), second.strip().casefold()
    # Restrict the pronoun case to a simple definite noun phrase with no
    # alternate antecedent between the subject and the copula.
    return a == b or (
        b == "it" and bool(re.fullmatch(r"the \w+(?: \w+)?", a)) and not a.endswith("s")
    )


def cross_sentence(previous, current):
    if not previous:
        return False
    neg = NEGATIVE_SENTENCE.fullmatch(mask(previous).strip())
    pos = POSITIVE_SENTENCE.fullmatch(mask(current).strip())
    return bool(
        neg
        and pos
        and same_subject(neg["subject"], pos["subject"])
        and aligned(neg["alternative"], pos["alternative"])
    )


def _distinct(events):
    kept = []
    for span in sorted(set(events), key=lambda s: (s[0], -s[1])):
        if not kept or kept[-1][1] <= span[0]:
            kept.append(span)
    return tuple(kept)


def tricolons(text):
    for match in TRICOLON.finditer(text):
        left, middle, right = match["a"], match["b"], match["c"]
        # Exclude an interior slice of a longer list, introductory clauses,
        # and a comma introducing an appositive.
        if (
            text[: match.start()].rstrip().endswith(",")
            or re.match(r",\s*(?:and|or)\b", text[match.end() :], re.I)
            or re.match(r"(?:including|especially|such as)\b", middle, re.I)
            or any(
                COORDINATION.search(item) or FINITE.search(item)
                for item in (left, middle, right)
            )
            or re.fullmatch(
                r"however|therefore|first|finally|meanwhile|overall|instead", left, re.I
            )
        ):
            continue
        yield match.span()


def style_counts(text, previous=None):
    visible = mask(text)
    variants = defaultdict(list)
    for match in BUT.finditer(visible):
        if aligned(match["left"], match["right"]):
            variant = "modified" if match["modifier"] else "contrast_bare_not_but"
            variants[variant].append(match.span())
    for match in COMMA_NEGATIVE.finditer(visible):
        left = re.split(
            r"\b(?:but|is|are|was|were|uses?|requires?|covers?|needs?)\b",
            match["left"],
            flags=re.I,
        )[-1]
        if aligned(left, match["right"]):
            variants["contrast_comma_negative"].append(match.span())
    for match in RATHER_THAN.finditer(visible):
        left = re.split(
            r"\b(?:but|is|are|was|were|uses?|requires?|covers?|needs?)\b",
            match["left"],
            flags=re.I,
        )[-1]
        if aligned(left, match["right"]):
            variants["contrast_rather_than"].append(match.span())
    if (match := PAIRED.fullmatch(visible.strip())) and (
        same_subject(match["subject"], match["second"])
        and aligned(match["left"], match["right"])
    ):
        variants["paired"].append((0, len(text)))
    if cross_sentence(previous, text):
        variants["is_not_a_it_is_b_xsent"].append((0, len(text)))
    variants["contrastive_negation"] = [
        span for events in variants.values() for span in events
    ]
    variants["rule_of_three"] = list(tricolons(visible))
    for key, pattern in (
        (
            "goal_announcement",
            r"^\s*(?:our|the) (?:main |primary )?(?:aim|goal|objective|purpose) (?:was|is) to\b",
        ),
        (
            "closing_announcement",
            r"^\s*(?:in (?:conclusion|summary|closing)|to (?:conclude|summarise|summarize))\s*,",
        ),
    ):
        if match := re.search(pattern, visible, re.I):
            variants[key].append(match.span())
    return {key: _distinct(variants[key]) for key in COUNT_KEYS}


def number_screen(text):
    visible = mask(mask(mask(text), DATE), BILL)
    visible = mask(
        visible,
        re.compile(r"\b\d+(?:\.\d+)?%\s+(?=(?:CI|confidence interval)\b)", re.I),
    )
    visible = mask(
        visible,
        re.compile(
            r"\b(?:Section|Chapter|Article|Figure|Table)\s+\d+(?:\.\d+)*\b", re.I
        ),
    )
    spelled = r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion"
    spelled_quantities = re.compile(
        rf"\b(?:{spelled})(?:[- ](?:one|two|three|four|five|six|seven|eight|nine|{spelled}))*\b",
        re.I,
    )
    figures = _distinct(
        [match.span() for match in FIGURE.finditer(visible)]
        + [match.span() for match in spelled_quantities.finditer(visible)]
    )
    measurements = (("figures", len(figures), "figure"),)
    if len(figures) < FIGURES_MIN:
        return Screen(
            "rejects", measurements=measurements, reason="Below the figure threshold"
        )
    if all(
        re.fullmatch(r"(?:18|19|20)\d{2}", visible[a:b]) for a, b in figures
    ) and re.search(
        r"\b(?:in|since|between|from|by|until)\s+(?:18|19|20)\d{2}\b",
        visible,
        re.I,
    ):
        return Screen(
            "abstains",
            measurements=measurements,
            reason="Potential chronology; retain its dates",
        )
    return Screen(
        "supports",
        figures,
        measurements,
        "Three or more data figures; verify that they compete for attention",
    )


def long_screen(text, structured=False):
    visible = mask(text)
    words = len(WORD.findall(visible))
    boundaries = len(
        re.findall(r"[,;:]|\b(?:although|whereas|which|while|because)\b", visible, re.I)
    )
    measurements = (("words", words, "word"), ("boundary_cues", boundaries, "cue"))
    if (
        structured
        or ";" in visible
        or re.search(r":\s+\S.*(?:,|\band\b)", visible, re.I)
    ):
        return Screen(
            "abstains",
            measurements=measurements,
            reason="Visible structure separates the material; skip the length screen",
        )
    if words < LONG_WORDS or boundaries < LONG_BOUNDARIES:
        return Screen(
            "rejects",
            measurements=measurements,
            reason="Below the joint length and boundary threshold",
        )
    return Screen(
        "supports",
        measurements=measurements,
        reason="Length and boundary cues nominate review for competing claims",
    )


def _initials(words):
    return "".join(
        word[0].upper()
        for word in words
        if word.casefold() not in {"and", "of", "the", "for", "in", "on", "to"}
    )


def _looks_defined(acronym, text):
    token = re.escape(acronym)
    for before in re.finditer(rf"([^.!?;:()]+)\(\s*{token}\s*\)", text):
        words = WORD.findall(before[1])
        if any(
            _initials(words[-size:]) == acronym
            for size in range(2, min(len(words), len(acronym) + 4) + 1)
        ):
            return True
    after = re.search(rf"\b{token}\s*\(([^()]{{3,100}})\)", text)
    if after and _initials(WORD.findall(after[1])) == acronym:
        return True
    for explicit in re.finditer(
        rf"\b{token}\s+(?:stands for|means|is short for)\s+([^.;:!?()]+)",
        text,
        re.I,
    ):
        words = WORD.findall(explicit[1])
        if any(
            _initials(words[:size]) == acronym
            for size in range(2, min(len(words), len(acronym) + 4) + 1)
        ):
            return True
    return False


def acronym_screens(sentences, *, glossary=(), approved_expansions=None, audience=()):
    """Screen the first eligible prose occurrence in document order."""
    allowed = COMMON | set(glossary) | set(audience)
    approved_expansions = approved_expansions or {}
    seen = set()
    screens = {}
    for i, (unit, text) in enumerate(sentences):
        eligible = mask(mask(mask(mask(text), BILL), SOURCE_MARKER), PLACEHOLDER)
        found, exempt = [], False
        nearby = [
            mask(other)
            for other_unit, other in sentences[max(i - 1, 0) : i + 2]
            if other_unit["parent_id"] == unit["parent_id"]
        ]
        for match in ACRONYM.finditer(eligible):
            acronym = match.group()
            if acronym in seen or re.fullmatch(r"[IVXLCDM]+", acronym):
                continue
            seen.add(acronym)
            supplied = approved_expansions.get(acronym, ())
            if isinstance(supplied, str):
                supplied = (supplied,)
            expansions = any(
                re.search(rf"(?<!\w){re.escape(expansion)}(?!\w)", adjacent, re.I)
                for expansion in supplied
                for adjacent in nearby
            )
            if (
                acronym in allowed
                or expansions
                or any(_looks_defined(acronym, adjacent) for adjacent in nearby)
            ):
                exempt = True
            else:
                found.append(match.span())
        if found:
            screens[unit["id"]] = Screen(
                "supports",
                tuple(found),
                reason="No matching first-use definition in adjacent prose",
            )
        elif exempt:
            screens[unit["id"]] = Screen(
                "abstains", reason="Nearby definition or audience/glossary exemption"
            )
        else:
            screens[unit["id"]] = Screen(
                "rejects", reason="No eligible first-use acronym"
            )
    return screens


def placeholders(text):
    """Nominate editorial literals while preserving the dedicated source wall."""
    visible = mask(mask(text), SOURCE_MARKER)
    return tuple(match.span() for match in PLACEHOLDER.finditer(visible))


def typed_placeholder(text):
    """Interpret only literal editorial brackets and typed unresolved locators."""
    if re.fullmatch(r"\[(?:TODO|TBD|FIXME|TK|XXX)(?::[^\[\]\n]+)?\]", text, re.I):
        return "editorial marker"
    if re.fullmatch(BRACKET_REFERENCE, text, re.I):
        return "unlinked reference placeholder"
    if re.fullmatch(
        r"(?:section|chapter|figure|table|appendix)\s+(?:X{1,3}|\?{2,})", text, re.I
    ):
        return "unresolved locator"
    return None


def has_literal_destination(text, sections):
    """A heading can legitimately have the label of a nominal placeholder."""
    return any(
        re.match(rf"{re.escape(text)}(?:\b|\s|$)", section["label"], re.I)
        for section in sections
    )


def near_pairs(sentences, paragraphs):
    """Screen one earlier pair per later unit, excluding openings across sections."""
    seen = []
    by_id = {p["id"]: p for p in paragraphs}
    pairs = {}
    for unit, text in sentences:
        words = [word.casefold() for word in WORD.findall(mask(text))]
        if len(words) < PAIR_WORDS:
            continue
        shingles = set(zip(words, words[1:], words[2:]))
        parent = by_id[unit["parent_id"]]
        candidates = []
        for prior, other, prior_parent, prior_words in seen:
            if prior_parent["id"] == parent["id"]:
                continue
            if (
                prior_parent["parent_id"] != parent["parent_id"]
                and unit["id"] == parent["sentence_ids"][0]
                and parent.get("ordinal", 0) <= 1
            ):
                continue
            similarity = len(shingles & other) / len(shingles | other)
            if similarity >= PAIR_SIMILARITY:
                candidates.append(
                    (similarity, prior["id"], min(len(words), prior_words))
                )
        if candidates:
            similarity, related, minimum_words = max(candidates)
            pairs[unit["id"]] = Screen(
                "supports",
                measurements=(
                    ("minimum_pair_words", minimum_words, "word"),
                    ("trigram_jaccard", similarity, "proportion"),
                ),
                related=related,
                reason="Overlap nominates a pair for shared-proposition review",
            )
        seen.append((unit, shingles, parent, len(words)))
    return pairs


def reference_screen(text, sections, unit, *, complete_export):
    visible = mask(text)
    hit = REFERENCE.search(visible)
    if not hit:
        return Screen("rejects", reason="No typed reference in selected prose")
    kind, identifier = hit[1].casefold(), hit[2].casefold()
    direction = re.search(
        r"\b(above|below|earlier|later|preceding|following|previous|next)\b",
        visible[max(0, hit.start() - 12) : hit.end() + 16],
        re.I,
    )
    start = unit["spans"]["original"][0]["chars"][0]
    matches = [
        section
        for section in sections
        if bool(
            re.search(
                rf"\b{kind}\s+{re.escape(identifier)}(?![\w.])", section["label"], re.I
            )
        )
        or (
            kind == "section"
            and section["locator"].lstrip("§").casefold() == identifier
        )
    ]
    if len(matches) > 1:
        return Screen(
            "abstains", reason="The reference has more than one possible target"
        )
    if matches:
        target = matches[0]
        if direction:
            earlier = direction[1].casefold() in {
                "above",
                "earlier",
                "preceding",
                "previous",
            }
            target_start = target["spans"]["original"][0]["chars"][0]
            if earlier != (target_start < start):
                return Screen(
                    "supports",
                    (hit.span(),),
                    related=target["id"],
                    reason="Target exists in the opposite direction",
                )
        return Screen(
            "rejects",
            (hit.span(),),
            related=target["id"],
            reason="Target resolved within export",
        )
    if kind == "chapter" or not complete_export:
        return Screen(
            "abstains",
            reason="The referenced destination may be outside the supplied export",
        )
    return Screen(
        "abstains",
        (hit.span(),),
        reason="No typed destination found in this input; document ownership of the target is unverified",
    )


def _screen_pattern(text, pattern, reason):
    match = re.search(pattern, mask(text), re.I)
    return (
        Screen("supports", (match.span(),), reason=reason)
        if match
        else Screen(
            "rejects",
            reason="No matching local construction",
        )
    )


def construction_screen(key, text, nearby):
    """Nominate bounded structures while leaving the editorial judgment separate."""
    if key == "stacked_hedges":
        return _screen_pattern(
            text,
            r"\b(?:may|might|could)\s+(?:possibly|potentially|conceivably|perhaps)\b",
            "A modal and adjacent adverb qualify the same verb; check for distinct meanings",
        )
    if key == "nominalisation":
        return _screen_pattern(
            text,
            r"\b(?:make|made|perform|performed|conduct|conducted|undertake|undertook|carry out|carried out)\s+"
            r"(?:an?\s+|the\s+)?(?:assessment|analysis|evaluation|examination|investigation|determination|review)\b",
            "A light verb introduces a named action; verify that its actor and action can be retained",
        )
    if key == "agentless_passive":
        result = _screen_pattern(
            text,
            r"\b(?:must|shall|should|needs? to)\s+be\s+(?:approved|reviewed|assessed|evaluated|audited|verified|"
            r"certified|enforced|reported|disclosed|investigated|implemented)\b",
            "A passive assigns a consequential action; check for an identifiable duty holder",
        )
        if result.verdict == "supports":
            _, end = result.spans[0]
            direct = re.match(
                r"\s+by\s+(?!\d|the end\b|means\b|the time\b)\w+",
                mask(text)[end:],
                re.I,
            )
            previous = re.search(
                r"\b(?:the\s+)?(?:\w+\s+){0,3}(?:has|have)\s+(?:exclusive\s+|primary\s+)?"
                r"responsibility\s+for\b",
                nearby,
                re.I,
            )
            if direct:
                return Screen(
                    "rejects", reason="The passive has an explicit local actor"
                )
            if previous:
                return Screen(
                    "abstains",
                    reason="Nearby text names a responsible actor; verify the action's scope",
                )
        return result
    if key == "subject_verb_gap":
        return _screen_pattern(
            text,
            r"^(?:the|a|an|this|these|those|our)\s+[^,;:.!?]{1,60},\s+"
            r"(?:[^\s,;:.!?]+\s+){11,}[^\s,;:.!?]+,\s+(?:is|are|was|were|has|have|will|must|can)\b",
            "A long comma-delimited interruption precedes a possible main verb",
        )
    if key == "end_qualifier":
        return _screen_pattern(
            text,
            r"(?:,\s+(?:subject to|except where|only if|provided that|as long as|unless)\b[^.!?]+"
            r"|\bover time|\bin practice|\bat least initially)[.!?]?$",
            "A final qualifier may displace emphasis; confirm its scope before moving it",
        )
    if key == "ing_tail":
        return _screen_pattern(
            text,
            r",\s+(?:highlighting|underscoring|reflecting|demonstrating|illustrating|suggesting|showing|"
            r"implying|complicating|making|creating|noting|asking)\b[^.!?]+[.!?]?$",
            "A trailing participial clause may have unclear agency or attachment",
        )
    if key == "signpost_undelivered":
        return _screen_pattern(
            text,
            r"\b(?:what follows|the next (?:section|chapter)|the following (?:section|chapter)|"
            r"(?:this|the (?:next|following)) (?:section|chapter) (?:first |then )?(?:will |shall )?"
            r"(?:review|discuss|examine|consider|describes?|assess|compare|outlines?))\b",
            "A roadmap names a direction or promised treatment; verify what the destination delivers",
        )
    raise ValueError(f"No construction screen for {key}")
