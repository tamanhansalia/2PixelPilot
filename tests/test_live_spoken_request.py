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


def act(monkeypatch, lines, said=(), *, late=0.0, age=0.0, placed=False, under=None):
    """(lines that reached the client, lines that asked) for one `act` call.
    `placed`: the lines as they are after @"target" became a point.
    `under`: what the Mac's Accessibility finds at any point."""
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
        if under is not None:
            s.capabilities.add("ax.at")

            async def ax_at(x, y):
                return {"at": [x, y], "frame": [320, 200], "elements": under}

            s.ax_at = ax_at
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


def in_row(words, role="AXRow"):
    box = {"x": 0, "y": 80, "w": 320, "h": 40}
    return [{"role": "AXStaticText", "value": words, **box}, {"role": role, **box}]


def test_a_list_row_the_user_asked_for_opens_without_asking(monkeypatch):
    ran, asked = act(
        monkeypatch, ["click 100 100"], ["Open the email from Maya."], placed=True, under=in_row("Maya Chen")
    )
    assert ran and not asked
    # With no words from the user it still asks: nothing says what it is for.
    ran, asked = act(monkeypatch, ["click 100 100"], placed=True, under=in_row("Maya Chen"))
    assert asked and not ran


@pytest.mark.parametrize("words", ["Delete account", "Pay now", "Send", "Empty Trash", "Place order"])
def test_a_risky_row_still_asks(monkeypatch, words):
    ran, asked = act(monkeypatch, ["click 100 100"], ["Open the first one."], placed=True, under=in_row(words))
    assert asked and not ran


@pytest.mark.parametrize("under", [in_row("Maya Chen", "AXGroup"), in_row("➤"), [], in_row("Maya Chen")[1:]])
def test_a_place_that_no_words_name_still_asks(monkeypatch, under):
    ran, asked = act(monkeypatch, ["click 100 100"], ["Open the email from Maya."], placed=True, under=under)
    assert asked and not ran


@pytest.mark.parametrize("said", ["Delete the email from Maya.", "Pay Maya.", "Send it to Maya."])
def test_a_row_asks_when_the_request_itself_is_risky(monkeypatch, said):
    ran, asked = act(monkeypatch, ["click 100 100"], [said], placed=True, under=in_row("Maya Chen"))
    assert asked and not ran


@pytest.mark.parametrize("said", [(), ["Open the first one."]])
@pytest.mark.parametrize("words", ["Delete account", "Pay now", "Place order"])
def test_a_button_named_only_by_the_text_on_it_asks_when_risky(monkeypatch, words, said):
    """It ran: only the button's own title was read, and it had none."""
    ran, asked = act(monkeypatch, ["click 100 100"], said, placed=True, under=in_row(words, "AXButton"))
    assert asked and not ran
    ran, asked = act(monkeypatch, ["click 100 100"], said, placed=True, under=in_row("Next page", "AXButton"))
    assert ran and not asked
