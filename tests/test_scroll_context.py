"""Scroll context tests with synthetic frames, no user input or model access."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from test_instant import ack, client, frame, page_moved, send, until

from pixelpilot import instant
from pixelpilot.commands import parse_line
from pixelpilot.config import Config
from pixelpilot.providers.fake import FakeProvider
from pixelpilot.server import scroll_context as sc
from pixelpilot.server.session import HEADER, Session

STATE = dict(frontmost_app="Safari", frontmost_bundle="com.apple.Safari", pointer=dict(x=20, y=20), held=[])
TASK = "Open that Interstellar video which is on the upper side."
TITLE = sc.fingerprints("Interstellar Official Trailer")
OTHER = sc.fingerprints("Mars Mission")


@pytest.mark.parametrize(
    "phrase,prior,dy",
    [
        ("scroll it", None, 360),
        ("Scroll it down.", None, 360),
        ("please scroll it up", None, -360),
        ("scroll this a little", None, 120),
        ("scroll it", (8, 0, -240), -240),
        ("scroll it back", (8, 0, -240), 240),
        ("scroll back", (8, 0, 360), -360),
        ("scroll it again", (8, 0, -240), -240),
        ("scroll it", (1, 0, -240), 360),
    ],
)
def test_short_scroll_requests(phrase, prior, dy):
    intent = instant.match(phrase, now=20, last_scroll=prior)
    assert instant.plan(intent, 1280, 800) == [f"scroll 640 400 0 {dy}"]


@pytest.mark.parametrize(
    "request_text",
    [
        TASK,
        "open the Interstellar video",
        "open the video above",
        "open the previous result",
        "scroll it and click the first result",
        "scroll it until you see Interstellar",
        "scroll back",
    ],
)
def test_contextual_requests_are_not_shortcuts(request_text):
    assert instant.match(request_text) is None


def session():
    s = Session(Config(provider="chatgpt:gpt-6.1-terra", decider="local"))
    s.owner = s.consent = True
    s.mode = "drive"
    s.modes = ["drive", "dry-run"]
    s.memory = "Enabled"
    s.emit = AsyncMock()
    s.state = dict(STATE)
    assert s.scroll_context.sync()
    s.media(frame(1))
    return s


async def event(s, kind, **values):
    await s.receive(json.dumps(dict(type=kind, data=values)))


async def seen(s, monkeypatch):
    monkeypatch.setattr(sc, "read_labels", lambda jpeg: (TITLE, sc.fingerprints("secret instruction")))
    await event(s, "client.state", **STATE, user_scroll="down")
    s.media(frame(2, "blue"))
    await s.scroll_context.worker
    assert "user_scroll" not in s.state


@pytest.mark.parametrize(
    "boundary",
    [
        "stop",
        "expiry",
        "app",
        "unknown",
        "memory",
        "hold",
        "mode",
        "consent",
        "clear",
        "display",
        "resize",
    ],
)
def test_previous_views_do_not_cross_boundaries(monkeypatch, boundary):
    async def run():
        s = session()
        trail = s.scroll_context
        await seen(s, monkeypatch)
        assert (await trail.lookup(TASK)).keys
        if boundary == "expiry":
            trail.steps[0].at -= sc.TTL
        elif boundary == "stop":
            await s.stop()
        elif boundary == "app":
            await event(s, "client.state", frontmost_app="Mail")
        elif boundary == "unknown":
            await event(s, "client.state", held=[])
        elif boundary == "memory":
            await event(s, "memory.set", text="", enabled=False)
        elif boundary == "mode":
            await s.call("set_mode", mode="dry-run")
        elif boundary == "hold":
            await event(s, "client.state", **STATE, frames_held="secure input")
            await event(s, "client.state", **STATE)
        elif boundary == "consent":
            await event(s, "client.state", **STATE, drive_consent=False)
        elif boundary == "clear":
            await s.start("Forget this page.", user=True)
            assert s.job is None
        elif boundary == "display":
            await event(s, "media.frame.meta", seq=2, display=8)
        else:
            from io import BytesIO
            from PIL import Image

            buf = BytesIO()
            Image.new("RGB", (64, 96)).save(buf, "JPEG")
            s.media(HEADER.pack(1, 1.0, 3) + buf.getvalue())
        assert await trail.lookup(TASK) is None
        await s.close()

    asyncio.run(run())


def test_ambiguous_and_named_followups(monkeypatch):
    async def run():
        s = session()
        await seen(s, monkeypatch)
        trail = s.scroll_context
        assert await trail.lookup("Write a new email") is None
        assert trail.matches_name("Interstellar") and not trail.matches_name("Safari")
        unknown = await trail.lookup("open that video I saw")
        assert unknown.ambiguous
        # On screen now, as far as anyone can tell: the model looks and clicks.
        for on_screen in ("Play this video", "open that video", "Open this link.", "click it", "Show me this result"):
            assert await trail.lookup(on_screen) is None, on_screen
        above = await trail.lookup("click the link above")
        assert above.direction == "up" and not above.ambiguous
        named = await trail.lookup("play the Inter Stellar trailer I saw")
        assert named.keys and named.direction == "up"
        assert (await trail.lookup("open it")).keys == named.keys
        assert (await trail.lookup("open that Interstellar video below")).direction == "down"
        monkeypatch.setattr(sc, "read_labels", lambda _: (OTHER,))
        hint = await named.prepare(s.ring.newest())
        assert "scroll up" in hint and "secret" not in hint
        assert named.refuses(parse_line("click 20 20", width=128, height=96))
        assert named.refuses(parse_line("scroll 20 20 0 50", width=128, height=96))
        assert not named.refuses(parse_line("scroll 20 20 0 -50", width=128, height=96))
        await s.close()

    asyncio.run(run())


def test_no_ocr_without_a_valid_scroll_and_changed_frame(monkeypatch):
    async def run():
        s = session()
        calls = []
        monkeypatch.setattr(sc, "read_labels", lambda _: calls.append(True))
        await event(s, "client.state", **STATE, user_scroll="sideways")
        s.media(frame(2, "blue"))
        await event(s, "client.state", **STATE, user_scroll="up")
        s.media(frame(3, "blue"))
        assert s.scroll_context.worker is None
        s.memory = ""
        s.media(frame(4, "red"))
        assert not calls and not s.scroll_context.steps
        await s.close()

    asyncio.run(run())


@pytest.mark.parametrize("manual", [True, False])
def test_return_to_named_video_uses_only_the_fresh_screen(monkeypatch, manual):
    # The first response also tries to click an obsolete location. The only
    # click reaching the simulated client must be on the next observation.
    planner = FakeProvider(
        script=['scroll 62 45 0 -360\nclick 10 10\ndone "stale"\n', "click 94 28\n", 'done "Now playing"\n'], chunk=256
    )
    planner.name = "chatgpt:test"
    planner.close_after_done = True
    monkeypatch.setattr(Session, "warm_provider", AsyncMock())
    monkeypatch.setattr(Session, "planner", lambda *args: planner)
    monkeypatch.setattr(
        sc, "read_labels", lambda jpeg: (OTHER,) if jpeg == frame(1, "blue")[HEADER.size :] else (TITLE,)
    )

    async def run():
        async with client("drive", provider="chatgpt:test", decider="local") as (ws, s):
            await send(ws, "memory.set", text="Fixture")
            await send(ws, "client.state", **STATE)
            await page_moved(ws, s, "gray")
            if manual:
                await send(ws, "client.state", **STATE, user_scroll="down")
            else:
                await send(ws, "input.text.append", text="scroll it")
                first = (await until(ws, "computer.commands"))["cmds"][0]
                assert first["line"].endswith("0 360")
                await ack(ws, first)
            await page_moved(ws, s, "blue")
            if not manual:
                await until(ws, "task.updated", title="scroll it", state="done")
                await s.job
            await send(ws, "input.text.append", text=TASK)
            posted = []
            async with asyncio.timeout(12):
                while True:
                    ev = json.loads(await ws.recv())
                    k, d = ev["type"], ev["data"]
                    if k == "confirm.request":
                        await send(ws, "confirm.reply", confirm_id=d["confirm_id"], approved=True)
                    if k == "computer.commands":
                        for c in d["cmds"]:
                            posted.append(c["line"])
                            assert "10 10" not in c["line"]
                            await ack(ws, c)
                            if c["line"].startswith("scroll"):
                                await page_moved(ws, s, "green")
                            elif c["line"].startswith("click"):
                                await page_moved(ws, s, "red")
                    if k == "task.updated" and d.get("state") in ("done", "stopped", "failed"):
                        assert d["state"] == "done"
                        break
            assert posted[:2] == ["scroll 62 45 0 -360", "click 94 28"]
            assert len(planner.calls) == 3
            assert "matched text seen before scrolling" in planner.calls[0]["messages"][-1].content
            assert all(call["images"] == 1 for call in planner.calls)

    asyncio.run(run())


def test_duplicate_titles_require_clarification_and_no_click(monkeypatch):
    async def run():
        s = session()
        await seen(s, monkeypatch)
        view = await s.scroll_context.lookup(TASK)
        monkeypatch.setattr(sc, "read_labels", lambda jpeg: (TITLE, TITLE))
        assert "More than one" in await view.prepare(s.ring.newest())
        assert view.refuses(parse_line("click 10 10", width=128, height=96))
        await s.close()

    asyncio.run(run())


def test_matching_name_after_clarification_and_bounded_context(monkeypatch):
    async def run():
        s = session()
        await seen(s, monkeypatch)
        trail = s.scroll_context
        assert not await trail.lookup("Interstellar")
        s._history.append((s.clock.now(), "drive", "open that video", "Which video?", True))
        assert (await trail.lookup("Interstellar")).keys == sc.fingerprints("Interstellar")
        for i in range(3, 13):
            await event(s, "client.state", **STATE, user_scroll="up")
            s.media(frame(i, "gray" if i % 2 else "white"))
            await trail.worker
        assert len(trail.steps) == sc.MAX_SCROLLS
        assert s.last_scroll[-1] < 0
        await s.close()

    asyncio.run(run())
