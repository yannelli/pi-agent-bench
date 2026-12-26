"""Extension tiers and the binary that serves each extension in a staged build."""

import json
from pathlib import Path

# Ranked by how widely mainstream coding agents ship the same feature built in. The first five
# are in Claude Code, Codex CLI, Gemini CLI and OpenCode (see docs/methodology.md). The rest
# follow by breadth, then catalog order. Tiers are prefixes, so each larger tier adds load.
RANKING = (
    "todo", "web-search", "subagents", "permissions", "hooks",
    "plan-mode", "background-tasks", "ask-user-question", "tool-results", "statusline",
    "compactor", "rewind", "deferred", "goal", "timers",
    "lens", "context-include", "claude-marketplace", "recap", "workflows",
    "ssh", "observational-memory", "typesafe", "iterm2", "compact-tui",
    "simple-goal", "ollama", "hybrid-router", "subscription-router", "chrome",
    "computer-use", "todo-tree", "daemon", "zentui",
)
TIERS = {"none": 0, "popular": 5, "10": 10, "15": 15, "all": len(RANKING)}
SOLO = "solo:"


def tier(name: str) -> tuple[str, ...]:
    """A tier by name, or `solo:<extension>` for one extension alone."""
    if name.startswith(SOLO) and name[len(SOLO):] in RANKING:
        return (name[len(SOLO):],)
    if name not in TIERS:
        raise ValueError(f"unknown tier {name!r}; choose from {', '.join(TIERS)}, solo or solo:<extension>")
    return RANKING[:TIERS[name]]


def expand(names: list[str]) -> list[str]:
    """`solo` stands for every extension alone, in ranking order."""
    out = []
    for name in names:
        out.extend(SOLO + ext for ext in RANKING) if name == "solo" else out.append(name)
    return out


class Build:
    """A directory with the extension binaries and the `marketplace.json` they were built from."""

    def __init__(self, path: Path):
        self.path = path.resolve(strict=True)
        catalog = json.loads((self.path / "marketplace.json").read_text())["extensions"]
        self.binaries = {entry["name"]: entry.get("binary", "pi-rust-ext") for entry in catalog}
        unranked = set(self.binaries) ^ set(RANKING)
        if unranked:
            raise ValueError(f"{self.path}: catalog and ranking differ on {sorted(unranked)}; update RANKING")
        missing = {name for name in set(self.binaries.values()) if not (self.path / name).is_file()}
        if missing:
            raise ValueError(f"{self.path}: missing {sorted(missing)}")

    def command(self, name: str) -> Path:
        return self.path / self.binaries[name]

    def files(self) -> list[Path]:
        return sorted(self.path / name for name in set(self.binaries.values()))
