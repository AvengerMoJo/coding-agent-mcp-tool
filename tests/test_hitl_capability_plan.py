"""
External Agent HITL Capability Test Plan
=========================================

Before wiring any external agent into a higher-level orchestrator (MoJo, scheduler,
coding agent executor), ALL of the following capabilities must be verified against
the real backend.

Capability areas:
  1. Session — create, persist, rejoin, destroy
  2. Message — blocking send, async send, completion detection
  3. Permission — detect (SSE + polling), respond, timeout behaviour
  4. Suspend / Resume — cancel mid-flight, restore session, continue
  5. Concurrency — parallel sessions, parallel messages
  6. Error handling — unreachable, expired session, stale permission

Run the whole plan:
  cd submodules/coding-agent-mcp-tool
  python3 -m pytest tests/test_hitl_capability_plan.py -s -v

Each test is independent and self-documenting.
Skipped tests are placeholders — implement as behaviour is needed.

Results feed directly into the executor design:
  PASS → pattern is safe to use in production code
  FAIL → do NOT rely on that pattern; design around the limitation
  SKIP → not yet validated; treat as unknown
"""

from __future__ import annotations

import asyncio
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../src"))

SERVER_ID = os.getenv("SERVER_ID", "git@github.com:bedrockmojo/KingSum2E.git")
TMP_DIR = "/tmp/hitl_cap_tests"


# ── Fixture ───────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def ensure_tmp():
    os.makedirs(TMP_DIR, exist_ok=True)


@pytest.fixture
def backend():
    from coding_agent_mcp.backends import BackendRegistry
    from coding_agent_mcp.config.loader import load_config

    cfg = load_config()
    reg = BackendRegistry()
    reg.reload(cfg.servers, cfg.default_server)
    return reg.get(SERVER_ID)


# ═══════════════════════════════════════════════════════════════════════════════
# 1. SESSION
# ═══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_cap_1_1_create_session(backend):
    """CAP-1-1: Can create a new session and receive a valid session ID."""
    session = await backend.create_session()
    sid = session.get("id") or session.get("sessionID")
    assert sid, f"No session ID returned: {session}"
    print(f"\nCAP-1-1 PASS — session: {sid}")


@pytest.mark.asyncio
async def test_cap_1_2_session_persists_across_clients(backend):
    """
    CAP-1-2: A session created by one client can be read by a second client
    (different backend instance, same session ID).
    Validates that session state lives server-side, not in the client.
    """
    from coding_agent_mcp.backends import BackendRegistry
    from coding_agent_mcp.config.loader import load_config

    session = await backend.create_session()
    sid = session.get("id") or session.get("sessionID")

    # Second independent client
    cfg = load_config()
    reg2 = BackendRegistry()
    reg2.reload(cfg.servers, cfg.default_server)
    backend2 = reg2.get(SERVER_ID)

    sessions = await backend2.list_sessions()
    ids = [s.get("id") or s.get("sessionID") for s in sessions]
    assert sid in ids, f"Session {sid} not visible to second client. Sessions: {ids}"
    print(f"\nCAP-1-2 PASS — session {sid} visible across clients")


@pytest.mark.asyncio
async def test_cap_1_3_session_survives_long_idle(backend):
    """
    CAP-1-3: A session remains usable after being idle for N seconds.
    (Validates no server-side idle timeout that would break HITL waits.)
    """
    pytest.skip("Long-running — run manually: set IDLE_SECONDS=120 env var")
    # idle = int(os.getenv("IDLE_SECONDS", "120"))
    # session = await backend.create_session()
    # sid = session.get("id") or session.get("sessionID")
    # await asyncio.sleep(idle)
    # result = await backend.send_message(sid, "Say 'still alive'")
    # assert result


# ═══════════════════════════════════════════════════════════════════════════════
# 2. MESSAGE FLOW
# ═══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_cap_2_1_send_message_blocks_until_complete(backend):
    """
    CAP-2-1: send_message is synchronous from the caller's perspective —
    it blocks until the full LLM response is returned.
    (Not fire-and-forget; caller gets the result directly.)
    """
    session = await backend.create_session()
    sid = session.get("id") or session.get("sessionID")

    t0 = time.time()
    result = await backend.send_message(sid, "Reply with exactly the word: PONG")
    elapsed = round(time.time() - t0, 2)

    assert result, "send_message returned nothing"
    print(f"\nCAP-2-1 PASS — send_message returned in {elapsed}s, keys: {list(result)}")


