"""A real server, a scripted planner, and only synthetic client events and images."""

import asyncio
from io import BytesIO

import pytest
from PIL import Image, ImageDraw

import brain_host
from pixelpilot.server.dispatch import _control_changed, selection_changed
from pixelpilot.types import Frame
from test_bulk_steps import drive, picture, planner, show
from test_instant import client, send
from test_scroll_context import STATE


@pytest.fixture(autouse=True)
def mac(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "macos")


def test_small_player_icon_can_change_without_a_large_screen_change():
    def screen(width):
        im = Image.new("RGB", (1280, 800), "black")
        if width:
            ImageDraw.Draw(im).rectangle((60, 50, 59 + width, 62), fill="white")
        jpeg = BytesIO()
        im.save(jpeg, "JPEG")
        return Frame(jpeg.getvalue(), im.width, im.height, 1)

    before, caret, toggled = screen(0), screen(1), screen(6)
    point = dict(x=63, y=56)
    assert not selection_changed(before, toggled)  # coarse view cannot see the small toggle
    assert _control_changed(before, toggled, point)
    assert not _control_changed(before, toggled, dict(x=80, y=56))
    assert not _control_changed(before, caret, point)


@pytest.mark.parametrize("provider", ["chatgpt:test", "ollama:vision"])
def test_delayed_sheet_cannot_end_at_a_click_or_a_premature_claim(monkeypatch, provider):
    # A transient button highlight, then a real sheet well after acknowledgement.
    # This task has nothing to do with mail or deleting.
    p = planner(
        monkeypatch,
        'click 8 20\nsay "Exported!"\ndone "Exported!"\n',
        'done "Exported too soon"\n',
        "click 80 30\n",
        'done "Export saved"\n',
    )
    p.name = provider
    views = []
    stream = p.stream

    def record(*args, **kw):
        views.append(kw["images"][-1].jpeg)
        return stream(*args, **kw)

    p.stream = record
    initial, highlight, sheet, result = map(picture, ("white", "gray", "blue", "green"))

    async def go():
        async with client("drive", provider=provider, decider="local") as (ws, s):
            await send(ws, "client.state", **STATE)
            await show(ws, s, initial)
            pending = []

            async def reveal(cmd_id):
                await asyncio.sleep(0.3)
                focus = dict(role="AXButton", title="Save", context="Confirm export to PDF?", after_cmd=cmd_id)
                await send(ws, "client.state", **STATE, ax_focus=focus)
                await show(ws, s, sheet)

            def next_view(line):
                if line == "click 8 20":
                    pending.append(asyncio.create_task(reveal(s.cmd_id)))
                    return highlight
                if line == "click 80 30":
                    return STATE, result

            sent, _, end = await drive(ws, s, "Export this chart as PDF", next_view)
            await asyncio.gather(*pending)
            assert sent == ["click 8 20", "click 80 30", 'done "Export saved"']
            assert end["state"] == "done"
            assert s.last_planned[1].work.auto_confirm is provider.startswith("chatgpt:")

    asyncio.run(go())
    assert views == [initial, sheet, sheet, result]
    assert "Confirm export" not in p.calls[2]["messages"][-1].content  # private AX context


def test_repeated_done_on_a_heartbeat_stops_without_replaying(monkeypatch):
    p = planner(monkeypatch, "click 8 20\n", *['done "Export saved"\n'] * 6)

    async def go():
        async with client("drive", provider=p.name, decider="local", app_response_timeout_s=0.1) as (ws, s):
            await send(ws, "client.state", **STATE)
            await show(ws, s, picture("white"))
            sent, _, end = await drive(ws, s, "Export this chart as PDF", lambda _: picture("white"))
            assert sent == ["click 8 20"]
            assert end["state"] == "stopped"
            assert len(p.calls) <= 4

    asyncio.run(go())


def test_change_while_verifying_must_be_seen_before_finishing(monkeypatch):
    p = planner(monkeypatch, "click 9 10\n", 'done "Finished early"\n', 'say "Which format?"\n')
    from pixelpilot.brain.loop import Brain

    async def go():
        async with client("drive", provider=p.name, decider="local") as (ws, s):
            await send(ws, "client.state", **STATE)
            await show(ws, s, picture("white"))

            async def verifier(self, *args, **kwargs):
                seq = s.ring.seq
                await show(ws, s, picture("purple"))
                await s.ring.wait_for(lambda f: f.seq > seq, 1)
                return 1.0

            monkeypatch.setattr(Brain, "_verify_done", verifier)
            sent, _, end = await drive(ws, s, "Export the chart", {"click 9 10": picture("gray")}.get)
            assert "Finished early" not in " ".join(end["notes"])
            assert s.last_end[1] == "asked"
            # The Mac reads a done command aloud on receipt.
            assert sent == ["click 9 10", 'say "Which format?"']

    asyncio.run(go())


def test_dialog_itself_is_a_valid_requested_destination(monkeypatch):
    p = planner(monkeypatch, "click 9 10\n", 'done "Settings opened"\n')

    async def go():
        async with client("drive", provider=p.name, decider="local") as (ws, s):
            await send(ws, "client.state", **STATE)
            await show(ws, s, picture("white"))

            def settings(line):
                if line == "click 9 10":
                    focus = dict(role="AXTextField", title="Name", context="Settings", after_cmd=s.cmd_id)
                    return dict(STATE, ax_focus=focus), picture("gray")

            sent, _, end = await drive(ws, s, "Open settings", settings)
            assert end["state"] == "done"
            assert sent == ["click 9 10", 'done "Settings opened"']

    asyncio.run(go())


def test_bulk_only_a_frame_captured_after_post_counts(monkeypatch):
    """Client-supplied capture time beats arrival order and a confident early decider."""
    from pixelpilot.brain.loop import Brain
    from pixelpilot.server.session import HEADER

    p = planner(monkeypatch, "click 9 10\n", 'done "Moved selected rows"\n')
    initial, stale, fresh = map(picture, ("white", "gray", "purple"))
    stream, seen = p.stream, []

    def record(*args, **kw):
        seen.append(kw["images"][-1].jpeg)
        return stream(*args, **kw)

    async def premature(self):
        return 1.0

    p.stream = record
    monkeypatch.setattr(Brain, "_early_done", premature)

    async def go():
        async with client("drive", provider=p.name, decider="local", app_response_timeout_s=0.08) as (ws, s):
            await send(ws, "client.state", **STATE)
            await show(ws, s, initial)
            pending = []

            async def frames(seq):
                # drive() acknowledges at t=1 on the client clock. The JPEG
                # arrives first, then its metadata on a separate message.
                await asyncio.sleep(0.1)
                await ws.send(HEADER.pack(1, 1.2, seq) + stale)
                await asyncio.sleep(0.01)
                await send(ws, "media.frame.meta", seq=seq, display=7, captured=0.9)
                await asyncio.sleep(0.15)
                await ws.send(HEADER.pack(1, 1.5, seq + 1) + fresh)
                await send(ws, "media.frame.meta", seq=seq + 1, display=7, captured=1.4)

            def update(line):
                if line == "click 9 10":
                    pending.append(asyncio.create_task(frames(s.ring.seq + 1)))

            sent, _, end = await drive(ws, s, "Delete it", update)
            await asyncio.gather(*pending)
            assert sent == ["click 9 10", 'done "Moved selected rows"']
            assert end["state"] == "done" and seen == [initial, fresh]

    asyncio.run(go())
