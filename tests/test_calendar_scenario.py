"""Three turns on a synthetic Calendar. Only a test WebSocket and generated frames."""

import asyncio
import json
from io import BytesIO

from PIL import Image, ImageDraw

import brain_host
from pixelpilot.commands import parse_line
from pixelpilot.server.session import HEADER
from test_bulk_steps import planner, show
from test_instant import NoNetwork, ack, client, send
from test_scroll_context import STATE


def calendar(event=None, selected=False, discard=False):
    """A local quick-event editor, with title and time in a single field."""
    img = Image.new("RGB", (320, 180), "#f7f7f7")
    draw = ImageDraw.Draw(img)
    draw.text((12, 12), "Calendar - Tuesday", fill="black")
    draw.rectangle((235, 8, 305, 35), fill="#3344bb")
    draw.text((245, 14), "+ Event", fill="white")
    if event is not None:
        draw.rectangle((25, 44, 295, 158), fill="white", outline="gray")
        draw.text((40, 55), "New event", fill="black")
        draw.rectangle((40, 80, 266, 110), fill="#aaccff" if selected else "#eeeeee")
        draw.text((42, 86), event, fill="black")
        draw.text((160, 130), "Cancel", fill="black")
        draw.text((235, 130), "Save", fill="black")
    if discard:
        draw.rectangle((55, 45, 264, 130), fill="#dde6f3", outline="blue")
        draw.text((68, 60), "Discard this unsaved event?", fill="black")
        draw.text((74, 102), "Keep editing", fill="black")
        draw.text((195, 102), "Discard", fill="red")
    buf = BytesIO()
    img.save(buf, "JPEG")
    return buf.getvalue()


def test_calendar_draft_voice_correction_and_cancel(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "macos")
    network = NoNetwork(monkeypatch)
    first = "Draft a Calendar event for Design review on Tuesday at 10 AM. Leave it unsaved."
    correction = "Actually change the title to Product review and the time to eleven AM"
    cancel = "Discard the unsaved Calendar draft without saving it."
    empty = calendar()
    draft = calendar("Design review, Tuesday 10 AM")
    corrected = calendar("Product review, Tuesday 11 AM")
    sheet = calendar("Product review, Tuesday 11 AM", discard=True)
    steps = [
        "click 260 20",
        'type "Design review, Tuesday 10 AM"',
        'done "Draft ready"',
        "press cmd+a",
        'type "Product review, Tuesday 11 AM"',
        'done "Draft corrected"',
        "click 174 135",
        "click 210 107",
        'done "Draft discarded"',
    ]
    p = planner(monkeypatch, *(line + "\n" for line in steps))
    seen = []
    stream = p.stream

    def inspect(*args, **kw):
        seen.append(kw["images"][-1].jpeg)
        return stream(*args, **kw)

    p.stream = inspect
    state = dict(STATE, frontmost_app="Calendar", frontmost_bundle="com.apple.iCal")

    async def run():
        async with client("drive", provider=p.name, decider="local", stt="fake:" + correction) as (ws, s):
            s.platform = "macos"
            await send(ws, "client.state", **state)
            await show(ws, s, empty)
            commands = []
            value, selected, confirming = None, False, False
            for text in (first, correction, cancel):
                if text == correction:
                    # Five seconds of generated non-silent PCM. The fake recognizer
                    # returns the supplied transcript, three words per second.
                    await ws.send(HEADER.pack(2, 0, 1) + b"\x00\x10\x00\xf0" * 60000)
                    await send(ws, "input.audio.end")
                else:
                    await send(ws, "input.text.append", text=text)
                async with asyncio.timeout(15):
                    while True:
                        event = json.loads(await ws.recv())
                        kind, data = event["type"], event["data"]
                        if kind == "confirm.request":
                            await send(ws, "confirm.reply", confirm_id=data["confirm_id"], approved=True)
                        elif kind == "computer.commands":
                            for cmd in data["cmds"]:
                                line = cmd["line"]
                                action = parse_line(line)
                                commands.append(line)
                                if action.verb == "done":
                                    await ack(ws, cmd)
                                    continue
                                if action.verb == "click":
                                    x, y = action.args["x"], action.args["y"]
                                    if confirming:
                                        assert 195 <= x <= 245 and 102 <= y <= 119
                                        value, confirming = None, False
                                    elif value is None:
                                        assert 235 <= x <= 305 and 8 <= y <= 35
                                        value = ""
                                    else:
                                        assert 160 <= x <= 203 and 130 <= y <= 148  # Cancel, never Save
                                        confirming = True
                                elif action.verb == "press":
                                    assert line == "press cmd+a" and value and not confirming
                                    selected = True
                                else:
                                    assert action.verb == "type" and value is not None and not confirming
                                    value = ("" if selected else value) + action.args["text"]
                                    selected = False
                                await ack(ws, cmd)
                                focus = dict(role="AXTextField", title="Event", after_cmd=cmd["cmd_id"])
                                if confirming:
                                    focus.update(
                                        role="AXButton", title="Discard", context="Discard this unsaved event?"
                                    )
                                await send(
                                    ws, "client.state", **state, **({} if value is None else {"ax_focus": focus})
                                )
                                await show(ws, s, calendar(value, selected, confirming))
                        elif kind == "task.updated" and data["state"] in ("done", "stopped"):
                            await s.job
                            assert data["title"] == text and data["state"] == "done", data
                            assert (
                                calendar(value, selected, confirming)
                                == {first: draft, correction: corrected, cancel: empty}[text]
                            )
                            break
                        elif kind == "error":
                            raise AssertionError(data)
            assert commands == steps

    asyncio.run(run())
    selection = calendar("Design review, Tuesday 10 AM", selected=True)
    assert seen == [empty, calendar(""), draft, draft, selection, corrected, corrected, sheet, empty]
    assert not network.calls
