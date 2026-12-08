"""Catalogue and policy for the opt-in ADR 0011 quality family."""

from ..signal_gate import GatePolicy
from .quality_rules import (
    COUNT_KEYS,
    FIGURES_MIN,
    LONG_BOUNDARIES,
    LONG_WORDS,
    PAIR_SIMILARITY,
    PAIR_WORDS,
    PILOT_COUNTS,
)

DEFINITIONS = {
    "contrastive_negation": (
        "Contrastive negation",
        "Count distinct bounded corrective alternatives, including confirmed adjacent frames.",
    ),
    "contrast_comma_negative": (
        "Comma with negative alternative",
        "Count aligned phrases joined by a corrective comma and negative.",
    ),
    "contrast_bare_not_but": (
        "Bare not … but",
        "Count aligned unmodified alternatives with not and but.",
    ),
    "contrast_rather_than": (
        "Rather-than alternative",
        "Count aligned alternatives connected by rather than.",
    ),
    "is_not_a_it_is_b_xsent": (
        "Cross-sentence contrast",
        "Count adjacent copular contrasts with an identifiable shared subject and aligned alternatives.",
    ),
    "rule_of_three": (
        "Three-item list",
        "Count bounded three-item coordination in prose.",
    ),
    "goal_announcement": (
        "Goal announcement",
        "Trial count of fixed goal-announcing frames at sentence starts.",
    ),
    "closing_announcement": (
        "Closing announcement",
        "Trial count of fixed closing frames at sentence starts.",
    ),
    "placeholder": (
        "Release placeholder",
        "Locate literal editorial markers and unresolved typed placeholders.",
    ),
    "cross_reference": (
        "Cross-reference",
        "Resolve the specific destination and direction; abstain when the available export does not establish scope.",
    ),
    "acronym_undefined": (
        "Undefined acronym",
        "Check the first eligible occurrence against nearby definitions, titles, glossary and audience exceptions.",
    ),
    "stacked_hedges": (
        "Redundant stacked hedges",
        "Check whether two qualifications weaken the same claim without distinct meanings.",
    ),
    "nominalisation": (
        "Light-verb nominalisation",
        "Check whether a nominalised action can be recovered as a verb without changing actor or meaning.",
    ),
    "agentless_passive": (
        "Missing duty holder",
        "Check consequential duties, evaluations and judgments for a recoverable actor in nearby context.",
    ),
    "long_sentence": (
        "Overloaded sentence",
        "Check competing claims or difficult nesting, allowing clear lists and established boundaries.",
    ),
    "number_soup": (
        "Competing figures",
        "Check whether figures obscure a claim while preserving denominators, chronology and qualifiers.",
    ),
    "near_duplicate": (
        "Repeated proposition",
        "Confirm one sentence pair sharing the same proposition, allowing purposeful section transitions.",
    ),
    "subject_verb_gap": (
        "Subject–verb interruption",
        "Check whether an interruption obscures the main subject–verb relation.",
    ),
    "end_qualifier": (
        "Displaced emphasis",
        "Check whether a final qualifier can move without changing its scope.",
    ),
    "ing_tail": (
        "Ambiguous participial tail",
        "Check agency, causal attachment or emphasis for a final participial clause.",
    ),
    "signpost_undelivered": (
        "Unfulfilled signpost",
        "Confirm what a roadmap promises, the intended scope and direction, and which topics actually follow.",
    ),
    "paragraph_main_point": (
        "Competing paragraph claims",
        "Identify two competing claims and their locations when a paragraph lacks a controlling proposition.",
    ),
    "term_drift": (
        "Term drift",
        "Verify the same referent across locations; protect valid general and specific terms.",
    ),
    "repetition_run": (
        "Repetition run",
        "Diagnose contiguous repetition only when an edit preserves informational content.",
    ),
    "repetition_echo": (
        "Local echo",
        "Held pending evidence of a removable repeat after topic-term and parallelism exclusions.",
    ),
    "opener_run": (
        "Repeated opener",
        "Held pending evidence that a repeated opener is empty rather than intentional.",
    ),
    "repetition_burst": (
        "Term burst",
        "Held pending reference distributions and proposition-level evidence.",
    ),
    "consistency": (
        "Broad consistency",
        "Deferred under task 0070; same-referent term drift has an explicit exception.",
    ),
}
HELD = {"repetition_echo", "opener_run", "repetition_burst", "consistency"}
SELECTOR_ONLY = PILOT_COUNTS | {"repetition_run"}
CONSTRUCTIONS = {
    "stacked_hedges",
    "nominalisation",
    "agentless_passive",
    "subject_verb_gap",
    "end_qualifier",
    "ing_tail",
    "signpost_undelivered",
}
LOCAL_SCREENS = CONSTRUCTIONS | {
    "acronym_undefined",
    "long_sentence",
    "number_soup",
    "near_duplicate",
    "cross_reference",
}
MODEL_KEYS = frozenset(DEFINITIONS) - set(COUNT_KEYS) - HELD - {"placeholder"}
POLICIES = {
    key: GatePolicy(
        "quality." + key,
        required_groups=(
            frozenset({"literal-scan", "typed-placeholder"})
            if key == "placeholder"
            else frozenset({"local-screen"})
            if key in LOCAL_SCREENS
            else frozenset()
        ),
        promoted=key == "placeholder",
        require_model=key in LOCAL_SCREENS,
        version="1.1.0" if key != "placeholder" else "1.0.0",
    )
    for key in DEFINITIONS
    if key not in COUNT_KEYS
}


