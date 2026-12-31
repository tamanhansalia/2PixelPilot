"""Drive a synthetic video search app through the real transcript and WebSocket paths.

No video site, sound, accounts, keyboard or mouse events. The client renders
its own search results and player as JPEGs and answers AX hit tests locally.
"""

import asyncio
import json
import time
from io import BytesIO

import pytest
from PIL import Image, ImageDraw

import brain_host
from test_bulk_steps import CHROME, planner, show
from test_instant import ack, client, send

INITIAL, REFINED = "bird migration", "arctic tern migration"
FIELD, SECOND, PLAY, PAUSE, STOP = "click 115 24", "click 132 146", "click 48 170", "click 76 170", "click 270 170"
SEARCH, REFINE = f'type "{INITIAL}"', f'type "{REFINED}"'
FIRST = "Search for bird migration."
NEXT = "Change that search to arctic tern migration."
WATCH = "Choose the second video and play it."
PAUSE_IT, STOP_IT = "Pause this video.", "Stop playback and return to the results."


def scene(stage, query):
    image = Image.new("RGB", (360, 210), "#f4f5f8")
    draw = ImageDraw.Draw(image)
    controls = []

    def control(x, y, w, h, title, role="AXButton", text=""):
        controls.append(dict(role=role, title=title, x=x, y=y, w=w, h=h))
        draw.rounded_rectangle((x, y, x + w, y + h), 5, "#243856")
        draw.text((x + 8, y + 6), text or title, fill="white")

    control(48, 10, 270, 28, "Search videos", "AXSearchField", query)
    if stage in ("results", "refined"):
        labels = (
            ("Mallard migration", "Robin migration") if stage == "results" else ("Tern habitats", "Arctic tern route")
        )
        for y, title in zip((62, 122), labels):
            draw.rectangle((12, y, 86, y + 44), "#859ebb")
            control(96, y, 240, 48, title, "AXLink")
    elif stage in ("watch", "playing", "paused"):
        draw.rectangle((24, 50, 336, 145), "#658ab6" if stage == "playing" else "#3f5771")
        draw.text((36, 65), f"Arctic tern route | {stage}", fill="white")
        if stage == "playing":
            control(52, 153, 72, 32, "Pause")
        else:
            control(24, 153, 72, 32, "Play")
        control(240, 153, 72, 32, "Stop")
    buf = BytesIO()
    image.save(buf, "JPEG")
    return buf.getvalue(), controls


@pytest.mark.parametrize("cancel", [False, True], ids=["play-pause-stop", "spoken-stop"])
def test_spoken_video_session(monkeypatch, cancel):
    brain_host.as_brain_host(monkeypatch, "macos")
    p = planner(
        monkeypatch,
        f"{FIELD}\n{SEARCH}\npress return\n",
        'done "Two bird videos"\n',
        f"{FIELD}\npress cmd+a\n{REFINE}\npress return\n",
        'done "Two tern videos"\n',
        f"{SECOND}\n",
        f"{PLAY}\n",
        'done "Arctic tern route is playing"\n',
        f"{PAUSE}\n",
        'done "Paused"\n',
        f"{STOP}\n",
        'done "Back at the results"\n',
    )
    posted, approvals, timings = [], [], {}
    stage, query = "home", ""
    stream = p.stream

    def inspect_edit(messages, **kw):
        # If the planner gets a fresh observation after editing, try a
        # premature done. Only the resubmitted Return can change results.
        if stage == "editing" and query == REFINED:
            assert kw["images"][-1].jpeg == scene(stage, query)[0]
            assert posted[-1] == REFINE
            feedback = messages[-1].content
            if "Stopped before press" in feedback:
                p.scripts.insert(len(p.calls), 'done "Unsubmitted results"\n')
            else:
                assert "Return did not run" in feedback
                p.scripts.insert(len(p.calls), "press return\n")
        return stream(messages, **kw)

    p.stream = inspect_edit

    async def run():
        nonlocal stage, query
        async with client("drive", provider=p.name, decider="local") as (ws, s):
            s.capabilities |= {"ax.query", "ax.at"}
            await send(ws, "client.state", **CHROME)
            await send(ws, "memory.set", text="Enabled")
            jpeg, controls = scene(stage, query)
            await show(ws, s, jpeg)
            requests = [
                (FIRST, "results"),
                (NEXT, "refined"),
                (WATCH, "playing"),
                (PAUSE_IT, "paused"),
                (STOP_IT, "refined"),
            ]
            for words, goal in requests:
                started = time.monotonic()
                await send(ws, "input.text.append", text=words, spoken=True)
                async with asyncio.timeout(12):
                    while True:
                        event = json.loads(await ws.recv())
                        kind, d = event["type"], event["data"]
                        if kind == "ax.query":
                            hits = controls
                            if "at" in d:
                                x, y = d["at"]
                                hits = [
                                    e
                                    for e in controls
                                    if e["x"] <= x < e["x"] + e["w"] and e["y"] <= y < e["y"] + e["h"]
                                ]
                            await send(
                                ws,
                                "ax.result",
                                query_id=d["query_id"],
                                elements=hits,
                                app="Google Chrome",
                                at=d.get("at"),
                                frame=[360, 210],
                                windows=[],
                            )
                        elif kind == "confirm.request":
                            # Select All may invalidate the previous focus report.
                            # This fake client can see the search field it owns.
                            assert stage == "editing", d["summary"]
                            approvals.append(d["summary"])
                            await send(ws, "confirm.reply", confirm_id=d["confirm_id"], approved=True)
                        elif kind == "computer.commands":
                            for cmd in d["cmds"]:
                                line = cmd["line"]
                                await ack(ws, cmd)
                                if line.startswith("done"):
                                    assert stage == goal, (words, stage, line)
                                    continue
                                posted.append(line)
                                if line == FIELD:
                                    stage = "editing"
                                elif stage == "editing" and line == "press cmd+a":
                                    query = ""
                                elif stage == "editing" and line in (SEARCH, REFINE):
                                    query = INITIAL if line == SEARCH else REFINED
                                elif stage == "editing" and line == "press return":
                                    stage = "results" if query == INITIAL else "refined"
                                elif stage == "refined" and line == SECOND:
                                    stage = "watch"
                                elif stage == "watch" and line == PLAY:
                                    stage = "playing"
                                elif stage == "playing" and line == PAUSE:
                                    stage = "paused"
                                elif stage == "paused" and line == STOP:
                                    stage = "refined"
                                else:
                                    pytest.fail(f"Unexpected {line} in {stage}")
                                if line == SECOND and cancel:
                                    started = time.monotonic()
                                    await send(ws, "input.text.append", text="Stop.", spoken=True)
                                    continue  # no new frame: stop must also work while waiting for it
                                jpeg, controls = scene(stage, query)
                                await show(ws, s, jpeg)
                        elif kind == "task.updated" and d["title"] == words and d["state"] in ("done", "stopped"):
                            timings[words] = round(time.monotonic() - started, 3)
                            if cancel and words == WATCH:
                                assert d["state"] == "stopped" and stage == "watch"
                                return
                            assert d["state"] == "done" and s.last_end[1] == "done"
                            assert stage == goal
                            break

    asyncio.run(run())
    print(f"Video simulation timings (s) {timings}. Posted {posted}. Approvals {approvals}")
    assert posted == [FIELD, SEARCH, "press return", FIELD, "press cmd+a", REFINE, "press return", SECOND] + (
        [] if cancel else [PLAY, PAUSE, STOP]
    )
