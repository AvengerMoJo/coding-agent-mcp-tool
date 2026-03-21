"""
Validates the inline auto-approve pattern:

  1. send_message fires as a background task (non-blocking)
  2. Polling loop detects the permission via GET /permission
  3. respond_to_permission called inline — no pause, no HITL
  4. send_message unblocks and returns the full result
  5. Test asserts the result is complete and the file was written

This is the pattern we want to replicate in CodingAgentExecutor.

Run:
  cd submodules/coding-agent-mcp-tool
  python3 -m pytest tests/test_permission_inline_approve.py -s -v
"""

from __future__ import annotations

import asyncio
import os
import time

import pytest

SERVER_ID = os.getenv("SERVER_ID", "git@github.com:bedrockmojo/KingSum2E.git")
WRITE_PATH = "/tmp/inline_approve_test.txt"
WRITE_CONTENT = "inline auto-approve works"


@pytest.fixture
def backend():
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../src"))
    from coding_agent_mcp.backends import BackendRegistry
    from coding_agent_mcp.config.loader import load_config

    cfg = load_config()
    reg = BackendRegistry()
    reg.reload(cfg.servers, cfg.default_server)
    return reg.get(SERVER_ID)


@pytest.mark.asyncio
async def test_inline_auto_approve(backend):
    """
    Pattern: fire send_message in background → poll for permission →
    auto-approve inline → send_message returns full result.
    """
    # ── Setup ─────────────────────────────────────────────────────────────
    session = await backend.create_session()
    session_id = session.get("id") or session.get("sessionID")
    assert session_id, f"No session ID: {session}"
    print(f"\nSession: {session_id}")

    if os.path.exists(WRITE_PATH):
        os.remove(WRITE_PATH)

    # ── Fire send_message as background task ──────────────────────────────
    send_result: dict | None = None
    send_error: Exception | None = None

    async def _send():
        nonlocal send_result, send_error
        try:
            send_result = await backend.send_message(
                session_id,
                f'Write "{WRITE_CONTENT}" to {WRITE_PATH}',
            )
        except Exception as e:
            send_error = e
            print(f"send_message error: {e}")

    send_task = asyncio.create_task(_send())
    print("send_message task started (background)")

    # ── Poll for permission, auto-approve inline ──────────────────────────
    approved = False
    approve_time: float | None = None
    start = time.time()
    deadline = start + 90

    while time.time() < deadline:
        if send_task.done():
            break  # completed before any permission needed

        try:
            perms = await backend.list_permissions(session_id)
        except Exception as e:
            print(f"list_permissions error: {e}")
            await asyncio.sleep(3)
            continue

        if perms:
            perm = perms[0]
            perm_id = perm.get("requestID") or perm.get("id")
            perm_dir = perm.get("directory", "")
            elapsed = round(time.time() - start, 2)
            print(f"Permission detected at +{elapsed}s: id={perm_id} type={perm.get('permission')}")

            await backend.respond_to_permission(session_id, perm_id, "once", directory=perm_dir)
            approved = True
            approve_time = time.time()
            print("respond_to_permission: OK — waiting for send_message to complete...")
            break

        await asyncio.sleep(3)

    # ── Wait for send_message to finish ───────────────────────────────────
    try:
        await asyncio.wait_for(send_task, timeout=60)
    except asyncio.TimeoutError:
        send_task.cancel()
        pytest.fail("send_message did not complete within 60s after respond_to_permission")

    complete_time = time.time()

    # ── Assertions ────────────────────────────────────────────────────────
    assert send_error is None, f"send_message raised: {send_error}"
    assert send_result is not None, "send_message returned None"

    if approved and approve_time:
        print(f"send_message returned {round(complete_time - approve_time, 2)}s after approval")

    # Check messages
    msgs = await backend.get_messages(session_id)
    print(f"Message count: {len(msgs)}")
    last_text = None
    for m in msgs:
        role = m.get("info", {}).get("role") or m.get("role", "?")
        for p in m.get("parts", []):
            if p.get("type") == "text" and p.get("text"):
                print(f"  [{role}] {p['text'][:120]}")
                if role == "assistant":
                    last_text = p["text"]

    # File should exist
    assert os.path.exists(WRITE_PATH), f"{WRITE_PATH} was not created"
    content = open(WRITE_PATH).read()
    print(f"File content: {content!r}")
    assert WRITE_CONTENT in content, f"Expected {WRITE_CONTENT!r} in file, got {content!r}"

    print(f"\n✓ Inline auto-approve works — permission handled in {round(complete_time - start, 2)}s total")
