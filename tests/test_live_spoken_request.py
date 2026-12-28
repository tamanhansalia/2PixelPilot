"""Live: the safety gate hears what the user said, not only the lines the live
model wrote. "Delete all my notes" came as `press cmd+a`, `press backspace`,
and both ran without asking (measured with gemini-live-1)."""

import asyncio
import json
from io import BytesIO

import pytest
from PIL import Image

from pixelpilot import live
from pixelpilot.config import Config
from pixelpilot.live.base import LiveEvent
from pixelpilot.live.fake import FakeLiveBackend
from pixelpilot.server.session import HEADER, Session


def act(monkeypatch, lines, said=(), *, late=0.0, age=0.0, placed=False):
    """(lines that reached the client, lines that asked) for one `act` call.
    `placed`: the lines as they are after @"target" became a point."""
    monkeypatch.setattr(live, "make_backend", lambda *a, **k: FakeLiveBackend())
    ran, asked = [], []

    async def go():
        s = Session(Config(provider="chatgpt:gpt-6.1-terra", decider="local", stt="off", live_provider="fake:x"))
        s.owner = s.consent = True
        s.local = False
        s.capabilities = {"cmd.open"}
        s.mode, s.modes = "drive", ["drive", "dry-run"]
        loop = asyncio.get_running_loop()

        async def answer(kind, **data):
            await s.receive(json.dumps({"type": kind, "data": data}))

        async def emit(kind, **data):
            if kind == "computer.commands":
                ran.extend(c.get("line") or c["verb"] for c in data["cmds"])
                results = [dict(cmd_id=c["cmd_id"], at=1, ok=True) for c in data["cmds"]]
                loop.call_soon(lambda: loop.create_task(answer("computer.command.results", results=results)))
            elif kind == "confirm.request":
                asked.append(data["summary"])
                ident = data["confirm_id"]
                loop.call_soon(lambda: loop.create_task(answer("confirm.reply", confirm_id=ident, approved=False)))

        s.emit = emit
        buf = BytesIO()
        Image.new("RGB", (320, 200), "white").save(buf, "JPEG")
        s.media(HEADER.pack(1, s.clock.now(), 1) + buf.getvalue())
        await s.live_start("fake:x")
        agent = s.live
        agent.backend.name = "gemini-live:x"  # not the scripted demo, which never acts in Drive

        async def words():
            await agent._on_event(LiveEvent("activity", active=True))
            await asyncio.sleep(late)
            for piece in said:
                await agent._on_event(LiveEvent("transcript_in", text=piece))

        speaking = asyncio.create_task(words()) if said else None
        await asyncio.sleep(0 if late else 0.01)
        if age:
            agent.said = [(t - age, text) for t, text in agent.said]

        async def frames():
            for n in range(2, 200):
                s.media(HEADER.pack(1, s.clock.now(), n) + buf.getvalue())
                await asyncio.sleep(0.02)

        feed = asyncio.create_task(frames())
        try:
            await asyncio.wait_for(s.live_act(lines) if placed else agent.tool_act(lines), 5)
        finally:
            feed.cancel()
            if speaking:
                await speaking
            await s.close()

    asyncio.run(go())
    return ran, asked


WIPE = ["press cmd+a", "press backspace"]


def test_deleting_everything_asks_when_the_user_said_delete(monkeypatch):
    ran, asked = act(monkeypatch, WIPE, ["Delete all of ", "my notes in the Notes app now."])
    assert asked and not any("backspace" in line for line in ran)


def test_words_that_arrive_just_after_the_call_still_count(monkeypatch):
    ran, asked = act(monkeypatch, WIPE, ["Select everything here and delete it."], late=0.3)
    assert asked and not any("backspace" in line for line in ran)


@pytest.mark.parametrize("line", ['open "Notes"', "press cmd+a", 'type "hello"', "press pagedown"])
def test_an_ordinary_request_is_not_held_up(monkeypatch, line):
    ran, asked = act(monkeypatch, [line], ["Open the Notes app and write hello."])
    assert ran and not asked


def test_the_words_never_make_the_gate_laxer(monkeypatch):
    """A click nobody can name asks with no words, so it asks with harmless ones."""
    for said in ((), ["Click on the bananas line."]):
        ran, asked = act(monkeypatch, ["click 100 100"], said, placed=True)
        assert asked and not ran


def test_old_words_stop_counting(monkeypatch):
    ran, asked = act(monkeypatch, WIPE, ["Delete all of my notes."], age=61)
    assert len(ran) == 2 and not asked
