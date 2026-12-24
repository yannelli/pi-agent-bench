"""Summarize `run` output. Each build is compared with the baseline by round, so pairs share conditions."""

import json
import math
import random
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median

Key = tuple[str, str, str]  # suite, api, tier
MIN_ROUNDS = 10


def p95(values: list[float]) -> float:
    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


def interval(before: list[float], after: list[float]) -> tuple[float, float]:
    """95% percentile bootstrap interval of the median paired difference (after - before)."""
    deltas = [a - b for b, a in zip(before, after, strict=True)]
    rng = random.Random(94)
    samples = sorted(median(rng.choices(deltas, k=len(deltas))) for _ in range(5000))
    return samples[125], samples[4874]


def verdict(low: float, high: float) -> str:
    return "slower" if low > 0 else "faster" if high < 0 else "~"


def load(lines) -> dict[Key, dict[str, list[dict]]]:
    """Rows grouped by suite, API and tier, then build, ordered by round. Rejects partial or mixed runs."""
    groups: dict[Key, dict[str, dict[int, dict]]] = defaultdict(lambda: defaultdict(dict))
    hosts, rounds, binaries = set(), set(), {}
    for line in lines:
        row = json.loads(line)
        hosts.add(row["host"])
        rounds.add(row["rounds"])
        if binaries.setdefault(row["build"], row["binaries"]) != row["binaries"]:
            raise ValueError(f"build {row['build']} changed binaries during the run")
        cell = groups[row["suite"], row["api"], row["tier"]][row["build"]]
        if row["round"] in cell:
            raise ValueError(f"duplicate round {row['round']} for {row['build']} in {row['suite']} {row['tier']}")
        cell[row["round"]] = row
    if not groups:
        raise ValueError("no rows")
    if len(hosts) != 1 or len(rounds) != 1:
        raise ValueError("rows come from different Pi hosts or round counts")
    n = rounds.pop()
    for key, builds in groups.items():
        for build, cell in builds.items():
            if sorted(cell) != list(range(n)):
                raise ValueError(f"incomplete run for {build} in {' '.join(key)}")
    return {key: {b: [cell[i] for i in range(n)] for b, cell in builds.items()} for key, builds in groups.items()}


def summary(groups: dict, baseline: str, out=sys.stdout) -> int:
    """Prints one table per suite and API. Returns the number of slower results against the baseline."""
    slower = 0
    order = {"none": 0, "popular": 1, "10": 2, "15": 3, "all": 4}
    for suite, api in sorted({(s, a) for s, a, _ in groups}):
        print(f"\n## {suite} · {api}\n", file=out)
        print("| Tier | Build | Startup ms | Startup change | Turns ms | Turns p95 | Turns change | Turns 95% CI ms | Result |",
              file=out)
        print("| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | --- |", file=out)
        tiers = sorted({t for s, a, t in groups if (s, a) == (suite, api)}, key=lambda t: (order.get(t, 5), t))
        for name in tiers:
            builds = groups[suite, api, name]
            base = builds.get(baseline)
            for build in sorted(builds, key=lambda b: (b != baseline, b)):
                rows = builds[build]
                total = [r["total_ms"] for r in rows]
                start = [r["startup_ms"] for r in rows]
                cells = ["", "", "", ""]
                if base and build != baseline:
                    before, boot = [r["total_ms"] for r in base], [r["startup_ms"] for r in base]
                    cells[0] = f"{median(start) / median(boot) - 1:+.2%}"
                    cells[1] = f"{median(total) / median(before) - 1:+.2%}"
                    if len(rows) >= MIN_ROUNDS:
                        low, high = interval(before, total)
                        startup = verdict(*interval(boot, start))
                        turn = verdict(low, high)
                        cells[2] = f"[{low:+.1f}, {high:+.1f}]"
                        cells[3] = f"turns {turn}, startup {startup}"
                        slower += (turn == "slower") + (startup == "slower")
                    else:
                        cells[3] = f"needs {MIN_ROUNDS} rounds"
                print(f"| {name} | {build} | {median(start):.1f} | {cells[0]} | {median(total):.1f} | {p95(total):.1f} "
                      f"| {cells[1]} | {cells[2]} | {cells[3]} |", file=out)
    return slower


def turns(groups: dict, baseline: str, out=sys.stdout) -> None:
    for (suite, api, name), builds in sorted(groups.items()):
        base = builds.get(baseline)
        print(f"\n### {suite} · {api} · {name}: median ms per prompt (first output)\n", file=out)
        tasks = list(next(iter(builds.values()))[0]["turns"])
        print("| Build | " + " | ".join(tasks) + " |", file=out)
        print("| --- |" + " ---: |" * len(tasks), file=out)
        for build in sorted(builds, key=lambda b: (b != baseline, b)):
            cells = []
            for task in tasks:
                ms = [r["turns"][task]["ms"] for r in builds[build]]
                first = median(r["turns"][task]["first_ms"] for r in builds[build])
                cell = f"{median(ms):.1f} ({first:.1f})"
                if base and build != baseline and len(ms) >= MIN_ROUNDS:
                    low, high = interval([r["turns"][task]["ms"] for r in base], ms)
                    cell += {"slower": " ▲", "faster": " ▼"}.get(verdict(low, high), "")
                cells.append(cell)
            print(f"| {build} | " + " | ".join(cells) + " |", file=out)


def cpu(groups: dict, out=sys.stdout) -> None:
    print("\n## CPU per session during prompts (median ms)\n", file=out)
    print("| Suite | API | Tier | Build | Pi | Extensions | Reaped children | Top extensions |", file=out)
    print("| --- | --- | --- | --- | ---: | ---: | ---: | --- |", file=out)
    for (suite, api, name), builds in sorted(groups.items()):
        for build, rows in sorted(builds.items()):
            exts = rows[0]["cpu"]["extensions_ms"]
            per = {e: median(r["cpu"]["extensions_ms"][e] for r in rows) for e in exts}
            top = ", ".join(f"{e} {ms:.1f}" for e, ms in sorted(per.items(), key=lambda kv: -kv[1])[:4])
            host = median(r["cpu"]["host_ms"] for r in rows)
            total = median(sum(r["cpu"]["extensions_ms"].values()) for r in rows)
            reaped = median(r["cpu"]["reaped_ms"] for r in rows)
            print(f"| {suite} | {api} | {name} | {build} | {host:.1f} | {total:.1f} | {reaped:.0f} | {top} |", file=out)


def main(args) -> int:
    with args.samples.open() as source:
        groups = load(source)
    n = len(next(iter(next(iter(groups.values())).values())))
    print(f"pi-agent-bench report: {n} measured rounds per case. Baseline build: {args.baseline}.")
    print("Turns = sum of prompt times from send to agent_settled. Result compares paired rounds: "
          "slower or faster when the 95% interval excludes zero, ~ otherwise.")
    slower = summary(groups, args.baseline)
    if args.detail:
        turns(groups, args.baseline)
    cpu(groups)
    if slower and args.fail_on_regression:
        print(f"\n{slower} slower result(s) against {args.baseline}.", file=sys.stderr)
        return 1
    return 0


def add_parser(sub) -> None:
    parser = sub.add_parser("report", help="summarize run output", description=__doc__)
    parser.add_argument("samples", type=Path, help="JSON lines from `run`")
    parser.add_argument("--baseline", required=True, help="build directory name to compare against")
    parser.add_argument("--detail", action="store_true", help="also print each prompt")
    parser.add_argument("--fail-on-regression", action="store_true", help="exit 1 when any build is slower")
    parser.set_defaults(func=main)