def _threshold(expression, display, *thresholds):
    return dict(
        expression=expression,
        display=display,
        tests=[
            dict(metric=metric, operator="gte", value=value, unit=unit)
            for metric, value, unit in thresholds
        ],
    )


THRESHOLDS = {
    "long_sentence": _threshold(
        f"words >= {LONG_WORDS} AND boundary_cues >= {LONG_BOUNDARIES}",
        f"{LONG_WORDS} words and {LONG_BOUNDARIES} boundary cues, outside visibly structured passages",
        ("words", LONG_WORDS, "word"),
        ("boundary_cues", LONG_BOUNDARIES, "cue"),
    ),
    "number_soup": _threshold(
        f"figures >= {FIGURES_MIN}",
        f"{FIGURES_MIN} or more distinct figures",
        ("figures", FIGURES_MIN, "figure"),
    ),
    "near_duplicate": _threshold(
        f"minimum_pair_words >= {PAIR_WORDS} AND trigram_jaccard >= {PAIR_SIMILARITY}",
        f"Both sentences at least {PAIR_WORDS} words with trigram Jaccard at least {PAIR_SIMILARITY}",
        ("minimum_pair_words", PAIR_WORDS, "word"),
        ("trigram_jaccard", PAIR_SIMILARITY, "proportion"),
    ),
}


def catalogue_entry(
    key,
    label,
    definition,
    *,
    group,
    unit,
    policy=None,
    default=False,
    evidence="unvalidated",
    evidence_refs=(),
    threshold=None,
):
    listed = bool(policy and policy.promoted)
    return dict(
        key=key,
        group=group,
        unit=unit,
        label=label,
        definition=definition,
        why=None,
        before=None,
        after=None,
        evidence_class=evidence,
        evidence_refs=list(evidence_refs),
        scored=listed,
        listed=listed,
        default=default,
        gate_policy_id=policy.policy_id if policy else None,
        threshold=threshold,
    )


QUALITY_CATALOGUE = {
    key: catalogue_entry(
        key,
        label,
        definition,
        group="truth"
        if key == "placeholder"
        else "ai_pattern"
        if key in COUNT_KEYS
        else "clarity",
        unit="paragraph" if key == "paragraph_main_point" else "sentence",
        policy=POLICIES.get(key),
        default=key not in HELD | SELECTOR_ONLY,
        evidence="strong" if key == "placeholder" else "unvalidated",
        evidence_refs=(
            ("task:0050", "research:ai-isms-v2")
            if key in COUNT_KEYS
            else ("task:0089",)
            if key == "placeholder"
            else ("task:0070", "task:0082")
            if key == "term_drift"
            else ("task:0098",)
        ),
        threshold=THRESHOLDS.get(key),
    )
    for key, (label, definition) in DEFINITIONS.items()
}
