"""
Live integration test: OpenCode permission flow.

Answers three questions:
  Q1. Does send_message stay blocked (hold connection) while waiting for permission?
  Q2. After respond_to_permission, does the blocked send_message return the result?
  Q3. Does SSE reliably fire permission.asked?

Run manually (requires a live OpenCode server):
  cd submodules/coding-agent-mcp-tool
  python -m pytest tests/test_permission_flow.py -s -v

Set SERVER_ID env var to target a specific server, otherwise uses default.
"""

from __future__ import annotations

import asyncio
import os
import time

import pytest

SERVER_ID = os.getenv("SERVER_ID", "git@github.com:bedrockmojo/KingSum2E.git")
# Write target — must be outside the OpenCode sandbox to trigger a permission request
WRITE_PATH = "/tmp/permission_flow_test.txt"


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
async def test_permission_flow(backend):
    """
    Full permission lifecycle test:
      1. Create session
      2. Start SSE listener (background task)
      3. Fire send_message (background task — we don't await it yet)
      4. Wait up to 60s for a permission.asked event (SSE or polling)
      5. Record whether send_message is still blocked at that point (Q1 + Q3)
      6. Call respond_to_permission("once")
      7. Wait for send_message to complete (Q2)
      8. Check the result
    """
    # ── 1. Create session ─────────────────────────────────────────────────
    session = await backend.create_session()
    session_id = session.get("id") or session.get("sessionID")
    assert session_id, f"No session ID in {session}"
    print(f"\nSession: {session_id}")

    # ── 2. Start SSE listener ─────────────────────────────────────────────
    sse_permission: asyncio.Future = asyncio.get_event_loop().create_future()

    async def _sse_listener():
        try:
            async for event in backend.subscribe_permissions(session_id):
                print(f"SSE event received: {event.get('type')} id={event.get('id') or event.get('requestID')}")
                if not sse_permission.done():
                    sse_permission.set_result(event)
                return
        except Exception as e:
            print(f"SSE listener error: {e}")
            if not sse_permission.done():
                sse_permission.set_exception(e)

    sse_task = asyncio.create_task(_sse_listener())
    print("SSE listener started")

    # ── 3. Fire send_message in background ───────────────────────────────
    instruction = f'Write the text "permission flow test" to the file {WRITE_PATH}'
    send_result: dict | None = None
    send_error: Exception | None = None
    send_completed_at: float | None = None

    async def _send():
        nonlocal send_result, send_error, send_completed_at
        try:
            print("send_message: firing...")
            send_result = await backend.send_message(session_id, instruction)
            send_completed_at = time.time()
            print(f"send_message: returned (result keys: {list(send_result) if send_result else None})")
        except Exception as e:
            send_completed_at = time.time()
            send_error = e
            print(f"send_message: error — {e}")

    send_task = asyncio.create_task(_send())
    send_fired_at = time.time()
    print("send_message task started")

    # ── 4. Wait for permission (SSE or polling fallback) ──────────────────
    perm: dict | None = None
    perm_detected_at: float | None = None
    perm_source: str | None = None

    deadline = time.time() + 90
    while time.time() < deadline:
        # Check SSE future
        if sse_permission.done() and not sse_permission.cancelled():
            try:
                perm = sse_permission.result()
                perm_detected_at = time.time()
                perm_source = "SSE"
                break
            except Exception:
                pass

        # Polling fallback
        try:
            perms = await backend.list_permissions(session_id)
            if perms:
                perm = perms[0]
                perm_detected_at = time.time()
                perm_source = "polling"
                break
        except Exception as e:
            print(f"list_permissions error: {e}")

        await asyncio.sleep(3)

    if perm is None:
        sse_task.cancel()
        send_task.cancel()
        pytest.fail("No permission detected within 90s")

    perm_id = perm.get("requestID") or perm.get("id")
    perm_dir = perm.get("directory", "")
    elapsed_to_perm = round(perm_detected_at - send_fired_at, 2)

    print(f"\n{'='*60}")
    print(f"Permission detected via: {perm_source}")
    print(f"Permission ID:           {perm_id}")
    print(f"Time to detect:          {elapsed_to_perm}s after send_message fired")

    # Q1: Is send_message still blocked?
    q1_blocked = not send_task.done()
    print(f"\nQ1 — send_message still blocked at permission time: {q1_blocked}")

    # Q3: Did SSE fire?
    q3_sse = perm_source == "SSE"
    print(f"Q3 — permission detected via SSE: {q3_sse}")
    if not q3_sse:
        print("     (SSE did not fire; polling fallback caught it)")

    # ── 6. Respond to permission ──────────────────────────────────────────
    print(f"\nResponding to permission {perm_id} with 'once'...")
    respond_at = time.time()
    try:
        await backend.respond_to_permission(session_id, perm_id, "once", directory=perm_dir)
        print("respond_to_permission: OK")
    except Exception as e:
        sse_task.cancel()
        send_task.cancel()
        pytest.fail(f"respond_to_permission failed: {e}")

    # ── 7. Wait for send_message to complete ─────────────────────────────
    try:
        await asyncio.wait_for(send_task, timeout=60)
    except asyncio.TimeoutError:
        send_task.cancel()

    # Q2: Did send_message complete after respond_to_permission?
    if send_completed_at is not None:
        elapsed_after_respond = round(send_completed_at - respond_at, 2)
        q2_returned = send_error is None
        print(f"\nQ2 — send_message returned after respond_to_permission: {q2_returned}")
        print(f"     Time from respond to send_message return: {elapsed_after_respond}s")
        if send_error:
            print(f"     (send_message errored: {send_error})")
        if send_result:
            print(f"     send_message result keys: {list(send_result)}")
    else:
        print("\nQ2 — send_message did NOT return within 60s after respond_to_permission")

    # ── 8. Check session messages ─────────────────────────────────────────
    msgs = await backend.get_messages(session_id)
    print(f"\nFinal message count: {len(msgs)}")
    for m in msgs:
        role = m.get("info", {}).get("role") or m.get("role", "?")
        for p in m.get("parts", []):
            if p.get("type") == "text" and p.get("text"):
                print(f"  [{role}] {p['text'][:120]}")
            elif p.get("state"):
                st = p.get("state", {})
                print(f"  [{role}] tool state={st.get('status')} input={str(st.get('input',''))[:80]}")

    # Cleanup
    sse_task.cancel()
    with pytest.raises(Exception):
        await sse_task

    print(f"\n{'='*60}")
    print("SUMMARY")
    print(f"  Q1 send_message blocked during permission: {q1_blocked}")
    print(f"  Q2 send_message returned after approval:   {send_completed_at is not None}")
    print(f"  Q3 SSE fired permission.asked:             {q3_sse}")
    print('='*60)
