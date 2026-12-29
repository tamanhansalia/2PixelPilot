"""Typing after `open "Notes"` in Drive goes to Notes, or nowhere. The text went
to whatever app was in front: the one before it while Notes was launching, or
one that came forward by itself. Ideas from Freefall's keys_elsewhere. Fake
app, no model."""

import pytest

from drive_steps import CLICK, SAFARI, el, play
from pixelpilot.server import dispatch

OPEN, TYPE = 'open "Notes"', 'type "hello"'
SAID = "Write hello in Notes"


@pytest.fixture(autouse=True)
def short_wait(monkeypatch):
    monkeypatch.setattr(dispatch, "FOCUS_REPORT_LAG_S", 0.3)


@pytest.mark.parametrize("line", [TYPE, "press tab", "hold a"])
def test_keys_do_not_go_to_another_app(monkeypatch, line):
    r = play(monkeypatch, SAID, [OPEN, line], fronts=["Slack"])
    assert r.lines == [OPEN] and r.asks == [] and r.state == "done"


def test_the_planner_hears_which_app_is_in_front(monkeypatch):
    seen = []
    log = dispatch.SessionBrain._stop_on_refused

    def heard(self, cmd, why):
        seen.append(why)
        return log(self, cmd, why)

    monkeypatch.setattr(dispatch.SessionBrain, "_stop_on_refused", heard)
    play(monkeypatch, SAID, [OPEN, TYPE], fronts=["Slack"])
    assert "Slack is in front, not Notes" in seen[0]
    assert "open" in dispatch.recoverable("other_app_in_front: x", "drive")


def test_a_slow_launch_is_waited_for(monkeypatch):
    r = play(monkeypatch, SAID, [OPEN, TYPE], fronts=["Safari", "Safari", "Notes"])
    assert r.lines == [OPEN, TYPE]
    # Not in the list of running apps yet: only the app before it is held against it.
    r = play(monkeypatch, SAID, [OPEN, TYPE], fronts=["Safari", "Safari", "Notes"], named=False)
    assert r.lines == [OPEN, TYPE]
    r = play(monkeypatch, SAID, [OPEN, TYPE], fronts=["Safari"], named=False)
    assert r.lines == [OPEN]


def test_it_refuses_once_and_then_trusts_the_planner(monkeypatch):
    # A launcher's panel takes the keys and never comes to the front.
    r = play(monkeypatch, SAID, ['open "Raycast"', TYPE, TYPE], fronts=["Safari"])
    assert r.lines == ['open "Raycast"', TYPE] and r.state == "done"


@pytest.mark.parametrize(
    "opened, front, named",
    [
        ("Notes", "Notes", True),
        ("Chrome", "Google Chrome", True),
        ("Visual Studio Code", "Code", True),
        ("Kalender", "Calendar", False),  # asked for by another name, and not the app before it
    ],
)
def test_the_app_that_was_opened_gets_the_keys(monkeypatch, opened, front, named):
    r = play(monkeypatch, SAID, [f'open "{opened}"', TYPE], fronts=[front], named=named)
    assert r.lines == [f'open "{opened}"', TYPE] and r.asks == []


@pytest.mark.parametrize("between", [CLICK, "press cmd+tab", "press cmd+space", 'open "https://example.org"'])
def test_a_line_that_may_lead_to_another_app_ends_it(monkeypatch, between):
    turns = [OPEN, between, TYPE]
    slack = {**SAFARI, "frontmost_app": "Slack"}
    r = play(monkeypatch, SAID, turns, [el("AXTextField", "Message")], fronts=["Slack"], state=slack, named=False)
    assert r.lines == turns
    r = play(monkeypatch, SAID, [OPEN, "press return", TYPE], fronts=["Notes", "Slack"])
    assert r.lines == [OPEN, "press return", TYPE]


def test_nobody_answers_and_it_types_as_before(monkeypatch):
    r = play(monkeypatch, SAID, [OPEN, TYPE], fronts=["Slack"], delay=None)
    assert r.lines == [OPEN, TYPE] and max(r.waits) < 0.6


def test_private_mode_and_other_requests_are_not_asked(monkeypatch):
    r = play(monkeypatch, SAID, TYPE)
    assert [-1, -1] not in r.queries and r.lines == [TYPE]
    r = play(monkeypatch, SAID, [OPEN, "scroll 40 40 0 300", TYPE], fronts=["Notes"])
    assert r.lines == [OPEN, "scroll 40 40 0 300", TYPE]
