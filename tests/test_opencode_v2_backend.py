"""OpenCode v2 backend against a mocked server (httpx.MockTransport)."""
import json

import httpx
import pytest

from coding_agent_mcp.backends import BACKEND_CLASSES
from coding_agent_mcp.backends.opencode_v2 import OpenCodeV2Backend, OpenCodeV2Error

SID = "ses_1"


def make(handler):
    b = OpenCodeV2Backend("srv", "http://x", "pw")
    b._client = httpx.AsyncClient(base_url="http://x", transport=httpx.MockTransport(handler))
    return b


def assistant(text="pong", finish="stop", created=2000, **extra):
    return {"id": "msg_a", "type": "assistant", "time": {"created": created}, "finish": finish,
            "model": {"id": "m", "providerID": "p"}, "content": [{"type": "text", "text": text}], **extra}


class Server:
    """Records calls; behaves like a v2 server that runs the prompt synchronously."""
    def __init__(self, messages, running=False):
        self.calls, self.messages, self.running = [], messages, running

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append((req.method, req.url.path, json.loads(req.content) if req.content else None))
        path = req.url.path
        if path == "/api/session/active":
            return httpx.Response(200, json={"data": {SID: {"type": "running"}} if self.running else {}})
        if path.endswith("/prompt"):
            return httpx.Response(200, json={"data": {"id": "msg_u", "time": {"created": 1000}, "type": "user"}})
        if path.endswith("/wait") or path.endswith("/model"):
            return httpx.Response(204)
        if path.endswith("/message"):
            return httpx.Response(200, json={"data": self.messages, "cursor": {}})
        if path.endswith("/permission"):
            return httpx.Response(200, json={"data": [{"id": "per_1", "sessionID": SID, "action": "external_directory",
                                                       "resources": ["/etc/*"], "metadata": {}}]})
        if "/permission/" in path and path.endswith("/reply"):
            return httpx.Response(204)
        raise AssertionError(f"unexpected call {req.method} {path}")


def test_registered_as_opencode_v2():
    assert BACKEND_CLASSES["opencode_v2"] is OpenCodeV2Backend


@pytest.mark.asyncio
async def test_send_message_returns_text_and_sets_model():
    s = Server([assistant("hello")])
    out = await make(s).send_message(SID, "hi", model={"providerID": "p", "modelID": "m"})
    assert out == {"parts": [{"type": "text", "text": "hello"}]}
    paths = [(m, p) for m, p, _ in s.calls]
    assert ("POST", f"/api/session/{SID}/model") in paths and ("POST", f"/api/session/{SID}/prompt") in paths
    assert [b for m, p, b in s.calls if p.endswith("/model")][0] == {"model": {"id": "m", "providerID": "p"}}


@pytest.mark.asyncio
async def test_running_turn_is_awaited_not_requeued():
    s = Server([assistant("late", created=500)], running=True)
    out = await make(s).send_message(SID, "hi")
    assert out["parts"][0]["text"] == "late"
    assert not any(p.endswith("/prompt") for _, p, _ in s.calls)


@pytest.mark.asyncio
async def test_failed_turn_raises_with_server_message():
    msgs = [{"id": "i", "type": "idle", "time": {"created": 3000}, "outcome": "failed"},
            assistant("", finish="error", error={"type": "provider.invalid-request", "message": "bad model"})]
    with pytest.raises(OpenCodeV2Error, match="bad model"):
        await make(Server(msgs)).send_message(SID, "hi")


@pytest.mark.asyncio
async def test_empty_answer_raises():
    with pytest.raises(OpenCodeV2Error, match="without any text"):
        await make(Server([assistant("  ")])).send_message(SID, "hi")


@pytest.mark.asyncio
async def test_unknown_send_option_raises():
    with pytest.raises(OpenCodeV2Error, match="unsupported"):
        await make(Server([])).send_message(SID, "hi", temperature=1)


@pytest.mark.asyncio
async def test_permissions_mapped_for_executor():
    s = Server([])
    perms = await make(s).list_permissions(SID)
    assert perms[0]["requestID"] == "per_1" and perms[0]["title"] == "external_directory"
    assert perms[0]["patterns"] == ["/etc/*"]
    await make(s).respond_to_permission(SID, "per_1", "once")
    assert s.calls[-1] == ("POST", f"/api/session/{SID}/permission/per_1/reply", {"decision": "once"})
    with pytest.raises(ValueError):
        await make(s).respond_to_permission(SID, "per_1", "maybe")


@pytest.mark.asyncio
async def test_unimplemented_paths_fail_explicitly():
    b = make(Server([]))
    with pytest.raises(NotImplementedError):
        await b.reply_to_question("q", "a")
    with pytest.raises(NotImplementedError):
        await b.subscribe_permissions(SID)
