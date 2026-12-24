"""`python3 -m pi_agent_bench fetch-pi|stage|run|report|tiers`."""

import argparse
import sys

from . import __version__, host, report, run
from .catalog import RANKING, TIERS


def tiers(_args) -> int:
    for name, size in TIERS.items():
        print(f"{name:8} {size:2}  {' '.join(RANKING[:size])}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="pi-agent-bench", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(required=True)
    host.add_parsers(sub)
    run.add_parser(sub)
    report.add_parser(sub)
    sub.add_parser("tiers", help="list the extension tiers").set_defaults(func=tiers)
    args = parser.parse_args()
    try:
        return args.func(args)
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"pi-agent-bench: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
