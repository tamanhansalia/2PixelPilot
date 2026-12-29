"""A request that changes several items ("select all and delete them") goes
through to the end: across the app it opens itself, past 2PixelPilot's own
marks, and past a page that moved. Never on a view nobody approved. Fake
screens and a test WebSocket only."""

import asyncio
import json
from io import BytesIO
from unittest.mock import AsyncMock

import pytest
from PIL import Image, ImageDraw

from pixelpilot.commands import parse_line
from pixelpilot.providers.fake import FakeProvider
from pixelpilot.server.progress import Progress
from pixelpilot.server.session import HEADER, Session
from test_instant import client, send
from test_scroll_context import STATE, event, session


def picture(base, box=False, tip=False):
    im = Image.new("RGB", (128, 96), base)
    d = ImageDraw.Draw(im)
    if box:  # as the drawing layer shows `box 60 18 14 14 "Move to trash"`
        d.rectangle((58, 16, 90, 34), outline="red", width=3)
    if tip:
        d.rectangle((40, 60, 100, 80), fill="black")
    buf = BytesIO()
    im.save(buf, "JPEG")
    return buf.getvalue()


async def show(ws, s, jpeg):
    await asyncio.sleep(0.03)
    seq = s.ring.seq + 1
    await ws.send(HEADER.pack(1, 1.0 + seq, seq) + jpeg)
    await send(ws, "media.frame.meta", seq=seq, display=7)


def planner(monkeypatch, *script):
    p = FakeProvider(script=[*script, 'say "I could not finish."\n'], chunk=500)
    p.name = "chatgpt:test"
    p.close_after_done = True
    monkeypatch.setattr(Session, "warm_provider", AsyncMock())
    monkeypatch.setattr(Session, "planner", lambda *args: p)
    return p


async def drive(ws, s, said, on_line, on_ask=lambda n: None):
    """Play the client until the task ends. `on_line(line)`: the next picture, or None."""
    lines, asks = [], 0
    await send(ws, "input.text.append", text=said)
    async with asyncio.timeout(20):
        while True:
            ev = json.loads(await ws.recv())
            kind, d = ev["type"], ev["data"]
            if kind == "confirm.request":
                asks += 1
                if change := on_ask(asks):
                    await show(ws, s, change)
                    await asyncio.sleep(0.05)
                await send(ws, "confirm.reply", confirm_id=d["confirm_id"], approved=True, timed_out=False)
            elif kind == "computer.commands":
                for c in d["cmds"]:
                    lines.append(c["line"])
                    r = dict(cmd_id=c["cmd_id"], at=1, ok=True)
                    after = on_line(c["line"])
                    if isinstance(after, tuple):
                        state, after = after
                        r["observed"] = dict(open="app", opened_app=state["frontmost_app"])
                        await send(ws, "client.state", **state)
                    await send(ws, "computer.command.results", results=[r])
                    if after:
                        await show(ws, s, after)
            elif kind == "task.updated" and d["state"] in ("done", "stopped") and d["title"] == said:
                await s.job
                return lines, asks, d


def run(monkeypatch, said, script, on_line, on_ask=lambda n: None, capabilities=()):
    p = planner(monkeypatch, *script)

    async def go():
        async with client("drive", provider="chatgpt:test", decider="local") as (ws, s):
            s.capabilities = set(s.capabilities) | set(capabilities)
            await send(ws, "client.state", **STATE)
            await show(ws, s, picture("white"))
            return await drive(ws, s, said, on_line, on_ask)

    return (*asyncio.run(go()), p)


def test_its_own_box_does_not_stop_the_delete(monkeypatch):
    """29 Dec 2026: the planner boxed the trash button before clicking it, as
    its instructions say, and that box made the view look changed."""

    def on_line(line):
        return {
            "click 10 20": picture("lightblue"),  # selected
            'box 60 18 14 14 "Move to trash"': picture("lightblue", box=True),
            "clear": picture("lightblue"),
            "click 67 25": picture("gray"),  # gone
        }.get(line)

    lines, asks, end, _ = run(
        monkeypatch,
        "Select all and delete this",
        ["click 10 20\n", 'box 60 18 14 14 "Move to trash"\nclick 67 25\n', 'done "Moved to Trash"\n'],
        on_line,
        capabilities=("draw", "draw.visible"),
    )
    assert end["state"] == "done", end
    assert lines.index("clear") < lines.index("click 67 25")
    assert lines.count("click 67 25") == 1


def test_a_page_that_moved_during_the_question_is_looked_at_and_asked_about_again(monkeypatch):
    lines, asks, end, p = run(
        monkeypatch,
        "Select all and delete this",
        ["click 10 20\n", "click 67 25\n", "click 67 25\n", 'done "Moved to Trash"\n'],
        lambda line: {"click 10 20": picture("lightblue"), "click 67 25": picture("gray")}.get(line),
        on_ask=lambda n: picture("lightblue", tip=True) if n == 2 else None,
    )
    assert end["state"] == "done", end
    assert lines.count("click 67 25") == 1 and asks == 3  # asked again on the new view
    assert "the screen changed" in p.calls[2]["messages"][-1].content


