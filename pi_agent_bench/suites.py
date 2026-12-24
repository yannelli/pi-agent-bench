"""Fixed conversations and the outcome checks every measured session must pass."""

import re
from dataclasses import dataclass
from pathlib import Path

SOURCE = "printf '%s' \"$1\" | tr 'a-z' 'A-Z'\n"
FIXED = SOURCE.replace("'a-z' 'A-Z'", "'A-Z' 'a-z'")
CHECK = """actual=$(sh normalize.sh Pi)
if [ "$actual" != pi ]; then
    echo "expected pi, got $actual"
    exit 1
fi
echo 'PASS normalize'
"""
LOG = "".join(f"\x1b[32mPASS\x1b[0m case={i:04} module=parser\n" for i in range(1, 1001))
NOTES = "normalize.sh lowercases its input. check.sh passes.\n"


@dataclass(frozen=True)
class Call:
    id: str
    name: str
    args: dict
    expected: str
    error: bool = False


@dataclass(frozen=True)
class Task:
    name: str
    prompt: str
    steps: tuple[tuple[Call, ...], ...]
    answer: str

    @property
    def calls(self) -> tuple[Call, ...]:
        return tuple(call for step in self.steps for call in step)


@dataclass(frozen=True)
class Suite:
    id: str
    tasks: tuple[Task, ...]
    # Extensions whose tools the conversation calls. Built-in tools need none.
    requires: tuple[str, ...] = ()


CORE = Suite("core-v1", (
    Task("chat", "How would you investigate a shell test failure? Don't run anything yet.", (),
         "First I would read the test and the script together. Then I would reproduce the failure, "
         "compare the expected and actual output, and rerun the test after a small fix."),
    Task("diagnose", "Check normalize.sh and check.sh together, then reproduce the failure.", (
        (Call("source", "read", {"path": "normalize.sh"}, "tr 'a-z' 'A-Z'"),
         Call("test", "read", {"path": "check.sh"}, "actual=$(sh normalize.sh Pi)")),
        (Call("fail", "bash", {"command": "sh check.sh"}, "expected pi, got PI", error=True),),
    ), "The test expects pi. The script converts Pi to uppercase instead of lowercase."),
    Task("fix", "Fix the script and rerun the failing test.", (
        (Call("patch", "edit", {"path": "normalize.sh", "oldText": "tr 'a-z' 'A-Z'",
                               "newText": "tr 'A-Z' 'a-z'"}, "normalize.sh"),),
        (Call("pass", "bash", {"command": "sh check.sh"}, "PASS normalize"),),
    ), "The script now lowercases its input and the test passes."),
    Task("log", "Run cat build.log. Did the parser cases pass?", (
        (Call("log", "bash", {"command": "cat build.log"}, "case=0001"),),
    ), "Yes. The log shows the parser cases passing."),
    Task("notes", "Write a one-line summary to NOTES.md and read it back.", (
        (Call("write", "write", {"path": "NOTES.md", "content": NOTES}, "NOTES.md"),),
        (Call("readback", "read", {"path": "NOTES.md"}, NOTES.strip()),),
    ), "NOTES.md now records the fix."),
    Task("followup", "Summarize what changed in one sentence.", (),
         "normalize.sh now converts input to lowercase, so check.sh passes."),
))

FEATURES = Suite("features-v1", (
    Task("plan", "Track the fix and log review as two todos. Start the first and show the list.", (
        (Call("create", "todo", {"action": "create", "tasks": [
            {"subject": "Fix case conversion"}, {"subject": "Review build log"}]}, "Created #2"),),
        (Call("start", "todo", {"action": "update", "id": 1, "status": "in_progress"}, "in_progress"),),
        (Call("list", "todo", {"action": "list"}, "[in_progress] #1 Fix case conversion"),),
    ), "Fix case conversion is in progress. Review build log is pending."),
    Task("search", "Run cat build.log and find case 0850 in the full output. Which module passed?", (
        (Call("log", "bash", {"command": "cat build.log"}, "case=0001"),),
        (Call("find", "tool_result_get", {"result_id": "$RESULT", "mode": "search",
                                          "pattern": "case=0850", "context_chars": 32},
              "PASS case=0850 module=parser"),),
    ), "The parser module passed case 0850."),
    Task("finish", "Mark the first todo as completed.", (
        (Call("done", "todo", {"action": "update", "id": 1, "status": "completed"}, "completed"),),
    ), "Fix case conversion is completed."),
    Task("followup", "What is still pending? Check the task list again.", (
        (Call("again", "todo", {"action": "list"}, "[pending] #2 Review build log"),),
    ), "Only the build log review is still pending."),
), requires=("todo", "tool-results"))

