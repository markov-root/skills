"""Shared CLI boundary for the bundled contract validators."""

import argparse
import json
import sys
from pathlib import Path


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def contract_parser(description, *inputs):
    parser = argparse.ArgumentParser(description=description)
    for name in inputs:
        parser.add_argument(name, type=Path)
    parser.add_argument("--json", action="store_true")
    return parser


def render_contract(name, result, as_json, summarize):
    if as_json:
        print(json.dumps(result, indent=2))
    elif result["ok"]:
        print(f"{name}: ok · {summarize(result)}")
    else:
        for error in result["errors"]:
            print(f"{name}: {error}", file=sys.stderr)
    return 0 if result["ok"] else 1


def run_contract(name, description, argv, validate, summarize):
    args = contract_parser(description, "fixture").parse_args(argv)
    try:
        result = validate(load_json(args.fixture))
    except (OSError, TypeError, ValueError) as error:
        result = {"ok": False, "errors": [f"validation error: {error}"]}
    return render_contract(name, result, args.json, summarize)
