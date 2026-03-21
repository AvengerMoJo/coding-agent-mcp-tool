"""
Tests whether an OpenCode session can be rejoined after:
  1. send_message is cancelled mid-flight (client disconnects)
  2. respond_to_permission is called on the dangling permission
  3. A NEW send_message is sent to the same session

If this works, the HITL model is simple:
  - permission detected → cancel send_task → save session_id + perm_id → waiting_for_input
  - user approves → respond_to_permission → send new message to same session → continues

Run:
  cd submodules/coding-agent-mcp-tool
  python3 -m pytest tests/test_session_rejoin.py -s -v
"""

from __future__ import annotations

import asyncio
import os
import sys
import time

import pytest

SERVER_ID = os.getenv("SERVER_ID", "git@github.com:bedrockmojo/KingSum2E.git")
WRITE_PATH = "/tmp/session_rejoin_test.txt"


@pytest.fixture
def backend():
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../src"))
    from coding_agent_mcp.backends import BackendRegistry
    from coding_agent_mcp.config.loader import load_config

    cfg = load_config()
    reg = BackendRegistry()
    reg.reload(cfg.servers, cfg.default_server)
    return reg.get(SERVER_ID)


@pytest.mark.asyncio
async def test_session_rejoin(backend):
    """
    Q1: After cancelling send_task + calling respond_to_permission,
        does get_messages show the completed action?

    Q2: Can we send a new message to the same session and get a response?
    """
    # ── Create session ────────────────────────────────────────────────────
    session = await backend.create_session()
    session_id = session.get("id") or session.get("sessionID")
    assert session_id
    print(f"\nSession: {session_id}")

    if os.path.exists(WRITE_PATH):
        os.remove(WRITE_PATH)

    # ── Fire send_message as background task ──────────────────────────────
    send_task = asyncio.create_task(
        backend.send_message(session_id, f'Write "rejoin test" to {WRITE_PATH}')
    )
    print("send_message task started")

    # ── Wait for permission ───────────────────────────────────────────────
    perm = None
    start = time.time()
    deadline = start + 60
    while time.time() < deadline:
        if send_task.done():
            break
        perms = await backend.list_permissions(session_id)
        if perms:
            perm = perms[0]
            print(f"Permission at +{round(time.time()-start, 2)}s: {perm.get('id')}")
            break
        await asyncio.sleep(3)

    if perm is None:
        send_task.cancel()
        pytest.fail("No permission detected within 60s")

    # ── CANCEL send_task (simulate client disconnect) ─────────────────────
    print("Cancelling send_task (simulating client disconnect)...")
    send_task.cancel()
    try:
        await send_task
    except (asyncio.CancelledError, Exception):
        pass
    print("send_task cancelled")

    await asyncio.sleep(2)  # let OpenCode notice the disconnect

    # ── Respond to permission ─────────────────────────────────────────────
    perm_id = perm.get("requestID") or perm.get("id")
    perm_dir = perm.get("directory", "")
    print(f"Calling respond_to_permission({perm_id})...")
    try:
        await backend.respond_to_permission(session_id, perm_id, "once", directory=perm_dir)
        print("respond_to_permission: OK")
    except Exception as e:
        pytest.fail(f"respond_to_permission failed: {e}")

    await asyncio.sleep(5)  # give OpenCode time to process

    # ── Q1: Check get_messages ────────────────────────────────────────────
    msgs = await backend.get_messages(session_id)
    print(f"\nQ1 — get_messages after respond_to_permission:")
    print(f"  Message count: {len(msgs)}")
    tool_completed = False
    for m in msgs:
        role = m.get("info", {}).get("role") or m.get("role", "?")
        for p in m.get("parts", []):
            if p.get("type") == "text" and p.get("text"):
                print(f"  [{role}] {p['text'][:100]}")
            if p.get("state", {}).get("status") == "completed":
                tool_completed = True
                print(f"  [{role}] tool COMPLETED: {str(p.get('state',{}).get('input',''))[:80]}")

    file_exists = os.path.exists(WRITE_PATH)
    print(f"  File exists: {file_exists}")
    if file_exists:
        print(f"  File content: {open(WRITE_PATH).read()!r}")

    print(f"\nQ1 result — tool completed in messages: {tool_completed}, file written: {file_exists}")

    # ── Q2: Send a new message to the same session ────────────────────────
    print(f"\nQ2 — Sending new message to same session...")
    try:
        result = await backend.send_message(session_id, "What did you just do? Summarise in one sentence.")
        print(f"New send_message returned: {list(result) if result else None}")

        new_msgs = await backend.get_messages(session_id)
        print(f"Message count after new send: {len(new_msgs)}")
        for m in new_msgs[-2:]:
            role = m.get("info", {}).get("role") or m.get("role", "?")
            for p in m.get("parts", []):
                if p.get("type") == "text" and p.get("text"):
                    print(f"  [{role}] {p['text'][:120]}")

        q2_ok = True
        print("Q2 result — new message to session: OK")
    except Exception as e:
        q2_ok = False
        print(f"Q2 result — new message FAILED: {e}")

    # ── Summary ───────────────────────────────────────────────────────────
    print(f"\n{'='*60}")
    print(f"Q1 action completed after cancel+respond: {tool_completed or file_exists}")
    print(f"Q2 session rejoin (new message) works:    {q2_ok}")
    print('='*60)

    assert tool_completed or file_exists, "Q1 failed: action did not complete after respond_to_permission"
    assert q2_ok, "Q2 failed: could not send new message to session after rejoin"