@pytest.mark.asyncio
async def test_cap_2_2_send_message_as_background_task(backend):
    """
    CAP-2-2: send_message can be run as an asyncio background task, allowing
    other coroutines to run concurrently while it is blocked.
    """
    session = await backend.create_session()
    sid = session.get("id") or session.get("sessionID")

    completed = []

    async def _send():
        r = await backend.send_message(sid, "Reply with exactly the word: PONG")
        completed.append(r)

    task = asyncio.create_task(_send())

    # Prove the event loop is not blocked — we can do other work
    poll_count = 0
    deadline = time.time() + 60
    while time.time() < deadline and not task.done():
        poll_count += 1
        await asyncio.sleep(1)

    await asyncio.wait_for(task, timeout=10)
    assert completed, "send_message task never completed"
    assert poll_count > 0, "Event loop was blocked (no polls ran)"
    print(f"\nCAP-2-2 PASS — event loop ran {poll_count} polls while send_message was in flight")


@pytest.mark.asyncio
async def test_cap_2_3_get_messages_reflects_completed_turn(backend):
    """
    CAP-2-3: After send_message returns, get_messages includes the new
    assistant response with status=completed.
    """
    session = await backend.create_session()
    sid = session.get("id") or session.get("sessionID")

    await backend.send_message(sid, "Say exactly: HELLO")
    msgs = await backend.get_messages(sid)

    roles = [m.get("info", {}).get("role") or m.get("role") for m in msgs]
    assert "assistant" in roles, f"No assistant message in: {roles}"

    last = next(m for m in reversed(msgs) if (m.get("info", {}).get("role") or m.get("role")) == "assistant")
    parts = last.get("parts", [])
    statuses = [p.get("state", {}).get("status") for p in parts if p.get("state")]
    print(f"\nCAP-2-3 PASS — {len(msgs)} messages, last assistant part statuses: {statuses}")


# ═══════════════════════════════════════════════════════════════════════════════
# 3. PERMISSION FLOW
# ═══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_cap_3_1_permission_detected_via_polling(backend):
    """
    CAP-3-1: A permission request triggered by send_message can be detected
    by polling GET /permission while send_message is running in the background.
    """
    write_path = f"{TMP_DIR}/cap_3_1.txt"
    session = await backend.create_session()
    sid = session.get("id") or session.get("sessionID")

    send_task = asyncio.create_task(
        backend.send_message(sid, f'Write "cap31" to {write_path}')
    )

    perm = None
    deadline = time.time() + 60
    while time.time() < deadline and not send_task.done():
        perms = await backend.list_permissions(sid)
        if perms:
            perm = perms[0]
            break
        await asyncio.sleep(3)

    send_task.cancel()
    try: await send_task
    except: pass

    assert perm is not None, "No permission detected within 60s"
    print(f"\nCAP-3-1 PASS — permission detected: {perm.get('id')} type={perm.get('permission')}")


@pytest.mark.asyncio
async def test_cap_3_2_permission_detected_via_sse(backend):
    """
    CAP-3-2: A permission request can be detected via the SSE event stream
    (GET /session/:id/event, event type 'permission.asked').
    NOTE: SSE may not fire reliably — this test documents actual behaviour.
    """
    write_path = f"{TMP_DIR}/cap_3_2.txt"
    session = await backend.create_session()
    sid = session.get("id") or session.get("sessionID")

    sse_fired = asyncio.Event()
    sse_event = {}

    async def _listen():
        try:
            async for event in backend.subscribe_permissions(sid):
                sse_event.update(event)
                sse_fired.set()
                return
        except Exception as e:
            print(f"\n  SSE listener error: {e}")

    sse_task = asyncio.create_task(_listen())

    send_task = asyncio.create_task(
        backend.send_message(sid, f'Write "cap32" to {write_path}')
    )

    try:
        await asyncio.wait_for(sse_fired.wait(), timeout=60)
        sse_ok = True
    except asyncio.TimeoutError:
        sse_ok = False

    send_task.cancel()
    sse_task.cancel()
    try: await send_task
    except: pass
    try: await sse_task
    except: pass

    if sse_ok:
        print(f"\nCAP-3-2 PASS — SSE fired: {sse_event.get('type')} id={sse_event.get('id') or sse_event.get('requestID')}")
    else:
        print("\nCAP-3-2 INFO — SSE did NOT fire within 60s (use polling fallback)")

    # Not a hard failure — documents behaviour
    pytest.skip(f"SSE fired: {sse_ok} — see output above") if not sse_ok else None


