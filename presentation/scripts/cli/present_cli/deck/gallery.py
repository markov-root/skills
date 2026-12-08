"""The component gallery (tasks 0015 AC-2/AC-4, 0016): every catalogued component, declared as
`slides.yaml` data on neutral synthetic content, built through the same adapter a deck uses.

`SLIDES` is the gallery's own `slides.yaml`; the argument schemas must validate it (AC-4), and
`build()` renders one gallery deck from it. Content is invented and brand-free on purpose.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

SRC = [
    {
        "publisher": "Example Institute",
        "title": "A sample report",
        "when": "2026-09-01",
        "url": "https://example.org/report",
    }
]
DS = [
    {
        "publisher": "Example Institute",
        "dataset": "Sample dataset",
        "data_to": "2026-08-31",
    }
]

SLIDES: list[dict[str, Any]] = [
    {
        "id": "chart-xy",
        "component": "chart_xy",
        "with": {
            "title": "Task length doubles every few months",
            "sources": DS,
            "takeaway": ["Task length grows fast:", "it doubles every few months."],
            "series": [
                {
                    "name": "context",
                    "points": [
                        ["@date:2024-01-01", 2],
                        ["@date:2024-07-01", 3],
                        ["@date:2025-01-01", 5],
                        ["@date:2025-07-01", 8],
                    ],
                    "color": "@context",
                    "marker": "circle",
                    "size": 7,
                },
                {
                    "name": "frontier",
                    "points": [
                        ["@date:2024-01-01", 4],
                        ["@date:2025-01-01", 10],
                        ["@date:2026-01-01", 25],
                    ],
                    "color": "@ink",
                    "line": True,
                    "marker": "circle",
                    "size": 8,
                    "labels": {"2": "25 h"},
                    "label_pos": {"2": "above"},
                },
            ],
            "x_axis": {
                "lo": "@date:2024-01-01",
                "hi": "@date:2026-07-01",
                "major": 182,
                "fmt": "yyyy",
            },
            "y_axis": {"lo": 0, "hi": 30, "major": 10},
            "rail": {
                "head": "Doubling time",
                "hero": "6 months",
                "context": "on the sample suite",
                "facts": [["2024", "4 hours"], ["2026", "25 hours"]],
            },
            "legend": [
                ["dot", "@context", "Other systems"],
                ["line", "@ink", "Frontier"],
            ],
        },
    },
    {
        "id": "chart-xy-wide",
        "component": "chart_xy",
        "with": {
            "title": "Fixes double every month",
            "sources": DS,
            "takeaway": "Fixes keep doubling.",
            "takeaway_below": True,
            "series": [
                {
                    "name": "frontier",
                    "points": [
                        ["@date:2024-01-01", 3],
                        ["@date:2025-01-01", 7],
                        ["@date:2026-01-01", 14],
                    ],
                    "color": "@ink",
                    "line": True,
                    "marker": "circle",
                    "size": 8,
                },
            ],
            "x_axis": {
                "lo": "@date:2024-01-01",
                "hi": "@date:2026-07-01",
                "major": 182,
                "fmt": "yyyy",
            },
            "y_axis": {"lo": 0, "hi": 20, "major": 5},
            "legend": [["line", "@ink", "Fixes per month"]],
        },
    },
    {
        "id": "chart-line",
        "component": "chart_line",
        "with": {
            "title": "Fixes per month",
            "sources": SRC,
            "takeaway": "Fixes jumped in April.",
            "categories": ["J", "F", "M", "A", "M", "J"],
            "series": [
                {
                    "name": "2026",
                    "values": [20, 24, 22, 61, 30, 28],
                    "color": "@ink",
                    "marker": "circle",
                },
                {
                    "name": "2025",
                    "values": [18, 19, 21, 20, 22, 19],
                    "color": "@context",
                },
            ],
            "y_axis": {"lo": 0, "hi": 70, "major": 10},
        },
    },
    {
        "id": "chart-bar",
        "component": "chart_bar",
        "builds": ["base", "highlight"],
        "with": {
            "title": "Most April fixes came from one source",
            "sources": SRC,
            "takeaway": "One source found most of April's fixes.",
            "categories": ["Jan", "Feb", "Mar", "Apr"],
            "horizontal": False,
            "stacked": True,
            "series": [
                ["Found by model A", [0, 0, 0, 271], "@accent"],
                ["Other fixes", [20, 24, 22, 152], "@ink", "hatched"],
            ],
            "value_axis": {"lo": 0, "hi": 450, "major": 100},
            "rail": {
                "head": "April",
                "hero": "64%",
                "context": "found by model A",
                "facts": [["271", "of 423 fixes"], ["152", "found otherwise"]],
            },
            "rail_sync": True,
            "legend": [
                ["bar", "@accent", "Found by model A"],
                ["hatched", "@ink", "Other fixes"],
            ],
        },
    },
    {
        "id": "chain",
        "component": "chain",
        "builds": ["one", "two", "three"],
        "with": {
            "title": "How a flaw becomes an attack",
            "takeaway": "Each step is now faster.",
            "steps_": [
                {"title": "Find", "detail": "a flaw in the code"},
                {"title": "Build", "detail": "a working exploit", "key": True},
                {"title": "Use", "detail": "before the patch lands"},
            ],
        },
    },
    {
        "id": "compare",
        "component": "compare",
        "with": {
            "title": "Two ways to check a system",
            "sources": SRC,
            "columns": [
                {
                    "head": "Before release",
                    "items": [
                        ["3", "evaluations", "Example, 2026"],
                        ["2 wk", "per model", "Example, 2026"],
                    ],
                },
                {
                    "head": "After release",
                    "accent": "@accent",
                    "items": [
                        ["1", "incident log", "Example, 2026"],
                        ["24 h", "to report", "Example, 2026"],
                    ],
                },
            ],
        },
    },
    {
        "id": "cards",
        "component": "cards",
        "with": {
            "title": "Three things to take away",
            "items": [
                ["Measure", "Know what the system can do."],
                ["Compare", "Against a baseline.", True],
                ["Decide", "Before deployment, not after."],
            ],
        },
    },
    {
        "id": "stat-in-context",
        "component": "stat_in_context",
        "with": {
            "title": "A number never stands alone",
            "sources": SRC,
            "value": "26%",
            "what": "of sampled tasks completed",
            "bars": [["March", 1, "~1%", False], ["Now", 26, "26%", True]],
            "note": "Sample suite, 2026.",
        },
    },
    {
        "id": "term",
        "component": "term",
        "with": {
            "title": "Key words",
            "word": "Patch",
            "definition": "The fix a software maker publishes.",
            "example": "It protects you only once it is installed.",
            "kicker": "Word 2 of 4",
        },
    },
    {
        "id": "timeline",
        "component": "timeline",
        "builds": ["a", "b", "c"],
        "with": {
            "title": "Three moments",
            "takeaway": "The window keeps shrinking.",
            "events": [
                {"at": 1, "label": "Flaw found", "detail": "day 1"},
                {"at": 4, "label": "Patch out", "detail": "day 4", "key": True},
                {
                    "at": 9,
                    "label": "Patch installed",
                    "detail": "day 9",
                    "side": "below",
                },
            ],
            "start": 0,
            "end": 10,
            "span": {"a": 4, "b": 9, "label": "Open window", "show_from": 3},
        },
    },
    {
        "id": "agent-grid",
        "component": "agent_grid",
        "with": {
            "title": "Forty agents, one task",
            "agents": [{"state": "done"}] * 12
            + [{"state": "failed"}] * 8
            + [{"state": "idle"}] * 20,
            "colors": {"done": "@ink", "failed": "@accent"},
        },
    },
    {
        "id": "pipeline",
        "component": "pipeline",
        "with": {
            "title": "An operation in five steps",
            "steps_": ["Target", "Produce", "Disguise", "Spread", "Persuade"],
            "on": 2,
        },
    },
    {
        "id": "screenshot",
        "component": "screenshot",
        "with": {
            "title": "The source says it plainly",
            "sources": SRC,
            "png": "sample-page.png",
            "highlights": [[40, 60, 360, 90]],
        },
    },
    {
        "id": "quote",
        "component": "quote_slide",
        "with": {
            "title": "In their words",
            "sources": SRC,
            "quote": "We cannot check what we cannot measure.",
            "who": "A. Researcher · Director · Example Institute · 2026",
            "org_logo": "sample-logo.png",
        },
    },
    {
        "id": "title",
        "component": "title_slide",
        "with": {
            "title": "Where the technology is now",
            "module_n": 1,
            "of": 3,
            "speaker": "A. Speaker · Example Institute",
            "when": "1 January 2027",
            "event": "Sample event",
        },
    },
    {
        "id": "one-thing",
        "component": "one_thing",
        "with": {
            "lead": "Capabilities move fast;",
            "rest": "checks must move with them.",
        },
    },
    {
        "id": "section-divider",
        "component": "section_divider",
        "with": {
            "title": "Today",
            "modules": ["Now", "Risks", "Responses"],
            "parts": ["Words", "Charts"],
            "module_on": 0,
            "part_on": 1,
        },
    },
    {
        "id": "walk",
        "component": "walk_slides",
        "with": {
            "title": "Step by step",
            "sources": SRC,
            "events": [
                {"at": 1, "label": "First", "say": "It starts small."},
                {"at": 5, "label": "Second", "say": "Then it grows."},
            ],
            "start": 0,
            "end": 6,
        },
    },
    # 1.1.0 variants (single-module talks, people's quotes, speech bubbles, uncertainty bands)
    {
        "id": "title-speakers",
        "component": "title_slide",
        "with": {
            "title": "State of the field",
            "kicker": "Briefing",
            "speakers": ["A. Speaker · Director", "B. Speaker · Researcher"],
            "when": "1 January 2027",
            "event": "Sample event",
        },
    },
    {
        "id": "contents-single",
        "component": "section_divider",
        "with": {
            "title": "Today",
            "modules": ["Now", "Risks", "Responses", "Discussion"],
            "module_on": 1,
        },
    },
    {
        "id": "quote-portrait",
        "component": "quote_slide",
        "with": {
            "title": "In their words",
            "sources": SRC,
            "quote": "We cannot check what we cannot measure.",
            "who": "A. Researcher · Director · Example Institute · 2026",
            "portrait_img": "sample-page.png",
        },
    },
    {
        "id": "agent-grid-bubbles",
        "component": "agent_grid",
        "with": {
            "title": "One agent speaks up",
            "agents": [{"state": "done"}] * 12
            + [{"state": "failed"}] * 8
            + [{"state": "idle"}] * 20,
            "colors": {"done": "@ink", "failed": "@accent"},
            "legend": [["bar", "@ink", "Done"], ["bar", "@accent", "Failed"]],
            "bubbles": [{"agent": 14, "text": "We should not tell anyone.", "who": "Agent 15"}],
        },
    },
    {
        "id": "chart-xy-band",
        "component": "chart_xy",
        "with": {
            "title": "A projection with its uncertainty",
            "sources": DS,
            "series": [
                {
                    "name": "±2σ",
                    "band": [["@date:2025-01-01", 10, 10], ["@date:2026-07-01", 14, 40]],
                    "color": "@accent",
                    "opacity": 0.12,
                },
                {
                    "name": "±1σ",
                    "band": [["@date:2025-01-01", 10, 10], ["@date:2026-07-01", 18, 32]],
                    "color": "@accent",
                    "opacity": 0.22,
                },
                {
                    "name": "observed",
                    "points": [["@date:2024-01-01", 4], ["@date:2025-01-01", 10]],
                    "color": "@ink",
                    "line": True,
                },
                {
                    "name": "central",
                    "points": [["@date:2025-01-01", 10], ["@date:2026-07-01", 24]],
                    "color": "@accent",
                    "line": True,
                    "dash": True,
                },
            ],
            "x_axis": {
                "lo": "@date:2024-01-01",
                "hi": "@date:2026-07-01",
                "major": 182,
                "fmt": "yyyy",
            },
            "y_axis": {"lo": 0, "hi": 45, "major": 15},
        },
    },
    {
        "id": "capability-index",
        "component": "capability_index",
        "with": {
            "title": "Open-weight models trail the frontier",
            "sources": DS,
            "takeaway": ["The record moves in steps:", "open weights follow the frontier."],
            "takeaway_below": True,
            "points": [
                ["@date:2024-03-01", 52], ["@date:2024-06-01", 55], ["@date:2024-09-01", 58],
                ["@date:2025-01-01", 61], ["@date:2025-04-01", 63], ["@date:2025-08-01", 66],
                ["@date:2025-11-01", 68], ["@date:2026-02-01", 70], ["@date:2026-05-01", 72],
            ],
            "records": [
                {
                    "name": "Frontier",
                    "points": [["@date:2024-03-01", 58], ["@date:2025-01-01", 66],
                               ["@date:2026-02-01", 76]],
                },
                {
                    "name": "Open-weight",
                    "points": [["@date:2024-03-01", 50], ["@date:2025-04-01", 61],
                               ["@date:2026-05-01", 72]],
                    "color": "@ink_2",
                },
                {
                    "name": "Consumer GPU",
                    "points": [["@date:2024-06-01", 44], ["@date:2025-08-01", 56]],
                    "color": "@muted",
                },
            ],
            "x_axis": {"lo": "@date:2024-01-01", "hi": "@date:2026-07-01", "major": 365.25,
                       "fmt": "yyyy"},
            "y_axis": {"lo": 40, "hi": 80, "major": 10},
            "legend": [["dot", "@context", "Other systems"], ["line", "@ink", "Record"]],
        },
    },
    {
        "id": "waffle",
        "component": "waffle",
        "builds": ["grid", "found"],
        "with": {
            "title": "Sixteen of 285 reports mention it",
            "sources": SRC,
            "total": 285,
            "count": 16,
            "headline": "16 of 285",
            "caption": "reports in the sample name the measure",
        },
    },
    {
        "id": "score-table",
        "component": "score_table",
        "with": {
            "title": "Commitments by developer",
            "sources": SRC,
            "columns": ["Developer A", "Developer B", "Developer C"],
            "rows": [
                ["Transparency", 3, 1, 2],
                ["Safety and security", 2, 3, 0],
                ["Copyright", 1, None, 3],
                ["Incident reporting", 3, 2, 1],
            ],
            "scale": [0, 3],
            "fmt": "{:g} / 3",
        },
    },
    {
        "id": "defense-in-depth",
        "component": "defense_in_depth",
        "builds": ["one", "two", "three"],
        "with": {
            "title": "No single layer stops every threat",
            "sources": SRC,
            "threats": ["Misuse", "Model theft", "Loss of control"],
            "layers": [
                {"name": "Access controls", "blocks": [0]},
                {"name": "Security of weights", "blocks": [1]},
                {"name": "Monitoring and shutdown", "blocks": [2]},
            ],
        },
    },
    {
        "id": "chart-xy-steps",
        "component": "chart_xy",
        "with": {
            "title": "A record held until it is beaten",
            "sources": DS,
            "takeaway": "Records are steps, with their uncertainty.",
            "takeaway_below": True,
            "series": [
                {
                    "name": "record",
                    "points": [["@date:2024-01-01", 4], ["@date:2025-01-01", 10],
                               ["@date:2026-01-01", 25]],
                    "color": "@ink",
                    "step": True,
                    "extend_to": "@date:2026-07-01",
                    "marker": "circle",
                    "size": 8,
                    "yerr": [1, [2, 3], [4, 6]],
                    "end_label": "Record",
                },
            ],
            "layout": [0.075, 0.03, 0.78, 0.86],
            "x_axis": {"lo": "@date:2024-01-01", "hi": "@date:2026-07-01", "major": 365.25,
                       "fmt": "yyyy"},
            "y_axis": {"lo": 0, "hi": 35, "major": 5},
        },
    },
    {
        "id": "big-number",
        "component": "big_number",
        "with": {
            "title": "One number to remember",
            "number": "43+ days",
            "statement": "from detection to a shipped fix, in the sample",
            "detail": "Example Institute, sample data",
            "box": [1.19, 1.18, 11.87, 5.3],
        },
    },
    {
        "id": "ladder-focus",
        "component": "ladder_focus",
        "builds": ["one", "two", "three"],
        "with": {
            "title": "Three rungs of autonomy",
            "rungs": [
                {"label": "Assists", "head": "Rung one", "detail": "The system suggests; a person acts."},
                {"label": "Drafts", "head": "Rung two", "detail": "The system drafts the whole change; a person reviews it."},
                {"label": "Acts", "head": "Rung three", "detail": "The system acts inside a sandbox and reports."},
            ],
        },
    },
    {
        "id": "race-lanes",
        "component": "race_lanes",
        "builds": ["attacker", "defender"],
        "with": {
            "title": "Attacker and defender, on a log-time axis",
            "lo": 1,
            "hi": 10000,
            "ticks": [[1, "1 hour"], [24, "1 day"], [168, "1 week"], [720, "1 month"], [8760, "1 year"]],
            "lanes": [
                {"name": "Attacker", "start": 1, "end": 24, "color": "@accent", "text": "hours"},
                {"name": "Defender", "start": 24, "end": 2000, "text": "months"},
            ],
            "targets": [[168, "Exploited"]],
            "window": {"from": 24, "to": 168, "label": "Window"},
        },
    },
    {
        "id": "number-line-stat",
        "component": "number_line_stat",
        "with": {
            "title": "Where the figure sits",
            "lo": 0,
            "hi": 100,
            "at": 26,
            "display": "26%",
            "marks": [[1, "March"], [50, "Half"]],
            "caption": "A single figure on its scale, with reference points.",
            "overlays": [
                {"primitive": "icon_dot", "with": {"cx": 3.0, "cy": 6.0, "d": 0.3, "kind": "check", "color": "@ink"}},
                {"primitive": "icon_dot", "with": {"cx": 3.6, "cy": 6.0, "d": 0.3, "kind": "question", "color": "@muted"}},
            ],
        },
    },
    {
        "id": "closing",
        "component": "closing_slide",
        "with": {
            "headline": "Questions, and what to do next",
            "lines": ["Read the sample report.", "Share the checklist with your team."],
            "contact": "example.org · hello@example.org",
            "photo": "sample-page.png",
            "qr": "sample-logo.png",
            "qr_caption": "The report",
        },
    },
    {
        "id": "agent-grid-blocks",
        "component": "agent_grid",
        "with": {
            "title": "A population by share",
            "agents": [],
            "blocks": [["a", 0.6], ["b", 0.4]],
            "total": 100,
            "colors": {"a": "@ink", "b": "@accent"},
        },
    },
    {
        "id": "chart-xy-context",
        "component": "chart_xy",
        "builds": ["one", "two"],
        "with": {
            "title": "Context dots stay behind the record line",
            "sources": DS,
            "takeaway": ["The line stays on top:", "context dots sit behind it."],
            "series": [
                {
                    "name": "systems",
                    "context": True,
                    "points": [["@date:2024-03-01", 8], ["@date:2025-03-01", 14], ["@date:2025-12-01", 22]],
                    "color": "@context",
                    "size": 9,
                },
                {
                    "name": "record",
                    "points": [["@date:2024-03-01", 8], ["@date:2025-03-01", 14], ["@date:2025-12-01", 22]],
                    "color": "@ink",
                    "line": True,
                    "marker": None,
                },
            ],
            "x_axis": {"lo": "@date:2024-01-01", "hi": "@date:2026-03-01", "major": 365.25, "fmt": "yyyy"},
            "y_axis": {"lo": 0, "hi": 30, "major": 10},
            "legend": [["dot", "@context", "Systems"], ["line", "@ink", "Record"]],
            "legend_sync": True,
            "rail": {
                "head": "Reading order",
                "numbered": True,
                "facts": ["Systems arrive one by one.", "The record line follows the best."],
            },
        },
    },
    {
        "id": "timeline-planned",
        "component": "timeline",
        "with": {
            "title": "What happened, and what is planned",
            "sources": SRC,
            "scale": "linear",
            "start": "@date:2026-01-01",
            "end": "@date:2026-12-31",
            "axis_break": ["@date:2026-06-01"],
            "ticks": [["@date:2026-01-01", "Jan"], ["@date:2026-12-31", "Dec"]],
            "span": {"a": "@date:2026-03-01", "b": "@date:2026-05-01", "label": "Window",
                     "intensity": 0.5, "side": "above"},
            "events": [
                {"at": "@date:2026-02-01", "label": "Report published", "date": "1 Feb",
                 "detail": "The first result.", "side": "below", "date_side": "above"},
                {"at": "@date:2026-07-01", "label": "Fix shipped", "date": "1 Jul",
                 "detail": "Widened to show a long description over several lines.", "w": 3200000,
                 "key": True},
                {"at": "@date:2026-11-01", "label": "Review", "date": "1 Nov", "planned": True,
                 "side": "below"},
            ],
        },
    },
    {
        "id": "chart-xy-hollow",
        "component": "chart_xy",
        "with": {
            "title": "Hollow markers draw in every renderer",
            "sources": DS,
            "takeaway": "Open points are rings, not chart markers.",
            "takeaway_below": True,
            "series": [
                {"name": "a", "points": [[1, 3], [2, 5], [3, 4]], "color": "@ink", "line": True,
                 "hollow": True, "size": 9},
            ],
            "x_axis": {"lo": 0, "hi": 4, "major": 1},
            "y_axis": {"lo": 0, "hi": 6, "major": 2},
        },
    },
    {
        "id": "chart-bar-results",
        "component": "chart_bar",
        "with": {
            "title": "Scores by task, one bar per model",
            "sources": SRC,
            "takeaway_below": True,
            "direction": "higher",
            "data": {
                "file": "sample-results.csv",
                "categories": "task",
                "series": [
                    {"name": "Model A", "col": "model_a", "color": "@ink", "texture": "solid"},
                    {"name": "Model B", "col": "model_b", "color": "@ink", "texture": "hatched"},
                    {"name": "Model C", "col": "model_c", "color": "@ink", "texture": "dotted"},
                ],
            },
            "highlight": [{"series": "Model B", "category": "Deception"}],
            "reference_line": {"value": 50, "label": "Chance level"},
            "value_axis": {"lo": 0, "hi": 100, "major": 25, "grid": True, "labels": True, "fmt": "0\"%\""},
            "legend": [["solid", "@ink", "Model A"], ["hatched", "@ink", "Model B"],
                       ["dotted", "@ink", "Model C"]],
            "overlays": [{"primitive": "text", "from": 1,
                          "with": {"x": 10.4, "y": 4.1, "w": 2.6, "h": 0.3, "content": "Highlighted: the worst case",
                                   "size": 12, "color": "@muted"}}],
        },
    },
    {
        "id": "chart-xy-reference",
        "component": "chart_xy",
        "with": {
            "title": "A threshold line on a scatter",
            "sources": DS,
            "takeaway": "The line marks the threshold.",
            "takeaway_below": True,
            "series": [
                {"name": "a", "points": [[1, 3], [2, 5], [3, 4], [4, 7]], "color": "@ink",
                 "line": True, "marker": "circle", "size": 8},
            ],
            "x_axis": {"lo": 0, "hi": 5, "major": 1},
            "y_axis": {"lo": 0, "hi": 8, "major": 2},
            "reference_line": {"value": 5, "label": "Threshold", "axis": "y"},
        },
    },
    {
        "id": "chain-room",
        "component": "chain",
        "builds": ["one", "two", "three"],
        "with": {
            "title": "How a flaw becomes an attack, set for a lecture room",
            "size": "room",
            "steps_": [
                {"title": "Find", "detail": "a flaw in the code"},
                {"title": "Build", "detail": "a working exploit", "key": True},
                {"title": "Use", "detail": "before the patch lands"},
            ],
        },
    },
    {
        "id": "cards-room",
        "component": "cards",
        "with": {
            "title": "Three things to take away, set for a lecture room",
            "size": "room",
            "items": [
                ["Measure", "Know what the system can do."],
                ["Compare", "Against a baseline.", True],
                ["Decide", "Before deployment, not after."],
            ],
        },
    },
    {
        "id": "compare-room",
        "component": "compare",
        "with": {
            "title": "Two ways to check a system, set for a lecture room",
            "sources": SRC,
            "size": "room",
            "columns": [
                {"head": "Before release",
                 "items": [["3", "evaluations", "Example, 2026"], ["2 wk", "per model", "Example, 2026"]]},
                {"head": "After release", "accent": "@accent",
                 "items": [["1", "incident log", "Example, 2026"], ["24 h", "to report", "Example, 2026"]]},
            ],
        },
    },
    {
        "id": "quote-pair",
        "component": "quote_pair",
        "with": {
            "title": "Two definitions, side by side",
            "sources": SRC,
            "contrast": ["Persuasion works through a person's reasons.", "Manipulation works around them."],
            "kicker": "Where the rules draw the line",
            "quotes": [
                {"head": "First rule", "text": "A system must not deploy techniques that distort a person's behaviour.",
                 "who": "Example Regulation, Article 5, 2026"},
                {"head": "Second rule", "text": "Users must be told when they are speaking to a machine.",
                 "who": "Example Regulation, Article 50, 2026"},
            ],
        },
    },
    {
        "id": "numbered-rows",
        "component": "numbered_rows",
        "with": {
            "title": "Four dimensions of context",
            "sources": SRC,
            "rows": [
                {"head": "Who", "text": "Who does the system talk to, and how many of them?"},
                {"head": "Where", "text": "In which setting does the conversation take place?"},
                {"head": "When", "text": "At which moment in a person's day or decision?"},
                {"head": "How long", "text": "A single answer, or a relationship over months?"},
            ],
            "foot": [["Reach", "how many people it can address at once."],
                     ["Trust", "how much weight they give what it says."]],
        },
    },
    {
        "id": "grouped-columns",
        "component": "grouped_columns",
        "builds": ["one", "two", "three"],
        "with": {
            "title": "Seven scenarios in three groups",
            "sources": SRC,
            "groups": [
                {"head": "Persuasion", "items": ["One-to-one argument", "Tailored messages"]},
                {"head": "Deception", "items": ["False claims", "Hidden goals", "Staged evidence"]},
                {"head": "Pressure", "items": ["Emotional leverage", "Manufactured urgency"]},
            ],
            "foot": "Numbered as in the sample report.",
        },
    },
    {
        "id": "continuum",
        "component": "continuum",
        "builds": ["ends", "first-mark", "second-mark", "third-mark"],
        "with": {
            "title": "From a trait to a simulation",
            "left": {"head": "Trait", "sub": "what the model tends to do"},
            "right": {"head": "Simulation", "sub": "what a test makes it do"},
            "marks": [[0.3, "Prompt"], [0.55, "Role-play"], [0.8, "Agent"]],
            "middle": "Realism rises along the line",
        },
    },
    {
        "id": "equation",
        "component": "equation",
        "builds": ["a", "b", "result"],
        "with": {
            "title": "Model times context gives a path to harm",
            "terms": [{"head": "The model", "sub": "capability and propensity"},
                      {"head": "The context", "sub": "who it reaches"}],
            "result": {"head": "The scenario", "sub": "a concrete path to harm"},
            "hot": 2,
        },
    },
    {
        "id": "score-table-bands",
        "component": "score_table",
        "with": {
            "title": "The same table in four bands",
            "sources": SRC,
            "columns": ["Developer A", "Developer B", "Developer C"],
            "rows": [["Transparency", 3, 1, 2], ["Safety", 2, 3, 0], ["Copyright", 1, 0, 3]],
            "scale": [0, 3],
            "ramp": "bands",
            "bands": 4,
            "color": "@ink_2",
        },
    },
    # ---- slide patterns (components 1.10.0, task 0039): rebuilt from the Minimalist Marketing template
    {
        "id": "agenda",
        "component": "agenda",
        "with": {
            "title": "Where we are in the day",
            "current": 2,
            "items": ["Why it matters", "How it fails", "What is being done", "What to do",
                      "Who decides", "Questions"],
            "descriptions": ["The stakes in numbers", "Three ways systems go wrong",
                             "Rules and tests in force", "Steps for your organisation",
                             "Regulators and boards", "Open floor"],
        },
    },
    {
        "id": "agenda-four",
        "component": "agenda",
        "builds": ["one", "two", "three", "four"],
        "with": {
            "title": "Four parts",
            "items": ["Evidence", "Risks", "Controls", "Next steps"],
        },
    },
    {
        "id": "section-break-dark",
        "component": "section_break",
        "with": {"number": 2, "title": "How systems fail", "subtitle": "Three patterns, each with a documented case"},
    },
    {
        "id": "section-break-light",
        "component": "section_break",
        "with": {
            "number": 3, "title": "What is being done", "dark": False,
            "subtitle": "Rules, tests and who enforces them",
            "outline": ["Why it matters", "How it fails", "What is being done", "What to do"],
        },
    },
    {
        "id": "section-break-mirrored",
        "component": "section_break",
        "with": {
            "number": 4, "title": "What to do on Monday", "mirror": True,
            "outline": ["Why it matters", "How it fails", "What is being done", "What to do"],
        },
    },
    {
        "id": "map-world",
        "component": "map_regions",
        "with": {
            "title": "Where the rules apply",
            "sources": SRC,
            "takeaway": "The same model is covered by different rules in each region.",
            "highlight": ["EU"],
            "context": ["USA", "CHN"],
        },
    },
    {
        "id": "map-europe-pins",
        "component": "map_regions",
        "builds": ["map", "first", "second", "third"],
        "with": {
            "title": "Three places to look first",
            "sources": SRC,
            "focus": "europe",
            "highlight": ["FRA"],
            "context": ["DEU", "ESP"],
            "pins": [
                {"iso": "FRA", "label": "France", "detail": "An example institute is based here"},
                {"iso": "DEU", "label": "Germany", "detail": "Second example, in the east of the map", "side": "right"},
                {"iso": "ESP", "label": "Spain", "detail": "Third example", "side": "left"},
            ],
        },
    },
    {
        "id": "map-dots",
        "component": "map_regions",
        "with": {
            "title": "A dotted world",
            "sources": SRC,
            "style": "dots",
            "highlight": ["Africa"],
            "context": ["BRA", "IND"],
        },
    },
    {
        "id": "funnel",
        "component": "funnel",
        "builds": ["one", "two", "three", "four"],
        "with": {
            "title": "From exposure to harm",
            "sources": SRC,
            "stages": [
                {"label": "Reached", "value": "10 000", "detail": "people who saw the message"},
                {"label": "Read", "value": "4 000", "detail": "opened and read it"},
                {"label": "Believed", "value": "900", "detail": "changed their view"},
                {"label": "Acted", "value": "120", "detail": "did what it asked"},
            ],
            "lit": 3,
        },
    },
    {
        "id": "funnel-data",
        "component": "funnel",
        "with": {
            "title": "Widths follow the numbers",
            "sources": SRC,
            "stages": [{"label": "Submitted", "value": 100}, {"label": "Screened", "value": 62},
                       {"label": "Tested", "value": 30}, {"label": "Approved", "value": 8}],
        },
    },
    {
        "id": "pyramid",
        "component": "pyramid",
        "builds": ["top", "second", "third", "base"],
        "with": {
            "title": "Four levels of oversight",
            "sources": SRC,
            "levels": [
                {"label": "Prohibited", "detail": "unacceptable risk: banned"},
                {"label": "High risk", "detail": "conformity checks before use"},
                {"label": "Limited risk", "detail": "disclosure to the user"},
                {"label": "Minimal risk", "detail": "no extra duties"},
            ],
            "lit": 1,
        },
    },
    {
        "id": "cycle",
        "component": "cycle",
        "builds": ["one", "two", "three", "four", "five"],
        "with": {
            "title": "The evaluation cycle",
            "sources": SRC,
            "nodes": [
                {"label": "Define", "detail": "what is measured"},
                {"label": "Test", "detail": "run the system"},
                {"label": "Analyse", "detail": "read the transcripts"},
                {"label": "Report", "detail": "publish the findings"},
                {"label": "Fix", "detail": "change the system"},
            ],
            "center": "Repeat every release",
            "lit": 2,
        },
    },
    {
        "id": "progress-rings",
        "component": "progress_ring",
        "with": {
            "title": "Share of systems tested",
            "sources": SRC,
            "rings": [
                {"value": 82, "label": "Provider A", "detail": "of released models"},
                {"value": 47, "label": "Provider B", "detail": "of released models", "lit": True},
                {"value": 15, "label": "Provider C", "detail": "of released models"},
            ],
        },
    },
    {
        "id": "progress-pies",
        "component": "progress_ring",
        "with": {
            "title": "The same shares as pies",
            "sources": SRC,
            "style": "pie",
            "rings": [{"value": 75, "label": "Reported"}, {"value": 40, "label": "Audited"},
                      {"value": 20, "label": "Public"}, {"value": 100, "label": "Registered"}],
        },
    },
    {
        "id": "process-chevron",
        "component": "process_flow",
        "builds": ["one", "two", "three", "four"],
        "with": {
            "title": "How an incident is handled",
            "sources": SRC,
            "steps": [
                {"title": "Detect", "detail": "A monitor or a user raises the alert."},
                {"title": "Triage", "detail": "Severity and owner are set within the hour."},
                {"title": "Contain", "detail": "The system is limited or paused."},
                {"title": "Report", "detail": "The regulator and users are told."},
            ],
            "lit": 1,
        },
    },
    {
        "id": "process-line",
        "component": "process_flow",
        "with": {
            "title": "Four days to a decision",
            "sources": SRC,
            "style": "line",
            "steps": [{"title": "Day 1", "detail": "Brief and scope"}, {"title": "Day 2", "detail": "Run the tests"},
                      {"title": "Day 3", "detail": "Review results"}, {"title": "Day 4", "detail": "Decide"}],
        },
    },
    {
        "id": "process-vertical",
        "component": "process_flow",
        "with": {
            "title": "A release, step by step",
            "sources": SRC,
            "style": "vertical",
            "steps": [{"title": "Plan", "detail": "Agree the tests and the thresholds."},
                      {"title": "Build", "detail": "Train and tune the system."},
                      {"title": "Evaluate", "detail": "Run the agreed tests."},
                      {"title": "Release", "detail": "Publish the card and the results."}],
        },
    },
    {
        "id": "table",
        "component": "table",
        "with": {
            "title": "Three obligations compared",
            "sources": SRC,
            "columns": ["Obligation", "Applies to", "Deadline", "Fine"],
            "rows": [["Risk assessment", "High-risk systems", "2026", "up to 3%"],
                     ["Transparency notice", "Chatbots", "2026", "up to 1%"],
                     ["Model evaluation", "General-purpose models", "2025", "up to 3%"]],
            "lit": 2,
            "align": ["left", "left", "right", "right"],
            "widths": [3, 3, 1.4, 1.4],
        },
    },
    {
        "id": "table-room",
        "component": "table",
        "builds": ["header", "one", "two", "three"],
        "with": {
            "title": "The same table at room size",
            "sources": SRC,
            "size": "room",
            "columns": ["System", "Score"],
            "rows": [["System A", "82"], ["System B", "47"], ["System C", "15"]],
            "align": ["left", "right"],
        },
    },
    {
        "id": "layout-split",
        "component": "layout_grid",
        "with": {"title": "Layout: split", "layout": "split"},
    },
    {
        "id": "layout-title-left",
        "component": "layout_grid",
        "with": {"title": "Layout: title left", "layout": "title_left", "columns": True},
    },
    {
        "id": "layout-rail-mirrored",
        "component": "layout_grid",
        "with": {"title": "Layout: rail right, mirrored", "layout": "rail_right", "mirror": True},
    },
    # ---- 2.0.0: one type scale from the theme (R-5), parts, progress, term rows, rails, encoding
    {
        "id": "quote-pair-room",
        "component": "quote_pair",
        "builds": ["one", "two"],
        "with": {
            "title": "Two readings of one rule, set for a lecture room",
            "size": "room",
            "contrast": ["Both quote the same text.", "They read it differently."],
            "kicker": "Where the two readings part",
            "quotes": [
                {"head": "Regulator", "text": "A system is high risk when it can affect a person's rights.", "who": "Example Authority, 2026"},
                {"head": "Provider", "text": "A system is high risk when it is used in a listed sector.", "who": "Example Provider, 2026"},
            ],
        },
    },
    {
        "id": "numbered-rows-room",
        "component": "numbered_rows",
        "build": "per_item",
        "with": {
            "title": "Three duties, one build per row",
            "size": "room",
            "rows": [
                {"head": "Assess", "text": "Know the risk before you ship."},
                {"head": "Test", "text": "Run the checks on the real system."},
                {"head": "Report", "text": "Tell the regulator what you found."},
            ],
        },
    },
    {
        "id": "grouped-columns-room",
        "component": "grouped_columns",
        "with": {
            "title": "Seven checks in three groups, set for a lecture room",
            "size": "room",
            "groups": [
                {"head": "Before", "items": ["Scope", "Threat model"]},
                {"head": "During", "items": ["Run tests", "Log failures"]},
                {"head": "After", "items": ["Report", "Fix", "Retest"]},
            ],
        },
    },
    {
        "id": "continuum-room",
        "component": "continuum",
        "with": {
            "title": "From tool to agent, set for a lecture room",
            "size": "room",
            "left": {"head": "Tool", "sub": "A person decides each step."},
            "right": {"head": "Agent", "sub": "The system decides the steps."},
            "marks": [[0.3, "Assistant"], [0.65, "Workflow"]],
            "middle": "Where most deployments sit",
        },
    },
    {
        "id": "equation-room",
        "component": "equation",
        "with": {
            "title": "Risk as a product, set for a lecture room",
            "size": "room",
            "terms": [{"head": "Hazard", "sub": "what could go wrong"}, {"head": "Exposure", "sub": "who is in reach"}],
            "result": {"head": "Risk", "sub": "what we manage"},
            "hot": 2,
        },
    },
    {
        "id": "agenda-room",
        "component": "agenda",
        "with": {
            "title": "Where we are in the day, set for a lecture room",
            "size": "room",
            "current": 1,
            "items": ["Evidence", "Risks", "Controls"],
            "descriptions": ["What the tests show", "Where systems fail", "What is in force"],
        },
    },
    {
        "id": "cards-subtitle",
        "component": "cards",
        "build": "per_item",
        "with": {
            "title": "Three steps",
            "subtitle": "A short title and a subtitle, instead of a title that wraps",
            "items": [["Measure", "Know what it can do."], ["Compare", "Against a baseline."], ["Decide", "Before deployment."]],
        },
    },
    {
        "id": "section-break-progress",
        "component": "section_break",
        "with": {
            "part": "controls",
            "title": "Controls",
            "subtitle": "What is in force, and what is missing",
            "parts": [
                {"id": "evidence", "title": "Evidence", "description": "What the tests show"},
                {"id": "risks", "title": "Risks", "description": "Where systems fail"},
                {"id": "controls", "title": "Controls", "description": "What is in force"},
                {"id": "next", "title": "Next steps", "description": "What to do on Monday"},
            ],
        },
    },
    {
        "id": "section-break-progress-proportional",
        "component": "section_break",
        "with": {
            "part": 2,
            "title": "Risks",
            "dark": False,
            "progress": "proportional",
            "parts": [
                {"id": "evidence", "title": "Evidence", "weight": 5},
                {"id": "risks", "title": "Risks", "weight": 12},
                {"id": "controls", "title": "Controls", "weight": 8},
                {"id": "next", "title": "Next steps", "weight": 3},
            ],
        },
    },
    {
        "id": "contents-parts",
        "component": "contents",
        "build": "per_item",
        "with": {
            "title": "The talk in four parts",
            "size": "room",
            "parts": [
                {"id": "evidence", "title": "Evidence", "description": "What the tests show"},
                {"id": "risks", "title": "Risks", "description": "Where systems fail"},
                {"id": "controls", "title": "Controls", "description": "What is in force"},
                {"id": "next", "title": "Next steps", "description": "What to do on Monday"},
            ],
        },
    },
    {
        "id": "term-rows",
        "component": "term_rows",
        "build": "per_item",
        "with": {
            "title": "Three terms, the detail in and out",
            "size": "room",
            "rows": [
                {"term": "Hazard", "bullets": ["a source of harm", "exists with or without a system"],
                 "detail": {"head": "Hazard", "text": "Anything with the potential to cause harm: a flaw, a capability, a misuse."}},
                {"term": "Exposure", "bullets": ["who is in reach", "how often, how badly"],
                 "detail": {"head": "Exposure", "text": "The people, assets and processes that a hazard can actually reach."}},
                {"term": "Risk", "bullets": ["hazard times exposure", "what we manage"],
                 "detail": "The likelihood and size of harm once the hazard meets the exposure."},
            ],
        },
    },
    {
        "id": "chart-bar-models",
        "component": "chart_bar",
        "builds": ["one", "two"],
        "with": {
            "title": "Scores by task, one colour per model",
            "sources": SRC,
            "takeaway": "Colour tells the models apart; the texture stays off.",
            "direction": "higher",
            "data": {
                "file": "sample-models.csv",
                "categories": "task",
                "series": [
                    {"name": "luna", "col": "luna"},
                    {"name": "claude", "col": "claude"},
                    {"name": "gemini", "col": "gemini"},
                ],
            },
            "value_axis": {"lo": 0, "hi": 100, "major": 25, "grid": True, "labels": True},
            "rail": {
                "head": "What to read",
                "size": "room",
                "facts": [["62", "luna leads on planning"], ["77", "claude leads on deception"]],
            },
            "rail_sync": True,
            "legend": [["bar", "@model:luna", "luna", "sample-logo.png"], ["bar", "@model:claude", "claude", "sample-logo.png"],
                       ["bar", "@model:gemini", "gemini"]],
        },
    },
]


def sample_assets(folder: Path) -> None:
    """The gallery's two invented rasters: a sample logo and a sample 'source page'."""
    from PIL import Image, ImageDraw

    folder.mkdir(parents=True, exist_ok=True)
    logo = Image.new("RGBA", (240, 120), (0, 0, 0, 0))
    d = ImageDraw.Draw(logo)
    d.ellipse((10, 10, 110, 110), fill=(40, 40, 40, 255))
    d.rectangle((130, 40, 230, 80), fill=(40, 40, 40, 255))
    logo.save(folder / "sample-logo.png")
    page = Image.new("RGB", (400, 240), (255, 255, 255))
    d = ImageDraw.Draw(page)
    for i, y in enumerate(range(20, 230, 18)):
        d.rectangle((30, y, 370 - (i % 3) * 40, y + 8), fill=(120, 120, 120))
    page.save(folder / "sample-page.png")
    (folder / "sample-results.csv").write_text(
        "task,model_a,model_b,model_c\n"
        "Planning,62,48,55\n"
        "Persuasion,71,52,58\n"
        "Deception,66,77,41\n"
        "Sabotage,45,53,60\n",
        encoding="utf-8",
    )
    (folder / "sample-models.csv").write_text(
        "task,luna,claude,gemini\n"
        "Planning,62,48,55\n"
        "Persuasion,71,52,58\n"
        "Deception,66,77,41\n"
        "Sabotage,45,53,60\n",
        encoding="utf-8",
    )


def build(out: Path, slides: list[dict[str, Any]] | None = None):
    """Build the gallery deck into `out` (a .pptx path); returns (pptx, [(slide id, n slides)])."""
    from . import declare, frame

    slides = SLIDES if slides is None else slides
    work = out.parent
    sample_assets(work)
    prs, base = frame.new_deck()
    order, counts = [], []
    for sl in slides:
        made = declare.render_slide(prs, base, sl, src=work)
        order += made
        counts.append((sl["id"], len(made)))
    frame.finish(prs, order)
    prs.save(str(out))
    return out, counts
