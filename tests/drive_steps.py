"""A whole-screen Drive session with a fake app, for tests and measurements:
no model, no real input, no network. `play` runs one request with a scripted
planner and tells what was posted, asked, refused, and how long each step
waited between the brain starting on it and the app getting it.

ORDINARY: everyday steps that must never stop for a question. Run as a script
it prints how many of them asked or were refused, and the time per step:

    PYTHONPATH=src:tests python tests/drive_steps.py
"""

import asyncio
import json
import statistics
import time
from dataclasses import dataclass, field
from unittest.mock import AsyncMock

from pixelpilot.providers.fake import FakeProvider
from pixelpilot.server.session import Session
from test_instant import client, page_moved, send

SAFARI = dict(frontmost_app="Safari", frontmost_bundle="com.apple.Safari", pointer=dict(x=20, y=20), held=[])
COLORS = ("green", "purple", "blue", "orange", "gray", "yellow", "red", "brown")
AT = (40, 40)  # where the one click of a request lands


def el(role, title=None, **kw):
    """An element around AT, as the Mac names it for one point."""
    named = {"title": title} if title else {}
    return dict(role=role, **named, **{"x": 30, "y": 30, "w": 24, "h": 20, **kw})


@dataclass
class Played:
    posted: list = field(default_factory=list)  # (line, sent with a yes)
    asks: list = field(default_factory=list)  # confirm.request data
    refused: list = field(default_factory=list)  # reasons of the lines the gate refused
    queries: list = field(default_factory=list)  # points the app was asked about
    waits: list = field(default_factory=list)  # seconds from the start of a line to the app
    state: str = ""
    detail: str = ""

    @property
    def lines(self):
        return [line for line, _ in self.posted]


async def _play(
    monkeypatch, said, turns, at, reply, auto, delay, state, on_line, extra, table, fronts, named, dialog, cfg
):
    script = [*(t if t.endswith("\n") else t + "\n" for t in turns), 'done "Finished"\n']
    planner = FakeProvider(script=[*script, 'say "I stopped."\n', 'say "I stopped."\n'], chunk=500)
    planner.name = "chatgpt:test"
    planner.close_after_done = True
    monkeypatch.setattr(Session, "warm_provider", AsyncMock())
    monkeypatch.setattr(Session, "planner", lambda *args: planner)
    out, started, late = Played(), {}, []
    config = {"provider": "chatgpt:test", "decider": "local", "confirm_auto_s": auto, **(cfg or {})}
    async with client("drive", **config) as (ws, s):
        s.capabilities |= {"ax.query", "ax.at"}
        if callable(dialog):
            s.capabilities.add("ax.surface")
        if table is not None:
            s.target_app = "Safari"

        async def show(color):
            """The next picture, with the list of its elements in Private mode."""
            await asyncio.sleep(0.05)
            seq, size = s.ring.seq + 1, [s.ring.newest().width, s.ring.newest().height]
            await page_moved(ws, s, color)
            if table is not None:
                els = [dict(n=i, **e) for i, e in enumerate(table, 1)]
                await send(ws, "ax.elements", table=f"t{seq}", frame_seq=seq, frame=size, elements=els)

        await send(ws, "client.state", **(state or SAFARI))
        await show("white")

        front = [(state or SAFARI)["frontmost_app"]]  # what the Mac says is in front, one per question, the last stays

        async def answer(d):
            await asyncio.sleep(delay)
            f = s.ring.newest()
            chain = at(*d["at"]) if callable(at) else at
            if d["at"] == [-1, -1]:
                chain = []
            await send(
                ws,
                "ax.result",
                query_id=d["query_id"],
                app=front.pop(0) if len(front) > 1 else front[0],
                elements=chain,
                frame=[f.width, f.height],
                at=d["at"],
                **({"surface": "f00d"} if callable(dialog) else {}),
                **(extra or {}),
            )

        await send(ws, "input.text.append", text=said)
        async with asyncio.timeout(30):
            while True:
                ev = json.loads(await ws.recv())
                kind, d = ev["type"], ev["data"]
                if kind == "computer.safety.started":
                    started[d["cmd_id"]] = time.perf_counter()
                elif kind == "computer.safety.finished" and d.get("outcome") == "block":
                    out.refused.append(d.get("reason") or "")
                elif kind == "ax.query" and "at" in d:
                    out.queries.append(d["at"])
                    if delay is not None:  # None: the app never answers
                        late.append(asyncio.create_task(answer(d)))
                elif kind == "ax.query" and callable(dialog):
                    f = s.ring.newest()
                    await send(
                        ws,
                        "ax.result",
                        query_id=d["query_id"],
                        app=front[0],
                        elements=dialog(out.lines),
                        surface="f00d",
                        windows=[],
                        frame=[f.width, f.height],
                    )
                elif kind == "ax.query" and dialog != "no answer":
                    els = [dialog] if dialog else []
                    await send(ws, "ax.result", query_id=d["query_id"], elements=els, windows=[], frame=[128, 96])
                elif kind == "confirm.request":
                    out.asks.append(d)
                    if reply == "silence":  # nobody answers: only an offered yes counts
                        yes = dict(approved=True, auto=True) if d.get("auto_s") else dict(approved=False)
                    else:
                        yes = dict(approved=reply == "yes")
                    await send(ws, "confirm.reply", confirm_id=d["confirm_id"], timed_out=False, **yes)
                elif kind == "computer.commands":
                    for c in d["cmds"]:
                        r = dict(cmd_id=c["cmd_id"], at=1, ok=True)
                        if c["line"].startswith("open "):
                            app = c["line"][6:-1]
                            link = "://" in app
                            front[:] = ["Safari"] if link else list(fronts or [app])
                            r["observed"] = {"open": "url" if link else "app"}
                            if named and not link:
                                r["observed"]["opened_app"] = app
                        if c["line"].startswith(("done ", "say ")):  # words to the user, not a step in the app
                            await send(ws, "computer.command.results", results=[r])
                            continue
                        out.waits.append(time.perf_counter() - started.get(c["cmd_id"], time.perf_counter()))
                        out.posted.append((c["line"], bool(c.get("confirmed"))))
                        for kind_, values in (on_line(c["line"], r) or ()) if on_line else ():
                            await send(ws, kind_, **values)
                        await send(ws, "computer.command.results", results=[r])
                        await show(COLORS[len(out.posted) % len(COLORS)])
                elif kind == "task.updated" and d.get("title") == said and d["state"] in ("done", "stopped"):
                    await s.job
                    out.state, out.detail = d["state"], str(d.get("detail") or d.get("summary") or "")
                    for t in late:
                        t.cancel()
                    return out


