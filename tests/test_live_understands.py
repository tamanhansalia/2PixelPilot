"""Live acts on what was meant: the right element for the words, one run per
request, and no question before an ordinary search or opening a list row.

Each case was seen with gemini-live-1 on the screen suite's pages: "Star the
email from Maya" clicked the sidebar's "Starred", a search was typed twice
("RiptideRiptide"), and every search stopped to ask before Return."""

import asyncio
import time
from types import SimpleNamespace

import pytest

from pixelpilot.capture.ring import FrameRing
from pixelpilot.clock import SessionClock
from pixelpilot.live.agent import ALREADY_RAN, LiveAgent
from pixelpilot.live.base import LiveEvent
from pixelpilot.live.resolve import Resolver, match_ax
from pixelpilot.server.dispatch import WireGate
from pixelpilot.server.progress import Heard
from pixelpilot.server.session import Session


def el(role, name="", x=0, y=0, w=80, h=20, **more):
    key = "value" if role == "AXStaticText" else "title"
    return {"role": role, "x": x, "y": y, "w": w, "h": h, **({key: name} if name else {}), **more}


def mail_row(y, who, subject):
    return [
        el("AXRow", x=250, y=y, w=1000, h=40),
        el("AXCheckBox", x=270, y=y + 10, w=18, h=18),
        el("AXButton", "Not starred", x=300, y=y + 8, w=20, h=24),
        el("AXStaticText", who, x=340, y=y + 10, w=100),
        el("AXStaticText", subject, x=540, y=y + 10, w=200),
    ]


MAIL = [
    el("AXTextField", "Search mail", x=300, y=120, w=600),
    el("AXLink", "Starred", x=0, y=280, w=240, h=32),
    *mail_row(300, "Stripe", "Your invoice is ready"),
    *mail_row(340, "Maya Chen", "Team offsite agenda"),
    *mail_row(380, "GitHub", "Pull request merged"),
]
VIDEOS = [
    el("AXLink", "Videos home", x=10, y=120, w=190, h=24),
    el("AXComboBox", "Search", x=370, y=113, w=500, h=38, value="Riptide"),
    el("AXButton", "Search", x=867, y=112, w=60, h=40),
    el("AXLink", "Riptide (Official Music Video)", x=222, y=208, w=1040, h=168),
    el("AXLink", "Riptide - Lyrics", x=222, y=390, w=1040, h=168),
    el("AXLink", "Riptide (Live at the Garden)", x=222, y=572, w=1040, h=168),
]


def place(target, els, **kw):
    m = match_ax(target, els, **kw)
    return m and (m[0]["x"], m[0]["y"])


def test_a_control_is_found_by_the_words_of_its_row():
    assert place("star for Maya Chen", MAIL) == (300, 348)
    assert place("checkbox for GitHub", MAIL) == (270, 390)
    assert place("Maya Chen Team offsite agenda", MAIL) == (250, 340)


def test_counting_a_list_counts_its_rows_or_cards():
    assert place("second email", MAIL) == (250, 340)
    assert place("last message", MAIL) == (250, 380)
    assert place("second result", VIDEOS) == (222, 390)
    assert match_ax("fifth email", MAIL) is None


def test_part_of_a_word_is_only_a_guess():
    c, score = match_ax("star button", MAIL)
    assert score < 0.75  # "Starred": the grounder looks first
    assert match_ax("Starred", MAIL)[1] == 1.0


def test_the_name_alone_wins_over_a_longer_one():
    els = [el("AXTextArea", "Reply to Maya Chen", y=10), el("AXButton", "Reply", y=90)]
    assert place("Reply", els) == (0, 90)


def test_what_is_typed_into_is_a_field():
    els = [el("AXButton", "Search", y=10), el("AXTextField", "Search", y=11)]
    assert place("Search", els, field=True) == (0, 11)
    assert place("Search", VIDEOS, field=True) == (370, 113)


class Grounder:
    name = "g"

    def __init__(self, point, delay=0.0):
        self.point, self.delay, self.asked = point, delay, []

    async def locate(self, target, frame):
        self.asked.append(target)
        await asyncio.sleep(self.delay)
        return self.point


def find(target, els, grounder, **kw):
    async def ax():
        return els

    return asyncio.run(Resolver(ax, grounder, lambda: object()).find(target, **kw))


def test_a_guess_is_checked_on_the_screen_and_a_name_is_not():
    g = Grounder((310, 360))
    assert (find("star icon next to Maya", MAIL[:2], g).x, g.asked) == (310, ["star icon next to Maya"])
    g = Grounder((1, 1))
    f = find("Starred", MAIL, g)
    assert (f.via, g.asked) == ("ax", [])


