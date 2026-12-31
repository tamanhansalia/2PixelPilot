"""Drive on the full screen has no element table. A line that would ask only
because nothing names what it lands on is looked at again: the client says
what is under the point (ax.query with `at`), and a checkbox or a text field no longer
asks while button "Delete" still does. Only fake screens and a test WebSocket.
"""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

import brain_host
from pixelpilot.commands import parse_line
from pixelpilot.decide.local import LocalDecider
from pixelpilot.providers.fake import FakeProvider
from pixelpilot.safety.gate import SafetyGate
from pixelpilot.server.session import Session
from test_instant import ack, client, page_moved, send
from test_scroll_context import STATE, session

CHECKBOX = dict(role="AXCheckBox", x=10, y=20, w=12, h=12)
DELETE = dict(role="AXButton", title="Delete", x=60, y=20, w=14, h=12)
SEARCH = dict(role="AXTextField", label="Search mail", placeholder="Search mail", x=10, y=4, w=60, h=12)
BODY = dict(role="AXTextArea", label="Message Body", x=10, y=40, w=100, h=40)


def gate():
    return SafetyGate(LocalDecider(), live=True, mode="mutating", confirmations=True, platform="macos")


async def verdict(task, line, targets, **kw):
    return await gate().assess(parse_line(line), None, f"Task: {task}\nRecent: ", targets=targets, **kw)


@pytest.mark.parametrize(
    "task,line,targets,picks,action",
    [
        # The task's words decide a pixel click, named or not ...
        ("Select all and delete it", "click 15 25", [], False, "confirm"),
        ("Select all and delete it", "click 15 25", [CHECKBOX], False, "confirm"),
        # ... unless the line only picks: then its own words and its target's.
        ("Select all and delete it", "click 15 25", [CHECKBOX], True, "allow"),
        ("Delete mail from Stripe", 'type "from:stripe"', [SEARCH], True, "allow"),
        ("Reply to Maya with thanks", 'type "Thanks Maya"', [BODY], True, "allow"),
        # A target whose own name is risky asks either way.
        ("Select all and delete it", "click 67 25", [DELETE], True, "confirm"),
        ("Tidy the list", "click 15 25", [dict(CHECKBOX, title="Delete everything")], True, "confirm"),
        # Return and Space are never a line that only picks.
        ("Reply to Maya with thanks", "press return", [BODY], True, "confirm"),
        (
            "Reply to Maya with thanks",
            "press space",
            [dict(role="AXButton", title="Send", x=1, y=1, w=9, h=9)],
            True,
            "confirm",
        ),
    ],
)
def test_a_line_that_only_picks_is_scored_by_its_own_words(monkeypatch, task, line, targets, picks, action):
    brain_host.as_brain_host(monkeypatch, "macos")
    v = asyncio.run(verdict(task, line, targets, picks=picks))
    assert v.action == action


def test_picks_never_lifts_an_always_ask(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "macos")
    v = asyncio.run(
        verdict("Sign in", 'type "hunter2"', [dict(role="AXSecureTextField", x=1, y=1, w=50, h=10)], picks=True)
    )
    assert v.action == "confirm" and v.force


CONTROLS = {"AXCheckBox", "AXButton", "AXTextField", "AXTextArea", "AXSearchField", "AXLink", "AXSecureTextField"}


def chain_at(elements, x, y):
    """A client's answer for one point: the listed elements that hold it,
    innermost (smallest) first, up to and including the first control."""
    hits = [e for e in elements if e["x"] <= x < e["x"] + e["w"] and e["y"] <= y < e["y"] + e["h"]]
    hits.sort(key=lambda e: e["w"] * e["h"])
    out = []
    for e in hits:
        out.append(e)
        if e["role"] in CONTROLS:
            break
    return out