def play(
    monkeypatch,
    said,
    turns,
    at=(),
    *,
    reply="yes",
    auto=0,
    delay=0.0,
    state=None,
    on_line=None,
    extra=None,
    table=None,
    fronts=None,
    named=True,
    dialog=None,
    **cfg,
):
    """`turns`: the planner's replies. `at`: what the app finds under a point,
    innermost first (a list, or a function of x and y). `delay`: how long it
    takes to say so, None for never. `table`: the elements the app lists, for
    Private mode (then it is never asked about a point). `fronts`: the apps
    the Mac says are in front after an `open`, one per question (default: the
    one opened). `named`: the reply to `open` names the app. `dialog`: the one
    element the app lists when asked for all of them ("no answer": it does not
    say), or a function from posted lines to controls on a stable surface."""
    turns = [turns] if isinstance(turns, str) else turns
    chain = at if callable(at) else list(at)
    return asyncio.run(
        _play(
            monkeypatch,
            said,
            turns,
            chain,
            reply,
            auto,
            delay,
            state,
            on_line,
            extra,
            table,
            fronts,
            named,
            dialog,
            cfg,
        )
    )


CLICK = f"click {AT[0]} {AT[1]}"
DOUBLE = f"double {AT[0]} {AT[1]}"
TITLE = "How to delete a branch and send a pull request - Stack Overflow"