def test_a_guess_still_counts_when_the_grounder_finds_nothing():
    assert find("star", MAIL, Grounder(None)).via == "ax"
    assert find("star", MAIL, None).via == "ax"


def test_the_grounder_looks_while_the_names_are_asked_again():
    t0 = time.perf_counter()
    assert find("purple thing", MAIL, Grounder((5, 5), delay=0.4), wait_s=1.5).x == 5
    assert time.perf_counter() - t0 < 1.2  # not 1.5 s of asking, then 0.4 s of looking


def agent(ran):
    from contextlib import contextmanager

    @contextmanager
    def live_turn():
        yield True

    async def act(lines):
        ran.extend(lines)
        return [f"{lines[0]} (ok)"]

    async def emit(*a, **k):
        pass

    s = SimpleNamespace(ring=FrameRing(), clock=SessionClock(), live_act=act, live_turn=live_turn, emit=emit)
    a = LiveAgent(s, SimpleNamespace(name="x", max_fps=1.0), None, None)

    async def same(line, typed_next=False):
        return line, None

    a._resolve_line = same
    return a


def test_the_same_act_runs_once_for_one_request():
    async def run():
        ran = []
        a = agent(ran)
        lines = ["click 1 1", 'type "Riptide"', "press enter"]
        assert (await a.tool_act(lines)).get("note") is None
        again = await a.tool_act(lines)
        assert (len(ran), again["note"], again["ok"]) == (3, ALREADY_RAN, True)
        await a._on_event(LiveEvent("activity", active=True))  # "once more, please"
        await a.tool_act(lines)
        assert len(ran) == 6

    asyncio.run(run())


@pytest.mark.parametrize("line", ["scroll 5 5 0 5", "press down"])
def test_going_on_down_a_page_is_no_repeat(line):
    async def run():
        ran = []
        a = agent(ran)
        await a.tool_act([line])
        await a.tool_act([line])
        assert len(ran) == 2

    asyncio.run(run())


def test_an_act_that_failed_may_be_tried_again():
    async def run():
        ran = []
        a = agent(ran)
        real = a.s.live_act

        async def fails(lines):
            return ["click 1 1 (error: stale_target)"]

        a.s.live_act = fails
        assert not (await a.tool_act(["click 1 1"]))["ok"]
        a.s.live_act = real
        await a.tool_act(["click 1 1"])
        assert ran == ["click 1 1"]

    asyncio.run(run())


def searches(said, name="Search mail", role="AXTextField"):
    gate = WireGate.__new__(WireGate)
    gate.work = None
    s = SimpleNamespace(recent_work=SimpleNamespace(asked_t=None), clock=SessionClock())
    gate.heard = Heard(s, said) if said else None
    return gate.searches_in({"role": role, "title": name})


def test_return_searches_when_the_user_asked_for_a_search():
    assert searches("Search for invoice") and searches("Play the song Riptide.")
    assert not searches("")  # nothing heard: ask, as before
    assert not searches("Search for Bob and send it to him")
    assert not searches("Search for old mail / Delete all of it")
    assert not searches("Search for invoice", name="Message #search")
    assert not searches("Search for invoice", role="AXTextArea")


def chain(*els):
    return [(e, [e[k] for k in "xywh"]) for e in els]


def test_a_list_row_is_called_by_the_words_under_the_point():
    row = el("AXRow", x=0, y=0, w=900, h=40)
    named = Session.row_at(chain(el("AXStaticText", "Send money to Bob"), el("AXGroup"), row))
    assert (named["role"], named["title"]) == ("AXRow", "Send money to Bob")
    assert Session.row_at(chain(row)) is None  # an empty spot: nothing says what it does
    assert Session.row_at(chain(el("AXStaticText", "➤"), row)) is None  # an icon can be anything
    assert Session.row_at(chain(el("AXStaticText", "Send"), el("AXGroup"))) is None  # no list row


@pytest.mark.parametrize("rows", [False, True])
def test_only_live_after_the_user_spoke_names_rows(rows):
    async def run():
        s = Session.__new__(Session)
        s.target_app, s.local, s.capabilities = None, False, {"ax.at"}
        s.ring = SimpleNamespace(newest=lambda: SimpleNamespace(width=1280, height=831))
        els = [el("AXStaticText", "Maya Chen", w=80, h=20), el("AXRow", w=900, h=40)]

        async def ax_at(x, y):
            return {"at": [x, y], "frame": [1280, 831], "elements": els}

        s.ax_at = ax_at
        assert bool(await s.elements_at(5, 5, **({"rows": True} if rows else {}))) is rows

    asyncio.run(run())