def test_elements_at_names_controls_only_and_fails_closed():
    async def run():
        s = session()
        s.local = False  # an app client, as over the WebSocket
        f = s.ring.newest()
        s.capabilities = {"ax.query", "ax.at"}
        text_on_button = dict(role="AXStaticText", value="Delete", x=62, y=22, w=10, h=8)
        row = dict(role="AXRow", x=0, y=82, w=120, h=12)
        text_in_row = dict(role="AXStaticText", value="Team offsite", x=30, y=84, w=40, h=8)
        text_in_body = dict(role="AXStaticText", value="Please delete the draft", x=12, y=42, w=80, h=8)
        password = dict(role="AXSecureTextField", title="never sent on", x=10, y=100, w=60, h=12)
        listed = [CHECKBOX, DELETE, text_on_button, row, text_in_row, BODY, text_in_body, password]
        asked = []

        async def answer(x, y, **change):
            asked.append((x, y))
            return {"at": [x, y], "frame": [f.width, f.height], "elements": chain_at(listed, x, y)} | change

        s.ax_at = answer
        assert [e["role"] for e in await s.elements_at(15, 25)] == ["AXCheckBox"]
        assert asked == [(15, 25)]
        # A button's text is the innermost element: the button, then its words (both are checked).
        got = await s.elements_at(65, 25)
        assert [(e["role"], e.get("title") or e.get("value")) for e in got] == [
            ("AXButton", "Delete"),
            ("AXStaticText", "Delete"),
        ]
        assert await s.elements_at(61, 21) == [dict(DELETE)]
        # Text in a row is not a control: a row acts on its own, and can hold
        # a control that shows only under the pointer.
        assert await s.elements_at(40, 87) == [] and await s.elements_at(5, 87) == []
        # Text in a text area is what the user wrote, not a label.
        assert [e["role"] for e in await s.elements_at(20, 45)] == ["AXTextArea"]
        assert await s.elements_at(125, 5) == []  # the client found nothing there
        # A password field by role and frame only.
        assert await s.elements_at(20, 105) == [dict(role="AXSecureTextField", x=10, y=100, w=60, h=12)]

        # A paragraph in a text area is its text too, whatever lies in between.
        paragraph = dict(role="AXGroup", x=11, y=41, w=90, h=10)

        async def rich(x, y):
            return {"at": [x, y], "frame": [f.width, f.height], "elements": [text_in_body, paragraph, BODY]}

        s.ax_at = rich
        assert await s.elements_at(20, 45) == [dict(BODY)]

        async def empty_line(x, y):
            return {"at": [x, y], "frame": [f.width, f.height], "elements": [paragraph, BODY]}

        s.ax_at = empty_line
        assert await s.elements_at(20, 45) == [dict(BODY)]

        # Something of its own between the text and a button: the click is not the button's.
        group = dict(role="AXGroup", label="Remove", x=61, y=21, w=12, h=10)

        async def nested(x, y):
            return {"at": [x, y], "frame": [f.width, f.height], "elements": [text_on_button, group, DELETE]}

        s.ax_at = nested
        assert await s.elements_at(65, 25) == []

        # A bare group right under the point, inside a button: not the button's either.
        async def bare(x, y):
            return {"at": [x, y], "frame": [f.width, f.height], "elements": [group, DELETE]}

        s.ax_at = bare
        assert await s.elements_at(65, 25) == []

        # Fail closed: an answer for another point or frame size, an element
        # that does not hold the point, a malformed one, no answer, an error.
        for change in (
            {"at": [16, 25]},
            {"at": None},
            {"frame": [f.width + 1, f.height]},
            {"elements": [DELETE]},
            {"elements": [CHECKBOX, "junk"]},
            {"elements": [dict(CHECKBOX, w=0)]},
            {"elements": [dict(role="AXCheckBox")]},
            {"elements": "AXCheckBox"},
        ):

            async def wrong(x, y, change=change):
                return await answer(x, y, **change)

            s.ax_at = wrong
            assert await s.elements_at(15, 25) == [], change
        s.ax_at = AsyncMock(return_value=None)
        assert await s.elements_at(15, 25) == []
        s.ax_at = AsyncMock(side_effect=RuntimeError("client gone"))
        assert await s.elements_at(15, 25) == []
        # Never asked: a client that lists elements but cannot answer one
        # point, a session with element tables, a point that is no pixel.
        s.ax_at = AsyncMock(return_value=None)
        s.capabilities = {"ax.query"}
        assert await s.elements_at(15, 25) == []
        s.capabilities = {"ax.query", "ax.at"}
        s.target_app = "Notes"
        assert await s.elements_at(15, 25) == []
        s.target_app = None
        assert await s.elements_at(15.5, 25) == [] and await s.elements_at(True, 25) == []
        s.ax_at.assert_not_awaited()

    asyncio.run(run())