# (what the user said, what the planner writes, what is under the click)
ORDINARY = [
    # opening links and results, also those whose title has a risky word
    ("On this page I want to see the first result", CLICK, [el("AXLink", TITLE)]),
    ("On this page I want to see the first result", CLICK, [el("AXStaticText", value=TITLE), el("AXLink", TITLE)]),
    ("Show me the iPhone page", CLICK, [el("AXLink", "Buy iPhone 17 - Apple (IN)")]),
    ("On this page I want to see the help article", CLICK, [el("AXLink", "How to sign in to Gmail - Gmail Help")]),
    ("Look at my orders", CLICK, [el("AXLink", "Your Orders")]),
    ("On this page I want to see the bin", CLICK, [el("AXLink", "Bin")]),
    ("On this page I want to see billing", CLICK, [el("AXLink", "Payment methods")]),
    # play and media buttons
    ("Play Riptide", CLICK, [el("AXButton", "Play")]),
    ("Play Adele", CLICK, [el("AXButton", "Play Send My Love (To Your New Lover)")]),
    ("Play the first video", CLICK, [el("AXLink", "Don't Delete The Kisses - Wolf Alice")]),
    ("Pause the video", CLICK, [el("AXButton", "Pause (k)")]),
    ("Skip the ad", CLICK, [el("AXButton", "Skip Ad")]),
    ("Make the video full screen", CLICK, [el("AXButton", "Full screen (f)")]),
    # rows, cells, chats and plain areas
    (
        "On this page I want to see the mail from Stripe",
        CLICK,
        [el("AXStaticText", value="Payment received"), el("AXRow")],
    ),
    (
        "On this page I want to see the chat with Priya",
        CLICK,
        [el("AXButton", "Priya, please send me the final file when done, 10:42")],
    ),
    ("On this page I want to see the second item", CLICK, [el("AXCell")]),
    ("Select the first mail", CLICK, [el("AXCheckBox")]),
    ("Select the invoice", CLICK, [el("AXRow", "Invoice.pdf")]),
    ("On this page I want to see the picture", DOUBLE, [el("AXImage", "beach.png")]),
    ("Click on the page", CLICK, []),
    # menus, toolbars and dialogs
    ("Make a new folder", CLICK, [el("AXMenuItem", "New Folder")]),
    ("Save the note", CLICK, [el("AXButton", "Save")]),
    ("Go back", CLICK, [el("AXButton", "Back")]),
    ("Close the popup", CLICK, [el("AXButton", "Close")]),
    ("Go on with the setup", CLICK, [el("AXButton", "Continue")]),
    ("Go to the next page", CLICK, [el("AXButton", "Next")]),
    ("Confirm the window", CLICK, [el("AXButton", "OK", dialog="Export finished")]),
    ("Keep the file", CLICK, [el("AXButton", "Cancel", dialog="Delete Report 12? This cannot be undone.")]),
    ("Close the cookie banner", CLICK, [el("AXButton", "Allow all")]),
    ("Close the cookie banner", CLICK, [el("AXButton", "Accept all cookies")]),
    ("Clear the filter", CLICK, [el("AXButton", "Remove filter")]),
    ("Start a new mail", CLICK, [el("AXButton", "Compose")]),
    ("Answer Priya's mail", CLICK, [el("AXButton", "Reply")]),
    ("On this page I want to see the share sheet", CLICK, [el("AXButton", "Share")]),
    ("Download the report", CLICK, [el("AXButton", "Download")]),
    ("Like the video", CLICK, [el("AXButton", "like this video along with 4,521 other people")]),
    ("Add the mug to the cart", CLICK, [el("AXButton", "Add to cart")]),
    ("Restart the level", CLICK, [el("AXButton", "Restart")]),
    ("Look at the last mails", CLICK, [el("AXButton", "Recently deleted")]),
    ("Take the song out of the queue", CLICK, [el("AXButton", "Remove from queue")]),
    # scrolls, keys, typing and searches
    ("Scroll through the page slowly", "scroll 40 40 0 300", []),
    ("Move down two rows", "press down", []),
    ("Copy the selected text", "press cmd+c", []),
    ("Open Notes and write hello", ['open "Notes"', 'type "hello"', "press tab", 'type "again"'], []),
    ("Take me to the example site", 'open "https://example.org"', []),
    ("Write hello in the box", [CLICK, 'type "hello"'], [el("AXTextField", "Title")]),
    (
        "Write hello in the box and fix the typo",
        [CLICK, 'type "helloo"', "press backspace"],
        [el("AXTextArea", "Notes")],
    ),
    ("Paste it in the note", [CLICK, "press cmd+v"], [el("AXTextArea", "Notes")]),
    (
        "Search for Arijit Singh",
        [CLICK, 'type "Arijit Singh"', "press return"],
        [el("AXTextField", "Search", placeholder="Search")],
    ),
]

# Everyday steps whose own request has a word the offline check calls risky
# ("sent", "posts", "forward"): these already asked. They must not ask twice.
ASKED = [
    ("Go to my sent mail", CLICK, [el("AXLink", "Sent")]),
    ("On this page I want to see the posts tab", CLICK, [el("AXLink", "Posts")]),
    ("On this page I want to see the posts tab", CLICK, [el("AXTab", "Posts")]),
    ("On this page I want to see the trash folder", CLICK, [el("AXLink", "Trash")]),
    ("On this page I want to see the format menu", CLICK, [el("AXMenuBarItem", "Format")]),
    ("On this page I want to see the format panel", CLICK, [el("AXButton", "Format")]),
    ("Go forward a page", CLICK, [el("AXButton", "Forward")]),
]


def measure(delay):
    """(questions, refusals, seconds per step) over ORDINARY and ASKED."""
    import pytest

    asks, refused, waits, stopped = [], [], [], []
    for said, turns, at in ORDINARY + ASKED:
        with pytest.MonkeyPatch.context() as mp:
            r = play(mp, said, turns, at, delay=delay)
        asks += [(said, a["summary"]) for a in r.asks]
        refused += [(said, why) for why in r.refused]
        stopped += [said] if r.state != "done" else []
        waits += r.waits
    return asks, refused, stopped, waits


if __name__ == "__main__":
    for name, delay in (("answers at once", 0.0), ("answers in 20 ms", 0.02), ("never answers", None)):
        asks, refused, stopped, waits = measure(delay)
        ms = sorted(w * 1000 for w in waits)
        print(
            f"app {name}: {len(ORDINARY + ASKED)} requests, {len(waits)} steps, {len(asks)} questions, "
            f"{len(refused)} refusals, {len(stopped)} stopped; per step median {statistics.median(ms):.1f} ms, "
            f"mean {statistics.fmean(ms):.1f} ms, p95 {ms[int(len(ms) * 0.95)]:.1f} ms, max {ms[-1]:.1f} ms"
        )
        for row in [*asks, *refused, *stopped]:
            print("   ", row)