def test_a_page_that_moved_while_the_model_thought_is_not_asked_about(monkeypatch):
    p = planner(monkeypatch, "click 10 20\n", "click 67 25\n", "click 67 25\n", 'done "Moved to Trash"\n')
    p.delay = 0

    async def go():
        async with client("drive", provider="chatgpt:test", decider="local") as (ws, s):
            await send(ws, "client.state", **STATE)
            await show(ws, s, picture("white"))
            from pixelpilot.server.dispatch import SessionBrain

            real, moved = SessionBrain.moved_on, []

            async def moved_on(self, frame):
                if len(moved) == 1:  # before the second step: the page goes on loading
                    await show(ws, s, picture("lightblue", tip=True))
                    await s.ring.wait_for(lambda f: f.seq > frame.seq, 1)
                moved.append(1)
                return await real(self, frame)

            monkeypatch.setattr(SessionBrain, "moved_on", moved_on)
            return await drive(
                ws,
                s,
                "Select all and delete this",
                lambda line: {"click 10 20": picture("lightblue"), "click 67 25": picture("gray")}.get(line),
            )

    lines, asks, end = asyncio.run(go())
    assert end["state"] == "done", end
    assert lines.count("click 67 25") == 1 and asks == 2


def test_a_view_that_never_holds_still_ends_without_deleting(monkeypatch):
    colors = ["orange", "pink", "yellow", "green", "red"]
    lines, asks, end, _ = run(
        monkeypatch,
        "Select all and delete this",
        ["click 10 20\n", *["click 67 25\n"] * 5],
        lambda line: picture("lightblue") if line == "click 10 20" else None,
        on_ask=lambda n: picture(colors[n]) if n > 1 else None,
    )
    assert end["state"] == "stopped" and "target changed" in " ".join(end["notes"])
    assert "click 67 25" not in lines and asks == 4


def test_a_held_step_is_never_called_done(monkeypatch):
    lines, _, end, _ = run(
        monkeypatch,
        "Select all and delete this",
        ["click 10 20\n", "click 67 25\n", 'done "Moved to Trash"\n'],
        lambda line: picture("lightblue") if line == "click 10 20" else None,
        on_ask=lambda n: picture("orange") if n == 2 else None,
    )
    assert "click 67 25" not in lines
    assert "Moved to Trash" not in " ".join(end["notes"])


CHROME = dict(STATE, frontmost_app="Google Chrome", frontmost_bundle="com.google.Chrome")


def test_the_task_goes_on_in_the_app_it_opened(monkeypatch):
    """ "Go to Chrome, ... and delete them", said in another app, ended right after Chrome opened."""

    def on_line(line):
        if line == 'open "Google Chrome"':
            return CHROME, picture("beige")
        return {"click 10 20": picture("lightblue"), "click 67 25": picture("gray")}.get(line)

    lines, _, end, _ = run(
        monkeypatch,
        "Go to Chrome, select all emails and delete them",
        ['open "Google Chrome"\n', "click 10 20\n", "click 67 25\n", 'done "Deleted"\n'],
        on_line,
    )
    assert end["state"] == "done", end
    assert [x for x in lines if not x.startswith("done")] == ['open "Google Chrome"', "click 10 20", "click 67 25"]


@pytest.mark.parametrize(
    "front, name, goes_on",
    [
        ("Google Chrome", "Google Chrome", True),
        ("Google Chrome", "Chrome", True),
        ("Notes", "Chrome", False),  # the user went elsewhere
        ("Comet", None, True),  # a link: whatever browser it opens in
    ],
)
def test_only_the_app_the_task_opened_becomes_its_app(front, name, goes_on):
    async def go():
        s = session()
        work = Progress(s, "Delete all selected items")
        work.delivered(parse_line('open "Chrome"'), s.ring.newest())
        work.opened(name, s.clock.now())
        assert work.current(s)  # still on its way
        await event(s, "client.state", frontmost_app=front)
        assert work.current(s) == goes_on
        # Once there, leaving it is a change like any other.
        await event(s, "client.state", frontmost_app="Mail")
        assert not work.current(s)

    asyncio.run(go())


def test_letting_go_of_a_key_is_never_held_back(monkeypatch):
    """hold shift, click, release shift in one turn: the click changed the view, the key still comes up."""
    lines, _, end, _ = run(
        monkeypatch,
        "Select these and delete them",
        ["hold shift\nclick 10 20\nrelease shift\n", "click 67 25\n", 'done "Deleted"\n'],
        lambda line: {"click 10 20": picture("lightblue"), "click 67 25": picture("gray")}.get(line),
    )
    assert end["state"] == "done", end
    assert lines[:3] == ["hold shift", "click 10 20", "release shift"]