async def drive(monkeypatch, script, title, elements, moves, capability=True):
    """One typed request in Drive with a scripted planner and a client that
    answers ax.query for one point from `elements`. Returns (lines posted,
    questions asked, the task's final state, the points asked about)."""
    planner = FakeProvider(script=script, chunk=500)
    planner.name = "chatgpt:test"
    planner.close_after_done = True
    monkeypatch.setattr(Session, "warm_provider", AsyncMock())
    monkeypatch.setattr(Session, "planner", lambda *args: planner)
    posted, asks, queries = [], [], []
    async with client("drive", provider="chatgpt:test", decider="local") as (ws, s):
        # A client that lists elements; one that also answers a single point.
        s.capabilities.add("ax.query")
        if capability:
            s.capabilities.add("ax.at")
        await send(ws, "memory.set", text="enabled")
        await send(ws, "client.state", **STATE)
        await page_moved(ws, s, "gray")
        await send(ws, "input.text.append", text=title)
        async with asyncio.timeout(15):
            while True:
                ev = json.loads(await ws.recv())
                kind, d = ev["type"], ev["data"]
                if kind == "ax.query" and "at" not in d:  # is a dialog left open?
                    await send(ws, "ax.result", query_id=d["query_id"], elements=[], frame=[128, 96])
                elif kind == "ax.query":
                    queries.append(d["at"])
                    f = s.ring.newest()
                    await send(
                        ws,
                        "ax.result",
                        query_id=d["query_id"],
                        app="Mail",
                        elements=chain_at(elements, *d["at"]),
                        frame=[f.width, f.height],
                        at=d["at"],
                    )
                elif kind == "confirm.request":
                    asks.append(d)
                    await send(ws, "confirm.reply", confirm_id=d["confirm_id"], approved=True)
                elif kind == "computer.commands":
                    for c in d["cmds"]:
                        posted.append((c["line"], bool(c.get("confirmed"))))
                        await ack(ws, c)
                        if c["line"] in moves:
                            await page_moved(ws, s, moves[c["line"]])
                elif kind == "task.updated" and d.get("title") == title and d["state"] in ("done", "stopped"):
                    await s.job
                    return posted, asks, d["state"], queries


@pytest.mark.parametrize("named", [True, False])
def test_select_all_and_delete_asks_once_at_the_delete_button(monkeypatch, named):
    script = ["click 15 25\n", "click 67 25\n", 'done "Moved the selected conversations to Trash"\n']
    moves = {"click 15 25": "green", "click 67 25": "purple"}
    posted, asks, state, queries = asyncio.run(
        drive(monkeypatch, script, "Select all and delete it.", [CHECKBOX, DELETE], moves, capability=named)
    )
    assert state == "done"
    assert [line for line, _ in posted if line.startswith("click")] == ["click 15 25", "click 67 25"]
    if named:
        # The checkbox only picks; the change itself asks, by name.
        assert posted[0] == ("click 15 25", False) and ("click 67 25", True) in posted
        assert len(asks) == 1 and 'button "Delete"' in asks[0]["summary"]
        assert queries == [[15, 25], [67, 25]]
    else:
        # A client that cannot say what is at a point: every click asks, as before.
        assert len(asks) == 2 and not queries


def test_a_click_nobody_can_name_still_asks(monkeypatch):
    # The client answers, but lists no control under either point.
    script = ["click 15 25\n", "click 67 25\n", 'done "Moved the selected conversations to Trash"\n']
    moves = {"click 15 25": "green", "click 67 25": "purple"}
    row = dict(role="AXRow", x=0, y=15, w=120, h=20)
    posted, asks, state, queries = asyncio.run(drive(monkeypatch, script, "Select all and delete it.", [row], moves))
    assert state == "done" and len(asks) == 2 and len(queries) == 2


@pytest.mark.parametrize("label,asked", [("Search mail", 0), ("Message #search", 1), ("To", 1)])
def test_return_in_a_search_box_this_task_typed_into(monkeypatch, label, asked):
    script = ['click 22 10\ntype "NSE"\npress return\n', 'done "Two matches"\n']
    field = dict(SEARCH, label=label, placeholder=label)
    posted, asks, state, queries = asyncio.run(
        drive(monkeypatch, script, "Search N S E.", [field], {"press return": "blue"})
    )
    assert state == "done" and [line for line, _ in posted][:3] == ["click 22 10", 'type "NSE"', "press return"]
    assert len(asks) == asked
    assert queries  # the field under the click was looked up, not guessed


def test_only_a_change_around_the_point_counts_while_the_client_looks():
    from types import SimpleNamespace as NS

    from pixelpilot.brain.loop import Brain

    def moved(frames, seq=5, x=300, y=200):
        ring = NS(latest=lambda n: frames)
        return Brain._moved_near(NS(ring=ring), seq, x, y)

    caret = NS(seq=6, changed=True, meta={"changed_rect": [900, 130, 4, 20]})  # blinking in another field
    toolbar = NS(seq=7, changed=True, meta={"changed_rect": [320, 170, 400, 44]})
    assert not moved([caret])
    assert moved([caret, toolbar])  # what the click lands on may have changed
    assert not moved([NS(seq=5, changed=True, meta={"changed_rect": [0, 0, 1280, 800]})])  # not after the look
    assert not moved([NS(seq=6, changed=False, meta={})])  # a heartbeat
    assert moved([NS(seq=6, changed=True, meta={})])  # where it changed is unknown
