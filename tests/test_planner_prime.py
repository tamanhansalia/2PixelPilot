"""The planner's Codex turn is opened while the user is still asking: they
began to talk, or opened the request field. It gets the instructions only,
makes its first tool call and waits there; the request's first step is the
answer to that call. A stand-in Codex and a fake session, no network."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from pixelpilot.brain.loop import planner_prompt
from pixelpilot.config import Config, load_config
from pixelpilot.providers import chatgpt
from pixelpilot.server import session as sessions
from pixelpilot.server.session import Session
from test_chatgpt_provider import FRAME, on, run_steps, step, tool_call
from test_scroll_context import event
from test_scroll_context import session as local_session


def session():
    """The app's session over the WebSocket: its planner keeps a turn open."""
    s = local_session()
    s.local = False
    return s


def starts(t):
    return [m for m in t.sent if m.get("method") in ("thread/start", "turn/start")]


def test_a_turn_opened_ahead_is_the_requests_first_step():
    async def codex(t, msg):
        if msg.get("method") == "turn/start":
            await t.from_codex.put(on("T1", "thread/tokenUsage/updated", tokenUsage={"last": {"inputTokens": 7000}}))
            await t.from_codex.put(tool_call(7, ["wait 1"], "c0"))
        elif msg.get("id") == 7 and "result" in msg:
            await t.from_codex.put(tool_call(8, ["press cmd+t"], "c1"))

    async def consume(p):
        assert await p.prime("SYSTEM PROMPT") is True
        live = p.connection.live
        assert live is not None and live.call["id"] == 7 and p.connection.primed is live
        assert not [m for m in t_sent(p) if m.get("id") == 7]  # the call waits: nothing answered yet
        first = await step(p)
        assert p.connection.unused == 0 and p.connection.primed is None
        p.connection.close()
        await asyncio.sleep(0.05)
        return first

    def t_sent(p):
        return p.connection.client.t.sent

    first, t = run_steps(codex, consume)
    # The line of the priming call is dropped, never passed on as a command.
    assert first == "press cmd+t\n"
    opened = starts(t)
    assert [m["method"] for m in opened] == ["thread/start", "turn/start"]  # one thread, one turn for both
    assert opened[0]["params"]["baseInstructions"] == chatgpt.KEEP_PREAMBLE + "SYSTEM PROMPT"
    # Nothing of the screen and none of the user's words in the turn opened ahead.
    assert opened[1]["params"]["input"] == [{"type": "text", "text": chatgpt.PRIME_TEXT, "text_elements": []}]
    answer = next(m for m in t.sent if m.get("id") == 7 and "result" in m)["result"]
    assert answer["success"] is True
    assert answer["contentItems"][0]["text"] == chatgpt.KEEP_NOTE + "Task: open a new Safari tab"
    assert answer["contentItems"][1] == {"type": "inputImage", "imageUrl": FRAME.data_url()}


def test_a_request_that_comes_first_goes_its_own_way():
    """The request arrives while the turn opened ahead has not reached its
    call: the step starts its own thread as always, and the late turn is
    stopped instead of replacing the task's."""
    late = asyncio.Event

    async def consume(p):
        nonlocal late
        late = asyncio.Event()
        priming = asyncio.create_task(p.prime("SYSTEM PROMPT"))
        while not any(m.get("method") == "turn/start" for m in p.connection.client.t.sent if True):
            await asyncio.sleep(0.01)
        first = await step(p)
        mine = p.connection.live
        assert mine is not None and mine.thread_id == "T2"
        late.set()
        assert await priming is False
        await asyncio.sleep(0.05)
        assert p.connection.live is mine and p.connection.primed is None
        return first

    async def codex(t, msg):
        if msg.get("method") == "turn/start" and msg["params"]["threadId"] == "T2":
            await t.from_codex.put(tool_call(9, ["press cmd+t"], "c9", "T2"))
            await late.wait()
            await t.from_codex.put(tool_call(7, ["wait 1"], "c0", "T1"))

    async def patient(p):
        # The stand-in Codex needs a client before `prime` can be awaited on it.
        await p._client()
        return await consume(p)

    first, t = run_steps(codex, patient)
    assert first == "press cmd+t\n"
    assert [m["params"]["threadId"] for m in t.sent if m.get("method") == "turn/interrupt"] == ["T1"]
    closed = [m["result"]["success"] for m in t.sent if m.get("id") == 7 and "result" in m]
    assert closed == [False]  # its call is closed, with no screen and no request in it


def test_nothing_is_opened_ahead_of_an_open_turn_and_an_unused_one_is_counted():
    async def codex(t, msg):
        if msg.get("method") == "turn/start":
            n = int(msg["params"]["threadId"][1:])
            await t.from_codex.put(tool_call(10 + n, [f"wait {n}"], f"c{n}", f"T{n}"))

    async def consume(p):
        conn = p.connection
        assert await p.prime("SYSTEM PROMPT") is True
        assert await p.prime("SYSTEM PROMPT") is False  # one waits already
        assert len(starts(conn.client.t)) == 2
        conn.expire(conn.live)  # nobody asked within KEEP_IDLE_S
        assert conn.live is None and conn.unused == 1
        assert await p.prime("SYSTEM PROMPT") is True
        out = await step(p, system="OTHER PROMPT")  # other instructions: the primed turn cannot be used
        assert conn.unused == 2
        assert await p.prime("OTHER PROMPT") is False  # the step's own turn is open now
        p.keep_turn = False
        conn.close()
        assert await p.prime("SYSTEM PROMPT") is False  # a thread per step: nothing to keep open
        await asyncio.sleep(0.05)
        return out

    out, t = run_steps(codex, consume)
    assert out == "wait 3\n"
    assert [m["params"]["threadId"] for m in t.sent if m.get("method") == "turn/interrupt"] == ["T1", "T2", "T3"]


