"""A fake model server for tests only. It speaks the chat-completions protocol with tools in memory, so the
chat's real request (tools, tool results, context) is built, sent and read back without any network.

The running app never imports this file.
"""
import json
from typing import Any

import httpx

from app import toolmodel

KEY = "sk-test-SECRETSECRETSECRET1234"


def call(name: str, **args: Any) -> dict[str, Any]:
    """One scripted answer: the model calls this tool."""
    return {"calls": [(name, args)]}


def calls(*pairs: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    return {"calls": list(pairs)}


def fail(status: int, message: str = "scripted failure", **headers: str) -> dict[str, Any]:
    """One scripted answer: an HTTP error with the provider's own message and headers."""
    return {"status": status, "message": message, "headers": headers}


def text(words: str) -> dict[str, Any]:
    """One scripted answer: the model writes this and calls nothing."""
    return {"text": words}


class FakeModelServer:
    """Answers each request with the next scripted step. A step may be a dict (see call/text), an HTTP status
    (an error), or a function of the request body that returns either."""

    def __init__(self, *script: Any) -> None:
        self.script = list(script)
        self.requests: list[dict[str, Any]] = []
        self.headers: list[dict[str, str]] = []
        self.gets: list[str] = []  # paths of GET requests (key and credit information), answered from `account`
        self.account: dict[str, Any] | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            self.gets.append(request.url.path)
            if self.account is None:
                return httpx.Response(404, json={"error": {"code": 404, "message": "not found"}})
            return httpx.Response(200, json={"data": self.account})
        body = json.loads(request.content)
        self.requests.append(body)
        self.headers.append(dict(request.headers))
        step = self.script.pop(0) if self.script else text("I am not sure what you mean.")
        if callable(step):
            step = step(body)
        if isinstance(step, int):
            return httpx.Response(step, json={"error": {"code": step, "message": "scripted failure"}})
        if "status" in step:  # {"status": 402, "message": "...", "headers": {...}}: an error with its own wording
            return httpx.Response(
                step["status"], headers=step.get("headers") or {},
                json={"error": {"code": step["status"], "message": step.get("message", "scripted failure")}},
            )
        message: dict[str, Any] = {"role": "assistant", "content": step.get("text")}
        if step.get("calls"):
            message["tool_calls"] = [
                {"id": f"call_{len(self.requests)}_{i}", "type": "function",
                 "function": {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args)}}
                for i, (name, args) in enumerate(step["calls"])
            ]
        return httpx.Response(200, json={
            "id": "gen-test", "object": "chat.completion",
            "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if step.get("calls") else "stop"}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
        })

    def provider(self, name: str = "openrouter", model: str = "test/model") -> Any:
        """What the kit's provider factory returns in a test: the app's own client, wired to this server."""
        async def no_sleep(seconds: float) -> None:
            return None

        return toolmodel.ChatCompletionsTools(
            name, "OpenRouter", "https://openrouter.test/api/v1", model, KEY,
            client=httpx.AsyncClient(transport=httpx.MockTransport(self.handler)), sleep=no_sleep,
        )

    # ---- what the tests look at ----

    def sent(self) -> str:
        """Everything the app has sent to the model, as one text."""
        return json.dumps(self.requests, ensure_ascii=False)

    def tool_results(self) -> list[dict[str, Any]]:
        return [m for body in self.requests for m in body["messages"] if m.get("role") == "tool"]
