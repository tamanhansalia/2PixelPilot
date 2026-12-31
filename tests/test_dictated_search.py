"""Voice corrections, planner suggestions, and literal searches. No real audio or app input."""

import asyncio

import pytest

import brain_host
from pixelpilot.audio import steering
from pixelpilot.commands import parse_line
from pixelpilot.server.progress import Progress
from test_bulk_steps import drive, picture, planner, show
from test_hands_free_countdown import offline  # noqa: F401 (fixture)
from test_hands_free_steering import corrected, drive_client, finished, prompt, spoken_task
from test_instant import client, send
from test_scroll_context import STATE, session


@pytest.mark.parametrize("said", ["I mean LQT.", "I mean, B, R, D.", "I meant, T E R N.", "Correction: FP-29."])
def test_an_explicit_spelling_interrupts_the_wrong_task(said):
    assert steering.corrects(said)


@pytest.mark.parametrize("said", ["I mean, it's good.", "I mean it.", "Correction factors.", "Stop.", "I said stop."])
def test_small_talk_and_stopping_are_not_spelling_corrections(said):
    assert not steering.corrects(said)


@pytest.mark.parametrize(
    "task, query",
    [
        ("Search for XYC", "XYC"),
        ("Look up FP-29.", "FP-29"),
        ("Search for X, Y, C. Correction: I mean, X Y Z.", "XYZ"),
        ("Search for L Q T. Correction: I meant RMT. Correction: No, I meant RMP.", "RMP"),
        ("Change that search to B, R, D.", "BRD"),
    ],
)
def test_only_the_latest_explicit_identifier_is_suggested_and_allowed(task, query):
    work = Progress(session(), task)
    assert query in work.hint
    assert "as LQT" not in work.hint
    if query == "XYZ":
        assert "as XYC" not in work.hint
    assert work.before(parse_line('type "OTHER"'), None)
    assert work.before(parse_line('type #1 "OTHER"', elements={1: {"role": "AXTextField"}}), None)
    assert work.before(parse_line("press return"), None)
    assert work.before(parse_line('done "Found it."'), None)
    assert not work.before(parse_line('say "Could you spell the code?"'), None)
    correct = parse_line(f'type "{query}"')
    assert not work.before(correct, None)
    work.delivered(correct, None)
    assert not work.before(parse_line("press return"), None)


@pytest.mark.parametrize(
    "task",
    [
        'Search for "C, A, T".',
        "Search for C A T with spaces.",
        "Search for LQT and then look up FP-29.",
        "Search for L Q T. I meant BKT.",
        "Search for L Q T and compare to C A T.",
        "Search for L Q T. Correction: I meant Arctic Turn Migration.",
        "Change that search to Arctic Turn Migration.",
    ],
)
def test_no_forced_query_for_quotes_explicit_spacing_plain_words_or_compound_tasks(task):
    work = Progress(session(), task)
    assert work.task == task
    assert not work.before(parse_line('type "a different phrase"'), None)
    assert "as LQT" not in work.hint and "as CAT" not in work.hint


def test_drive_blocks_a_planners_guess_and_stale_completion_then_accepts_the_exact_query(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "macos")
    p = planner(
        monkeypatch,
        'click 8 20\ntype "XYZ"\npress return\n',
        'done "Found results for XYZ"\n',
        'type "XYC"\n',
        "press return\n",
        'done "No results for XYC"\n',
    )

    async def run():
        async with client("drive", provider=p.name, decider="local") as (ws, s):
            await send(ws, "client.state", **STATE)
            await show(ws, s, picture("white"))
            frames = {"click 8 20": picture("gray"), 'type "XYC"': picture("yellow"), "press return": picture("green")}
            sent, _, end = await drive(ws, s, "Search for XYC", frames.get)
            assert sent == ["click 8 20", 'type "XYC"', "press return", 'done "No results for XYC"']
            assert end["state"] == "done"

    asyncio.run(run())


def test_real_speech_loop_replans_with_the_latest_spelling(offline, monkeypatch):  # noqa: F811
    brain_host.as_brain_host(monkeypatch, "macos")
    p = planner(monkeypatch, "click 15 25\nclick 40 30\n", 'say "Should I use NLK?"\n')

    async def run():
        async with drive_client() as (ws, s):
            await spoken_task(ws, s, "Search for N, L, C.")
            await corrected(ws, s, "I mean, N L K.")
            title = "Search for N, L, C. Correction: I mean, N L K."
            assert await finished(ws, title) == ['say "Should I use NLK?"']
            revised = prompt(p, 1)
            assert title in revised and "as NLK" in revised
            assert "as NLC" not in revised

    asyncio.run(run())
