"""A search stops asking where nothing can go wrong, and keeps asking where
something can: typing into a search box while the page beside it moves, and
Return in it for "play X". Only fake screens and a test WebSocket."""

import asyncio
from types import SimpleNamespace as NS

import pytest

from pixelpilot.brain import loop
from pixelpilot.brain.loop import Brain
from pixelpilot.server.dispatch import WireGate
from pixelpilot.server.progress import TTL_S, Progress
from test_named_targets import BODY, DELETE, SEARCH, drive


def looker(answers, moving, acted=True):
    """A Brain with only what `_field_at` uses. `answers(n)` is the client's
    n-th answer; `moving` says whether the screen near the point changed."""
    seen = []

    async def locate(x, y, rows=False):
        seen.append((x, y))
        return answers(len(seen))

    brain = NS(ring=NS(seq=1), locate=locate, _acted_since_look=acted, _stopping=lambda: False)
    brain._moved_near = lambda seq, x, y: moving(len(seen))
    return brain, seen


def field_at(answers, moving, acted=True):
    async def run():
        brain, seen = looker(answers, moving, acted)
        # Measure the polling budget, independent of scheduler contention.
        elapsed = 0.0

        async def tick(delay):
            nonlocal elapsed
            elapsed += delay

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(loop, "time", NS(monotonic=lambda: elapsed))
            patch.setattr(loop, "asyncio", NS(sleep=tick))
            els = await Brain._field_at(brain, 5, 5, quiet_s=0.08, same_s=0.16, cap_s=0.4)
        return els, elapsed, len(seen)

    return asyncio.run(run())


def test_the_same_field_is_known_while_the_screen_around_it_moves():
    els, took, _ = field_at(lambda n: [SEARCH], lambda n: True)
    assert els == [SEARCH] and 0.15 <= took < 0.39


def test_a_still_screen_answers_sooner_and_as_before():
    els, took, _ = field_at(lambda n: [SEARCH], lambda n: False)
    assert els == [SEARCH] and took < 0.16
    # Nothing acted since the last look: one question, no wait.
    els, took, looks = field_at(lambda n: [SEARCH], lambda n: False, acted=False)
    assert els == [SEARCH] and looks == 1 and took < 0.08


@pytest.mark.parametrize(
    "answers",
    [
        lambda n: [dict(SEARCH, y=n)],  # the field moves with the page
        lambda n: [dict(SEARCH, label=f"Field {n}")],  # another field each time
        lambda n: [SEARCH] if n % 2 else [],  # not always there
        lambda n: [DELETE],  # not a text field: only a still screen will do
        lambda n: [],
    ],
)
def test_anything_else_on_a_moving_screen_is_not_known(answers):
    els, took, _ = field_at(answers, lambda n: True)
    assert els == [] and took >= 0.39


def looks(task, asked=None, rows=1, now=100.0):
    s = NS(clock=NS(now=lambda: now), recent_work=NS(asked_t=asked))
    return Progress._looks_up(s, task, [None] * rows)


@pytest.mark.parametrize("task", ["Play the song Riptide", "play riptide on youtube", "Show me videos of Paris"])
def test_a_request_that_looks_something_up(task):
    assert looks(task)


@pytest.mark.parametrize(
    "task",
    [
        "Send Maya the song Riptide", "Play Riptide and post it", "Watch this and delete it", "Buy the album Riptide",
        "Tell Maya I am late", "Riptide",
    ],
)  # fmt: skip
def test_a_request_that_does_not(task):
    assert not looks(task)


def test_a_short_answer_counts_only_right_after_the_apps_own_question():
    assert looks("Riptide", asked=95.0)
    assert not looks("Riptide", asked=100.0 - TTL_S - 1)  # long ago
    assert not looks("Riptide", asked=95.0, rows=0)  # the app or the page changed since
    assert not looks("Send it to Maya", asked=95.0)
    assert not looks(" ".join(["word"] * 13), asked=95.0)


@pytest.mark.parametrize(
    "el,search,ok",
    [
        (SEARCH, False, True),
        (dict(SEARCH, role="AXComboBox", label="Search"), False, True),
        # A name with a word for sending in it: only for a request that says "search".
        (dict(SEARCH, label="Search or post", placeholder="Search or post"), False, False),
        (dict(SEARCH, label="Message #search", placeholder=""), False, False),
        (dict(BODY, label="Search"), False, False),  # Return in a text area can send
        (dict(DELETE, title="Search"), False, False),
    ],
)
def test_the_fields_return_may_run_in(el, search, ok):
    gate = NS(work=NS(search=search, looks=True))
    assert WireGate.searches_in(gate, el) is ok
    gate.work.looks = False
    assert not WireGate.searches_in(gate, el)


@pytest.mark.parametrize(
    "title,label,asked",
    [
        ("Play the song Riptide.", "Search", 0),
        ("Play the song Riptide.", "Message Maya", 1),
        ("Send Maya the song Riptide.", "Search", 1),
    ],
)
def test_return_after_play(monkeypatch, title, label, asked):
    script = ['click 22 10\ntype "Riptide"\npress return\n', 'done "Two results"\n']
    field = dict(SEARCH, label=label, placeholder=label)
    posted, asks, state, _ = asyncio.run(drive(monkeypatch, script, title, [field], {"press return": "blue"}))
    assert state == "done" and "press return" in [line for line, _ in posted]
    assert len(asks) == asked, [a["summary"] for a in asks]
