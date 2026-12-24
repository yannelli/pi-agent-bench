"""One measured Pi RPC session: a fresh home and project, a tier of extensions and one suite."""

import json
import os
import signal
import subprocess
import tempfile
from pathlib import Path
from time import monotonic, perf_counter_ns, sleep

from .catalog import Build
from .provider import provider
from .suites import Suite, Task, offered, project, verify

TIMEOUT_S = 30
TICK_MS = 1000 / os.sysconf("SC_CLK_TCK")


class Timeout(Exception):
    pass


def alarm(*_):
    raise Timeout("Pi RPC did not answer in time")


def line(obj: dict) -> bytes:
    return (json.dumps(obj, separators=(",", ":")) + "\n").encode()


def configure(root: Path, build: Build | None, names: tuple[str, ...], api: str, url: str) -> dict:
    agent = root / "agent"
    agent.mkdir()
    packages = []
    if names:
        pkg = root / "pkg"
        pkg.mkdir()
        native = [{"command": str(build.command(n)), "args": [n]} for n in names]
        (pkg / "package.json").write_bytes(line({"name": "bench", "pi": {"native": native}}))
        packages.append(str(pkg))
    # A 200k window matches current frontier models; deferred's auto threshold depends on it.
    model = {"id": "bench-model", "contextWindow": 200000, "maxTokens": 32000}
    providers = {"bench": {"baseUrl": url, "api": api, "apiKey": "bench-key", "models": [model]}}
    (agent / "models.json").write_bytes(line({"providers": providers}))
    settings = {"packages": packages, "defaultProvider": "bench", "defaultModel": "bench-model"}
    (agent / "settings.json").write_bytes(line(settings))
    return {"HOME": str(root), "PI_CODING_AGENT_DIR": str(agent), "PATH": "/usr/bin:/bin", "TMPDIR": str(root),
            "PI_OFFLINE": "1", "PI_SKIP_VERSION_CHECK": "1", "LANG": "C"}


def cpu_ms(pid: int) -> float:
    """CPU time of all threads of `pid`, from schedstat in nanoseconds."""
    total = 0
    for stat in Path(f"/proc/{pid}/task").glob("*/schedstat"):
        try:
            total += int(stat.read_text().split()[0])
        except FileNotFoundError:
            continue
    return total / 1e6


def reaped_ms(pid: int) -> float:
    """CPU of children that `pid` has waited for, such as git or shell commands, in clock ticks."""
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[13]) + int(fields[14])) * TICK_MS


def children(pid: int, build: Build | None, names: tuple[str, ...]) -> dict[str, list[int]]:
    found: dict[str, list[int]] = {}
    for task in Path(f"/proc/{pid}/task").glob("*/children"):
        for child in map(int, task.read_text().split()):
            try:
                argv = [part.decode() for part in Path(f"/proc/{child}/cmdline").read_bytes().split(b"\0")]
            except FileNotFoundError:
                continue
            if build and len(argv) >= 2 and argv[1] in names and Path(argv[0]) == build.command(argv[1]):
                found.setdefault(argv[1], []).append(child)
    return found


def extensions(pid: int, build: Build | None, names: tuple[str, ...]) -> dict[str, int]:
    """One live process per extension of the tier. Pi can still be reaping probes when it answers."""
    deadline = monotonic() + 3
    while True:
        found = children(pid, build, names)
        if sorted(found) == sorted(names) and all(len(pids) == 1 for pids in found.values()):
            return {name: pids[0] for name, pids in found.items()}
        if monotonic() > deadline:
            raise RuntimeError(f"live extensions {found}, expected one each of {sorted(names)}")
        sleep(0.05)


def usage(pid: int, workers: dict[str, int]) -> dict:
    return {"host_ms": cpu_ms(pid), "extensions_ms": {name: cpu_ms(p) for name, p in workers.items()},
            "reaped_ms": sum(reaped_ms(p) for p in workers.values())}


