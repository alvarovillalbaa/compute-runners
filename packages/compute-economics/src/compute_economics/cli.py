"""Estimate explicit workloads without provider, planner, or Lab dependencies."""
import argparse
import json
import math
import sys

from . import estimate_from_spec, format_estimate


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON object keys must be unique")
        result[key] = value
    return result


def _finite_number(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError("JSON numbers must be finite")
    if value == 0.0 and any(digit in "123456789" for digit in token.lower().partition("e")[0]):
        raise ValueError("JSON number underflows to zero")
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(prog="compute-economics")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("estimate-cost").add_argument("spec")
    args = parser.parse_args(argv)
    try:
        with open(args.spec, encoding="utf-8") as handle:
            spec = json.load(handle, object_pairs_hook=_unique_object,
                             parse_float=_finite_number, parse_constant=_finite_number)
        print(format_estimate(estimate_from_spec(spec)))
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
