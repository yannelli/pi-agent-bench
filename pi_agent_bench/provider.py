"""A loopback provider that streams one suite's scripted replies. No credentials and no added delay."""

import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Iterator

from .suites import Call, Suite, stored_id

APIS = {"openai-completions": "/v1/chat/completions", "anthropic-messages": "/v1/messages"}
Reply = str | tuple[Call, ...]


def pieces(value: str) -> Iterator[str]:
    """Twelve-character deltas, so a reply arrives as many stream events, as from a real model."""
    for start in range(0, len(value), 12):
        yield value[start:start + 12]


def chunk(delta: dict, finish: str | None = None) -> dict:
    return {"id": "bench", "object": "chat.completion.chunk", "created": 0, "model": "bench-model",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


def openai(reply: Reply) -> Iterator[dict]:
    yield chunk({"role": "assistant"})
    if isinstance(reply, str):
        for delta in pieces(reply):
            yield chunk({"content": delta})
        yield chunk({}, "stop")
    else:
        for index, call in enumerate(reply):
            yield chunk({"tool_calls": [{"index": index, "id": call.id, "type": "function",
                                         "function": {"name": call.name, "arguments": ""}}]})
            for delta in pieces(json.dumps(call.args)):
                yield chunk({"tool_calls": [{"index": index, "function": {"arguments": delta}}]})
        yield chunk({}, "tool_calls")
    yield {**chunk({}), "choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}}


def anthropic(reply: Reply) -> Iterator[dict]:
    yield {"type": "message_start", "message": {"id": "bench", "type": "message", "role": "assistant",
                                               "model": "bench-model", "content": [],
                                               "usage": {"input_tokens": 100, "output_tokens": 0}}}
    for i, item in enumerate([reply] if isinstance(reply, str) else reply):
        if isinstance(item, str):
            block = {"type": "text", "text": ""}
            deltas = ({"type": "text_delta", "text": s} for s in pieces(item))
        else:
            block = {"type": "tool_use", "id": item.id, "name": item.name, "input": {}}
            deltas = ({"type": "input_json_delta", "partial_json": s} for s in pieces(json.dumps(item.args)))
        yield {"type": "content_block_start", "index": i, "content_block": block}
        for delta in deltas:
            yield {"type": "content_block_delta", "index": i, "delta": delta}
        yield {"type": "content_block_stop", "index": i}
    reason = "end_turn" if isinstance(reply, str) else "tool_use"
    yield {"type": "message_delta", "delta": {"stop_reason": reason}, "usage": {"output_tokens": 10}}
    yield {"type": "message_stop"}


def stream(api: str, reply: Reply) -> bytes:
    if api == "openai-completions":
        return ("".join(f"data: {json.dumps(part)}\n\n" for part in openai(reply)) + "data: [DONE]\n\n").encode()
    return "".join(f"event: {part['type']}\ndata: {json.dumps(part)}\n\n" for part in anthropic(reply)).encode()


@contextmanager
def provider(api: str, suite: Suite) -> Iterator[tuple[str, list]]:
    """Yields the base URL and the list that collects each request body. Raises unless all replies were served."""
    replies = [stream(api, reply) for task in suite.tasks for reply in (*task.steps, task.answer)]
    requests: list[dict] = []
    errors: list[Exception] = []

    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, *args):
            pass

        def do_POST(self):
            try:
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                if self.path != APIS[api] or not body["stream"] or body["model"] != "bench-model":
                    raise ValueError(f"unexpected request to {self.path}")
                data = replies[len(requests)]
                if b"$RESULT" in data:
                    data = data.replace(b"$RESULT", stored_id(body["messages"]).encode())
                requests.append(body)
            except (KeyError, ValueError, TypeError, IndexError) as exc:
                errors.append(exc)
                self.send_error(400, "Unexpected replay request")
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        suffix = "/v1" if api == "openai-completions" else ""
        try:
            yield f"http://127.0.0.1:{server.server_port}{suffix}", requests
        finally:
            server.shutdown()
            thread.join()
        if errors:
            raise RuntimeError(f"invalid {api} request {len(requests) + 1}") from errors[0]
        if len(requests) != len(replies):
            raise RuntimeError(f"served {len(requests)} of {len(replies)} replies")