SUITES = {suite.id.split("-")[0]: suite for suite in (CORE, FEATURES)}


def project(root: Path) -> Path:
    work = root / "work"
    work.mkdir()
    for name, content in [("normalize.sh", SOURCE), ("check.sh", CHECK), ("build.log", LOG)]:
        (work / name).write_text(content)
    return work


def text(content: str | list) -> str:
    if isinstance(content, str):
        return content
    return "".join(block.get("text", "") for block in content)


def results(messages: list) -> dict[str, str]:
    """Tool results of the latest group only, keyed by call id, in either API's shape."""
    if messages[-1]["role"] == "user":
        return {b["tool_use_id"]: text(b["content"]) for b in messages[-1]["content"]
                if isinstance(b, dict) and b.get("type") == "tool_result"}
    group = {}
    for msg in reversed(messages):
        if msg["role"] != "tool":
            break
        group[msg["tool_call_id"]] = text(msg["content"])
    return group


def stored_id(messages: list) -> str:
    match = re.search(r'with result_id "(tr-[0-9a-f]+)"', results(messages).get("log", ""))
    if not match:
        raise ValueError("the bash result has no stored result_id")
    return match[1]


def offered(request: dict) -> set[str]:
    return {tool.get("function", tool)["name"] for tool in request.get("tools", [])}


def verify(task: Task, requests: list, events: list, work: Path) -> None:
    """Fails unless every call ran, returned its expected result to the model and the turn finished."""
    if len(requests) != len(task.steps) + 1:
        raise ValueError(f"{task.name}: {len(requests)} provider requests, expected {len(task.steps) + 1}")
    first = requests[0]["messages"][-1]
    if first["role"] != "user" or task.prompt not in text(first["content"]):
        raise ValueError(f"{task.name}: the first request lacks the prompt")
    ends = {e["toolCallId"]: e for e in events if e["type"] == "tool_execution_end"}
    if sorted(ends) != sorted(call.id for call in task.calls):
        raise ValueError(f"{task.name}: tool executions {sorted(ends)}")
    for i, step in enumerate(task.steps):
        received = results(requests[i + 1]["messages"])
        if set(received) != {call.id for call in step}:
            raise ValueError(f"{task.name}: request {i + 2} carries results for {sorted(received)}")
        for call in step:
            end = ends[call.id]
            if call.name not in offered(requests[i]):
                raise ValueError(f"{task.name}: {call.name} was not offered to the model")
            if end["toolName"] != call.name or end["isError"] != call.error or call.expected not in received[call.id]:
                raise ValueError(f"{task.name}: {call.id} returned {received[call.id][:240]!r}")
    if task.name == "fix" and (work / "normalize.sh").read_text() != FIXED:
        raise ValueError("fix: the edit did not land")
    if task.name == "notes" and (work / "NOTES.md").read_text() != NOTES:
        raise ValueError("notes: NOTES.md differs")
    if task.name == "search":
        shown = results(requests[1]["messages"])["log"]
        if "\x1b" in shown or "case=0850" in shown or len(shown) > 8000:
            raise ValueError("search: the model saw the raw log instead of a stored summary")
    answers = [e["message"] for e in events if e["type"] == "message_end" and e["message"]["role"] == "assistant"]
    if len(answers) != len(requests) or answers[-1]["stopReason"] != "stop" or text(answers[-1]["content"]) != task.answer:
        raise ValueError(f"{task.name}: incomplete answer {str(answers[-1:])[:300]}")
    if events[-1]["type"] != "agent_settled" or events[-1]["aborted"]:
        raise ValueError(f"{task.name}: the run did not settle cleanly")