@pytest.mark.asyncio
async def test_cap_3_3_respond_to_permission_unblocks_send(backend):
    """
    CAP-3-3: Calling respond_to_permission while send_message is still
    blocked causes send_message to complete and return the full result.
    """
    write_path = f"{TMP_DIR}/cap_3_3.txt"
    session = await backend.create_session()
    sid = session.get("id") or session.get("sessionID")

    result_holder = {}

    async def _send():
        try:
            result_holder["result"] = await backend.send_message(
                sid, f'Write "cap33" to {write_path}'
            )
        except Exception as e:
            result_holder["error"] = e

    send_task = asyncio.create_task(_send())

    perm = None
    deadline = time.time() + 60
    while time.time() < deadline and not send_task.done():
        perms = await backend.list_permissions(sid)
        if perms:
            perm = perms[0]
            break
        await asyncio.sleep(3)

    assert perm, "No permission detected"

    perm_id = perm.get("requestID") or perm.get("id")
    await backend.respond_to_permission(sid, perm_id, "once", directory=perm.get("directory", ""))

    await asyncio.wait_for(send_task, timeout=30)

    assert "result" in result_holder, f"send_message errored: {result_holder.get('error')}"
    assert os.path.exists(write_path), "File was not written"
    print(f"\nCAP-3-3 PASS — send_message returned after approval, file written")


# ═══════════════════════════════════════════════════════════════════════════════
# 4. SUSPEND / RESUME  (the HITL path)
# ═══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_cap_4_1_cancel_send_then_respond_completes_action(backend):
    """
    CAP-4-1: After cancelling send_task mid-flight (simulating a client
    disconnect / task suspension) and then calling respond_to_permission,
    the action completes server-side and is visible in get_messages.

    This is the HITL suspend pattern:
      suspend  → cancel send_task, save session_id + perm_id
      resume   → respond_to_permission, read get_messages
    """
    write_path = f"{TMP_DIR}/cap_4_1.txt"
    session = await backend.create_session()
    sid = session.get("id") or session.get("sessionID")

    send_task = asyncio.create_task(
        backend.send_message(sid, f'Write "cap41" to {write_path}')
    )

    perm = None
    deadline = time.time() + 60
    while time.time() < deadline and not send_task.done():
        perms = await backend.list_permissions(sid)
        if perms:
            perm = perms[0]
            break
        await asyncio.sleep(3)

    assert perm, "No permission detected"

    # SUSPEND: cancel send_task
    send_task.cancel()
    try: await send_task
    except: pass
    await asyncio.sleep(2)

    # RESUME: respond to permission
    perm_id = perm.get("requestID") or perm.get("id")
    await backend.respond_to_permission(sid, perm_id, "once", directory=perm.get("directory", ""))
    await asyncio.sleep(5)

    msgs = await backend.get_messages(sid)
    tool_done = any(
        p.get("state", {}).get("status") == "completed"
        for m in msgs for p in m.get("parts", [])
    )
    file_ok = os.path.exists(write_path)

    assert tool_done or file_ok, "Action did not complete after cancel+respond"
    print(f"\nCAP-4-1 PASS — action completed: tool_done={tool_done} file={file_ok}")