@pytest.mark.parametrize(
    "event_",
    [
        on("T1", "turn/completed", turn={"id": "U1", "status": "completed"}),
        on("T1", "error", error={"message": "boom"}, willRetry=False),
        on("T1", "item/started", item={"type": "commandExecution", "id": "x"}),
        {"id": 99, "method": "item/commandExecution/requestApproval", "params": {"threadId": "T1"}},
        tool_call(7, ["wait 1"], "c0")
        | {"params": {"threadId": "T1", "callId": "c0", "tool": "shell", "arguments": {}}},
    ],
)
def test_a_turn_that_does_anything_but_its_call_is_not_kept(event_):
    async def codex(t, msg):
        if msg.get("method") == "turn/start":
            await t.from_codex.put(event_)

    async def consume(p):
        ok = await p.prime("SYSTEM PROMPT")
        await asyncio.sleep(0.05)
        return ok, p.connection.live, p.connection.priming

    (ok, live, priming), t = run_steps(codex, consume)
    assert ok is False and live is None and priming is False


def test_a_turn_that_never_reaches_its_call_is_dropped(monkeypatch):
    monkeypatch.setattr(chatgpt, "PRIME_BUDGET_S", 0.05)

    async def codex(t, msg):
        pass

    async def consume(p):
        ok = await p.prime("SYSTEM PROMPT")
        await asyncio.sleep(0.05)
        return ok, p.connection.live

    (ok, live), t = run_steps(codex, consume)
    assert ok is False and live is None
    assert [m["params"]["threadId"] for m in t.sent if m.get("method") == "turn/interrupt"] == ["T1"]


# --- the session: when a turn is opened ahead


def primed(monkeypatch):
    calls = AsyncMock()
    monkeypatch.setattr(Session, "_prime", calls)
    return calls


async def settle(s):
    if s.priming is not None:
        await s.priming


def test_opening_the_request_field_or_talking_opens_the_turn(monkeypatch):
    calls = primed(monkeypatch)
    monkeypatch.setattr(Session, "start_warming", lambda self: None)

    async def run():
        s = session()
        await event(s, "input.text.start")
        await settle(s)
        assert calls.await_count == 1
        # Push to talk: the first audio of a request.
        s.media(sessions.HEADER.pack(2, 1.0, 1) + b"\x00\x00" * 240)
        await settle(s)
        assert calls.await_count == 2
        s.media(sessions.HEADER.pack(2, 1.1, 2) + b"\x00\x00" * 240)  # more of the same recording
        await settle(s)
        assert calls.await_count == 2

    asyncio.run(run())


def test_the_turn_is_opened_only_where_a_task_would_keep_one(monkeypatch):
    calls = primed(monkeypatch)

    async def run():
        def fresh(**cfg):
            s = session()
            for k, v in cfg.items():
                setattr(s.cfg, k, v)
            return s

        for change in (
            dict(mode="guide"),
            dict(mode="dry-run"),
            dict(owner=False),
            dict(local=True),
            dict(target_app="Notes"),
            dict(closing=True),
        ):
            s = session()
            for k, v in change.items():
                setattr(s, k, v)
            s.prime_planner()
            assert s.priming is None, change
        for setting in (dict(codex_prime=False), dict(codex_keep_turn=False), dict(provider="openai:gpt-6-luna")):
            s = fresh(**setting)
            s.prime_planner()
            assert s.priming is None, setting
        # Never while a task runs or acts.
        s = session()
        s.acting = True
        s.prime_planner()
        assert s.priming is None
        s.acting = False
        s.prime_planner()
        await settle(s)
        assert calls.await_count == 1

    asyncio.run(run())


def test_turns_nobody_used_hold_the_next_one_back(monkeypatch):
    calls = primed(monkeypatch)
    now = [1000.0]
    monkeypatch.setattr(sessions.time, "monotonic", lambda: now[0])

    async def run():
        s = session()
        s.codex_connection = conn = chatgpt.CodexConnection(None, None)

        async def ask():
            before = calls.await_count
            s.prime_planner()
            await settle(s)
            return calls.await_count - before

        assert await ask() == 1
        conn.live = object()  # the primed turn waits
        assert await ask() == 0
        conn.live, conn.unused = None, 1  # it expired: the room talked, nobody asked
        now[0] += sessions.PRIME_PAUSE_S - 1
        assert await ask() == 0
        now[0] += 1
        assert await ask() == 1
        conn.unused = 2
        now[0] += sessions.PRIME_PAUSE_S * 2 - 1
        assert await ask() == 0
        now[0] += 1
        assert await ask() == 1
        conn.unused = 30  # never longer than the maximum
        now[0] += sessions.PRIME_PAUSE_MAX_S
        assert await ask() == 1
        conn.unused = 0  # a request used one: at once again
        assert await ask() == 1

    asyncio.run(run())


def test_the_turn_gets_the_prompt_the_task_will_use(monkeypatch):
    got = []

    class Planner(chatgpt.ChatGPTProvider):
        async def prime(self, system):
            got.append(system)
            return True

    monkeypatch.setattr(Session, "planner", lambda self, spec: Planner("gpt-6.1-terra"))

    async def run():
        s = session()
        s.capabilities = {"draw", "ax.query"}
        s.prime_planner()
        await settle(s)
        b = s.brain(planning=True)
        assert got == [planner_prompt(b.space, b.cfg, pointer=b.pointer is not None, elements=False)]
        assert s.memory not in got[0]  # the user's memory is a hint of the request, never of this

    asyncio.run(run())


def test_the_setting(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert Config().codex_prime is True
    assert load_config(overrides={"codex_prime": False}).codex_prime is False