def spent(before: dict, after: dict) -> dict:
    ext = {name: round(after["extensions_ms"][name] - ms, 3) for name, ms in before["extensions_ms"].items()}
    return {"host_ms": round(after["host_ms"] - before["host_ms"], 3), "extensions_ms": ext,
            "reaped_ms": round(after["reaped_ms"] - before["reaped_ms"], 3)}


def send(proc: subprocess.Popen, **command) -> None:
    proc.stdin.write(line(command))
    proc.stdin.flush()


def receive(proc: subprocess.Popen) -> dict:
    data = proc.stdout.readline()
    if not data:
        raise RuntimeError(f"Pi closed RPC (exit {proc.poll()})")
    event = json.loads(data)
    if event["type"] == "response" and not event["success"]:
        raise RuntimeError(f"Pi rejected a command: {event}")
    return event


def prompt(proc: subprocess.Popen, task: Task, requests: list, work: Path) -> dict:
    events = []
    offset = len(requests)
    first = None
    signal.alarm(TIMEOUT_S)
    start = perf_counter_ns()
    send(proc, type="prompt", id=task.name, message=task.prompt)
    while True:
        event = receive(proc)
        events.append(event)
        if first is None and event.get("assistantMessageEvent", {}).get("type") in ("text_delta", "toolcall_start"):
            first = perf_counter_ns()
        if event["type"] == "agent_settled":
            break
    end = perf_counter_ns()
    signal.alarm(0)
    if first is None or not any(e["type"] == "response" and e.get("id") == task.name for e in events):
        raise RuntimeError(f"{task.name}: no stream output or no RPC response")
    verify(task, requests[offset:], events, work)
    return {"ms": round((end - start) / 1e6, 3), "first_ms": round((first - start) / 1e6, 3),
            "requests": len(requests) - offset, "tools": len(task.calls)}


def run(pi: Path, build: Build | None, names: tuple[str, ...], suite: Suite, api: str) -> dict:
    """Startup, then every prompt of the suite in one RPC session, with CPU per process."""
    signal.signal(signal.SIGALRM, alarm)
    with tempfile.TemporaryDirectory(prefix="pi-agent-bench-") as tmp, provider(api, suite) as (url, requests):
        root = Path(tmp)
        env = configure(root, build, names, api, url)
        work = project(root)
        log = (root / "stderr.log").open("wb")
        start = perf_counter_ns()
        proc = subprocess.Popen([pi, "--mode", "rpc", "--no-session"], cwd=work, env=env, start_new_session=True,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log)
        try:
            signal.alarm(TIMEOUT_S)
            send(proc, type="get_state", id="ready")
            event = receive(proc)
            while event.get("id") != "ready":
                event = receive(proc)
            startup = (perf_counter_ns() - start) / 1e6
            signal.alarm(0)
            if event["data"]["model"]["api"] != api:
                raise RuntimeError(f"Pi selected {event['data']['model']['api']}, expected {api}")
            workers = extensions(proc.pid, build, names)
            before = usage(proc.pid, workers)
            turns = {task.name: prompt(proc, task, requests, work) for task in suite.tasks}
            after = usage(proc.pid, extensions(proc.pid, build, names))
            missing = [name for task in suite.tasks for call in task.calls
                       if call.name not in offered(requests[0])]
            if missing:
                raise RuntimeError(f"tools not offered at the start: {sorted(set(missing))}")
            proc.stdin.close()
            proc.communicate(timeout=10)
            if proc.returncode:
                raise RuntimeError(f"Pi exited {proc.returncode}: {(root / 'stderr.log').read_text()[-2000:]}")
        except BaseException as exc:
            signal.alarm(0)
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.communicate(timeout=5)
            exc.add_note(f"Pi stderr: {(root / 'stderr.log').read_text(errors='replace')[-1500:]}")
            raise
        finally:
            log.close()
    return {"startup_ms": round(startup, 3), "total_ms": round(sum(t["ms"] for t in turns.values()), 3),
            "turns": turns, "cpu": spent(before, after)}