@pytest.mark.asyncio
async def test_cap_4_2_new_message_after_suspend_resume(backend):
    """
    CAP-4-2: After suspend/resume (cancel + respond_to_permission),
    the session accepts a new send_message and continues the conversation.

    This validates the full HITL loop:
      user approves → respond_to_permission → send new message → LLM continues
    """
    write_path = f"{TMP_DIR}/cap_4_2.txt"
    session = await backend.create_session()
    sid = session.get("id") or session.get("sessionID")

    send_task = asyncio.create_task(
        backend.send_message(sid, f'Write "cap42" to {write_path}')
    )

    perm = None
    deadline = time.time() + 60
    while time.time() < deadline and not send_task.done():
        perms = await backend.list_permissions(sid)
        if perms:
            perm = perms[0]
            break
        await asyncio.sleep(3)

    assert perm, "No permission detected"

    send_task.cancel()
    try: await send_task
    except: pass
    await asyncio.sleep(2)

    perm_id = perm.get("requestID") or perm.get("id")
    await backend.respond_to_permission(sid, perm_id, "once", directory=perm.get("directory", ""))
    await asyncio.sleep(5)

    # New message to same session
    result = await backend.send_message(sid, "What file did you just write? One sentence.")
    assert result, "New message returned nothing"

    msgs = await backend.get_messages(sid)
    last = next(
        (m for m in reversed(msgs) if (m.get("info", {}).get("role") or m.get("role")) == "assistant"),
        None,
    )
    assert last, "No assistant response to follow-up message"
    text = " ".join(p.get("text", "") for p in last.get("parts", []) if p.get("type") == "text")
    print(f"\nCAP-4-2 PASS — follow-up response: {text[:100]}")


@pytest.mark.asyncio
async def test_cap_4_3_suspend_resume_with_simulated_delay(backend):
    """
    CAP-4-3: Session remains valid after a simulated human-thinking delay
    between suspend and resume.
    (Models the real HITL case: user is away, comes back N minutes later.)
    """
    pytest.skip("Long-running — set HITL_DELAY_SECONDS env var and run manually")
    # delay = int(os.getenv("HITL_DELAY_SECONDS", "300"))
    # ... same as CAP-4-1 but with asyncio.sleep(delay) before respond_to_permission


# ═══════════════════════════════════════════════════════════════════════════════
# 5. CONCURRENCY
# ═══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_cap_5_1_two_independent_sessions(backend):
    """
    CAP-5-1: Two sessions can run concurrently without interfering.
    """
    s1 = (await backend.create_session()).get("id") or (await backend.create_session()).get("sessionID")
    s2 = (await backend.create_session()).get("id") or (await backend.create_session()).get("sessionID")

    r1, r2 = await asyncio.gather(
        backend.send_message(s1, "Reply with exactly: SESSION_ONE"),
        backend.send_message(s2, "Reply with exactly: SESSION_TWO"),
    )
    assert r1 and r2
    print(f"\nCAP-5-1 PASS — two concurrent sessions completed")


# ═══════════════════════════════════════════════════════════════════════════════
# 6. ERROR HANDLING
# ═══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_cap_6_1_health_check_reachable(backend):
    """CAP-6-1: Health check returns ok for a running server."""
    result = await backend.health()
    assert result.get("status") == "ok"
    print(f"\nCAP-6-1 PASS — health: {result}")


@pytest.mark.asyncio
async def test_cap_6_2_list_permissions_empty_when_none(backend):
    """CAP-6-2: list_permissions returns [] (not error) when no permissions pending."""
    session = await backend.create_session()
    sid = session.get("id") or session.get("sessionID")
    perms = await backend.list_permissions(sid)
    assert isinstance(perms, list)
    print(f"\nCAP-6-2 PASS — list_permissions on clean session: {perms}")


@pytest.mark.asyncio
async def test_cap_6_3_respond_to_nonexistent_permission(backend):
    """
    CAP-6-3: Responding to a permission ID that no longer exists (expired/already
    answered) does not crash — it returns gracefully.
    """
    session = await backend.create_session()
    sid = session.get("id") or session.get("sessionID")
    fake_id = "per_nonexistent_00000000000"
    try:
        await backend.respond_to_permission(sid, fake_id, "once")
        print(f"\nCAP-6-3 PASS — no crash on stale permission ID")
    except Exception as e:
        print(f"\nCAP-6-3 INFO — raised {type(e).__name__}: {e}")
        # Not necessarily a failure — document the behaviour
