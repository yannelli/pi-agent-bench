"""Run every suite, tier, API and build combination in seeded random order and print JSON lines."""

import hashlib
import json
import random
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .catalog import TIERS, Build, expand, tier
from .provider import APIS
from .session import Timeout, run
from .suites import SUITES, Suite


@dataclass(frozen=True)
class Case:
    suite: Suite
    tier: str
    api: str
    build: Build | None

    @property
    def label(self) -> str:
        return self.build.path.name if self.build else "none"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cases(builds: list[Build], tiers: list[str], suites: list[str], apis: list[str]) -> list[Case]:
    """The none tier runs once per suite and API: it has no extensions, so builds cannot differ."""
    out = []
    for key in suites:
        suite = SUITES[key]
        for name in tiers:
            if not set(suite.requires) <= set(tier(name)):
                continue
            for api in apis:
                out.extend([Case(suite, name, api, None)] if name == "none" else
                           [Case(suite, name, api, build) for build in builds])
    if not out:
        raise ValueError("no suite runs in the chosen tiers")
    return out


def main(args) -> int:
    check_platform()
    pi = Path(args.pi).resolve(strict=True)
    builds = [Build(Path(p)) for p in args.builds]
    args.tiers = expand(args.tiers)
    if not builds and set(args.tiers) != {"none"}:
        raise ValueError("tiers with extensions need at least one build directory")
    if args.rounds < 1 or args.warmup < 0:
        raise ValueError("need at least one measured round and no negative warmup")
    labels = [b.path.name for b in builds]
    if len(set(labels)) != len(labels) or "none" in labels:
        raise ValueError("build directories need distinct names other than 'none'")
    for name in args.tiers:
        tier(name)
    unknown = set(args.suites) - set(SUITES) | set(args.apis) - set(APIS)
    if unknown:
        raise ValueError(f"unknown suite or API: {sorted(unknown)}")
    plan = cases(builds, args.tiers, args.suites, args.apis)
    host = sha256(pi)
    hashes = {b.path: {f.name: sha256(f) for f in b.files()} for b in builds}
    rng = random.Random(args.seed)
    for i in range(-args.warmup, args.rounds):
        for case in rng.sample(plan, len(plan)):
            names = tier(case.tier)
            try:
                result = run(pi, case.build, names, case.suite, case.api)
            except (OSError, ValueError, RuntimeError, Timeout, subprocess.SubprocessError) as exc:
                notes = "".join(f"\n{note}" for note in getattr(exc, "__notes__", ()))
                raise RuntimeError(f"{case.suite.id} {case.tier} {case.api} {case.label} round {i}: {exc}{notes}") from exc
            if i < 0:
                continue
            row = {"bench": __version__, "suite": case.suite.id, "tier": case.tier, "extensions": len(names),
                   "api": case.api, "build": case.label, "path": str(case.build.path) if case.build else None,
                   "binaries": hashes[case.build.path] if case.build else {}, "host": host,
                   "round": i, "rounds": args.rounds, **result}
            print(json.dumps(row), flush=True)
    return 0


def add_parser(sub) -> None:
    parser = sub.add_parser("run", help="measure sessions and print JSON lines",
                            description=__doc__ + " Redirect stdout to a file for `report`.")
    parser.add_argument("builds", nargs="*", type=Path,
                        help="staged build directories (binaries and marketplace.json); none for the none tier")
    parser.add_argument("--pi", required=True, help="Pi executable; use the same one for every build")
    parser.add_argument("--tiers", type=lambda s: s.split(","), default=list(TIERS),
                        help=f"comma-separated, default {','.join(TIERS)}; solo runs each extension alone")
    parser.add_argument("--suites", type=lambda s: s.split(","), default=list(SUITES),
                        help=f"comma-separated, default {','.join(SUITES)}")
    parser.add_argument("--apis", type=lambda s: s.split(","), default=list(APIS),
                        help=f"comma-separated, default {','.join(APIS)}")
    parser.add_argument("--rounds", type=int, default=20, help="measured sessions per case (default 20)")
    parser.add_argument("--warmup", type=int, default=2, help="discarded rounds first (default 2)")
    parser.add_argument("--seed", type=int, default=94, help="order seed (default 94)")
    parser.set_defaults(func=main)


def check_platform() -> None:
    if not sys.platform.startswith("linux"):
        raise SystemExit("pi-agent-bench run needs Linux /proc for process and CPU accounting")
