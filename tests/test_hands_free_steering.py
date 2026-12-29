"""Hands-free: words said while a task runs stop it or change it, over the real
WebSocket. The planner is scripted and the recognizer returns set lines. No
microphone, model or network."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from pixelpilot.audio import hands_free
from pixelpilot.providers.fake import FakeProvider
from pixelpilot.server.session import Session
from test_hands_free import drive, feed, notices, said, speaking, utterance  # noqa: F401  (drive is a fixture)
from test_hands_free_countdown import gemini_mic, offline  # noqa: F401  (offline is a fixture)
from test_instant import ack, client, page_moved, send, until

TWO_CLICKS = "click 15 25\nclick 40 30\n"


@pytest.fixture
def planner(offline, monkeypatch):  # noqa: F811
    """One planner for the whole session, so a test reads every prompt in order."""
    p = FakeProvider(script=[TWO_CLICKS, 'done "Opened the blue one"\n'], chunk=500)
    p.name, p.close_after_done = "chatgpt:test", True
    monkeypatch.setattr(Session, "planner", lambda *args: p)
    return p


def prompt(planner, n):
    return "\n".join(m.content for m in planner.calls[n]["messages"])


def hears(s, *lines):
    s.live.recognizer.transcribe = AsyncMock(side_effect=list(lines))


async def spoken_task(ws, s, text="Open the red one."):
    """A spoken request whose first click ran and whose second one is on its way."""
    await s.live_start(hands_free.PROVIDER)
    hears(s, text)
    await utterance(s)
    first = (await until(ws, "computer.commands"))["cmds"][0]
    await ack(ws, first)
    await page_moved(ws, s, "green")
    second = (await until(ws, "computer.commands"))["cmds"][0]
    return first, second


async def finished(ws, title):
    """Answer the app's side until this task is done; the command lines that were sent for it."""
    lines = []
    async with asyncio.timeout(3):
        while True:
            event = json.loads(await ws.recv())
            if event["type"] == "computer.commands":
                for cmd in event["data"]["cmds"]:
                    lines.append(cmd["line"])
                    await ack(ws, cmd)
            elif event["type"] == "task.updated" and event["data"]["title"] == title:
                if event["data"]["state"] in ("done", "stopped"):
                    assert event["data"]["state"] == "done"
                    return lines


async def corrected(ws, s, words):
    """Say it; the client then sends its next picture, which a new start waits for."""
    if words:
        hears(s, words)
    await utterance(s)
    await page_moved(ws, s, "blue")


def drive_client(**cfg):
    return client("drive", provider="chatgpt:test", decider="local", stt_early="off", confirmations=False, **cfg)


@pytest.mark.parametrize(
    "words", ["Stop, stop, stop, stop.", "No, stop.", "Wait, stop.", "Stop doing that.", "Stop the task."]
)
def test_every_way_of_saying_stop_stops_the_task(planner, words):
    async def run():
        async with drive_client() as (ws, s):
            await spoken_task(ws, s)
            hears(s, words)
            await utterance(s)
            assert s.live is None and not s.turn_busy()  # as at "Stop"
            assert (await until(ws, "task.updated", state="stopped"))["title"] == "Open the red one."
            assert len(planner.calls) == 1

    asyncio.run(run())


def test_dont_send_it_stops_the_task_and_listening_goes_on(planner):
    async def run():
        async with drive_client() as (ws, s):
            await spoken_task(ws, s)
            live = s.live
            hears(s, "Open the calendar page.", "No, don't send it.", "Use the draft folder.")
            await utterance(s)
            assert live.waiting == ["Open the calendar page."]
            await utterance(s)
            assert s.live is live and not s.turn_busy() and not live.waiting
            await until(
                ws, "live.transcript", text="Stopped. What was waiting will not start. What should I do instead?"
            )
            await asyncio.sleep(0.1)
            assert len(planner.calls) == 1
            await corrected(ws, s, None)  # what to do instead: about the task that was stopped
            title = "Open the red one. Correction: Use the draft folder."
            await finished(ws, title)
            text = prompt(planner, 1)
            assert title in text and "click 15 25 (ok)" in text

    asyncio.run(run())


@pytest.mark.parametrize("words", ["Stop the timer.", "Pause the music.", "Open the calendar page."])
def test_a_request_of_its_own_still_waits_in_line(planner, words):
    async def run():
        async with drive_client() as (ws, s):
            _, second = await spoken_task(ws, s)
            hears(s, words)
            await utterance(s)
            assert s.live.waiting == [words] and s.turn_busy()
            assert [t.title for t in s.tasks.list()] == ["Open the red one."]
            await ack(ws, second)

    asyncio.run(run())


@pytest.mark.parametrize("words", ["No, the blue one.", "I meant the blue one.", "Open the blue one instead."])
def test_a_correction_changes_the_running_task_at_once(planner, words):
    async def run():
        async with drive_client() as (ws, s):
            await spoken_task(ws, s)
            live = s.live
            hears(s, "Open the calendar page.", words)
            await utterance(s)
            await corrected(ws, s, None)
            # The wrong task ends there: its second click is not answered and nothing follows it.
            stopped = await until(ws, "task.updated", state="stopped")
            assert stopped["title"] == "Open the red one." and stopped["notes"] == [f"Said while it ran: {words}"]
            title = f"Open the red one. Correction: {words}"
            assert (await until(ws, "task.updated", state="active"))["title"] == title
            assert s.live is live and live.waiting == ["Open the calendar page."]
            assert await finished(ws, title) == ['done "Opened the blue one"']
            text = prompt(planner, 1)
            assert title in text and repr(words) in text
            # What ran, and what may have run, so neither is done twice.
            assert "click 15 25 (ok); click 40 30 (sent, no acknowledgement: it may have run)" in text
            # The request that waited starts after the corrected one, not before it.
            await until(ws, "task.updated", state="active", title="Open the calendar page.")
            assert [t.title for t in s.tasks.list()] == ["Open the red one.", title, "Open the calendar page."]

    asyncio.run(run())


def test_no_then_a_pause_then_the_correction(planner):
    async def run():
        async with drive_client() as (ws, s):
            await spoken_task(ws, s)
            hears(s, "No.", "The blue one.")
            await utterance(s)
            assert s.turn_busy() and not s.live.waiting  # a bare no may be for someone else in the room
            await corrected(ws, s, None)
            await finished(ws, "Open the red one. Correction: No. The blue one.")

    asyncio.run(run())


def test_a_bare_no_with_nothing_after_it_does_nothing(planner, monkeypatch):
    monkeypatch.setattr(hands_free, "REST_MS", 40)

    async def run():
        async with drive_client() as (ws, s):
            await spoken_task(ws, s)
            hears(s, "No.")
            await utterance(s)
            await asyncio.sleep(0.15)
            assert s.turn_busy() and not s.live.waiting and not s.live.partial

    asyncio.run(run())


def test_a_send_that_was_on_its_way_counts_as_sent(planner):
    """Stopped between the Return and the app's answer: the corrected request asks before it sends again."""

    async def run():
        async with drive_client() as (ws, s):
            await spoken_task(ws, s)
            brain = s.planning
            brain._sending = ("click", "Mail: button Send", "hello")
            await corrected(ws, s, "No, the blue one.")
            assert [key for _, key in s.last_planned[1]._sent] == [brain._sending]
            assert await finished(ws, "Open the red one. Correction: No, the blue one.")

    asyncio.run(run())


@pytest.mark.parametrize(
    "words,note",
    [
        ("No, archive it instead.", None),
        ("Archive it instead.", None),
        ("Okay, use the blue one instead.", None),
        ("Open the second one, not the first.", "I took that as a no."),
        ("Pause the music.", "I took that as a no."),
        ("Open the calendar.", "Please answer yes or no first."),
    ],
)
def test_a_correction_declines_the_question_and_no_request_vanishes(planner, words, note):
    planner.scripts = ["press cmd+w\n", 'done "Done"\n']

    async def run():
        async with client("drive", provider="chatgpt:test", decider="local", stt_early="off") as (ws, s):
            await s.live_start(hands_free.PROVIDER)
            hears(s, "Close the red one.")
            await utterance(s)
            await until(ws, "confirm.request")
            await corrected(ws, s, words)
            if note is None:
                title = f"Close the red one. Correction: {words}"
                await finished(ws, title)
                assert "waited for the user's yes did not run" in prompt(planner, 1)
            else:
                shown = await until(ws, "live.transcript", role="agent")
                assert shown["text"].startswith(note)
                if "no." in note:
                    await until(ws, "task.updated", state="stopped")
                else:
                    assert s.asking  # not an answer: still open
                assert len(planner.calls) == 1
            assert not s.acted  # the step never went out

    asyncio.run(run())


def test_the_rest_of_a_request_joins_it_while_nothing_has_run(planner):
    planner.scripts, planner.first_token_s = ['done "Written"\n'], 0.4

    async def run():
        async with drive_client() as (ws, s):
            await s.live_start(hands_free.PROVIDER)
            hears(s, "Write an email to John.", "And tell him I will be late.")
            await utterance(s)
            assert s.turn_busy()
            await utterance(s)
            whole = "Write an email to John. And tell him I will be late."
            await finished(ws, whole)
            assert not s.live.waiting and "Correction" not in prompt(planner, len(planner.calls) - 1)

    asyncio.run(run())


@pytest.mark.parametrize("late", ["a step ran", "a long pause"])
def test_the_rest_of_a_request_waits_when_it_comes_too_late(planner, late):
    planner.first_token_s = 0.4 if late == "a long pause" else 0

    async def run():
        async with drive_client() as (ws, s):
            if late == "a step ran":
                await spoken_task(ws, s, "Write an email to John.")
            else:
                await s.live_start(hands_free.PROVIDER)
                hears(s, "Write an email to John.")
                await utterance(s)
                feed(s, 40, loud=False)
            hears(s, "And tell him I will be late.")
            await utterance(s)
            assert s.live.waiting == ["And tell him I will be late."] and s.turn_busy()

    asyncio.run(run())


@pytest.mark.parametrize("what", ["instant command", "task list", "not the user's"])
def test_a_correction_waits_when_the_task_cannot_be_changed(planner, what):
    async def run():
        async with drive_client() as (ws, s):
            await s.live_start(hands_free.PROVIDER)
            text = {"instant command": "next tab", "task list": "1. open the red one\n2. close the page"}.get(what)
            if text:
                await send(ws, "input.text.append", text=text)
            else:
                await s.start("Open the red one.")
            await until(ws, "computer.commands")
            hears(s, "No, the blue one.")
            await utterance(s)
            assert s.live.waiting == ["No, the blue one."] and s.turn_busy()

    asyncio.run(run())


def test_push_to_talk_stops_and_corrects_too(planner):
    async def run():
        async with drive_client() as (ws, s):
            await send(ws, "input.text.append", text="Open the red one.")
            await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
            await page_moved(ws, s, "green")
            await until(ws, "computer.commands")
            await send(ws, "input.text.append", text="No, the blue one.", spoken=True)
            await page_moved(ws, s, "blue")
            await finished(ws, "Open the red one. Correction: No, the blue one.")
            planner.calls.clear()
            planner.scripts = [TWO_CLICKS]
            await send(ws, "input.text.append", text="Open the green one.")
            await until(ws, "computer.commands")
            await send(ws, "input.text.append", text="Stop doing that.", spoken=True)
            await until(ws, "task.updated", state="stopped", title="Open the green one.")
            assert len(planner.calls) == 1

    asyncio.run(run())


@pytest.mark.parametrize(
    "words", ["Pause the music.", "Don't archive the first one, open it.", "Wait for the page to load."]
)
def test_a_request_right_after_an_answer_starts(drive, words):  # noqa: F811
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        drive.live.last_answered = asyncio.get_running_loop().time()
        hears(drive, words)
        await utterance(drive)
        drive.start.assert_awaited_once_with(words, user=True)
        await drive.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    "words", ["Yes.", "Go ahead.", "Yes, delete it.", "No, don't.", "I said no.", "Don't send it."]
)
def test_an_answer_said_twice_starts_nothing(drive, words):  # noqa: F811
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        drive.live.last_answered = asyncio.get_running_loop().time()
        hears(drive, words)
        await utterance(drive)
        drive.start.assert_not_called()
        assert notices(drive) == []
        await drive.close()

    asyncio.run(run())


def test_dont_and_a_pause_never_becomes_the_opposite(drive):  # noqa: F811
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        hears(drive, "Don't", "Send it.")
        await utterance(drive)
        drive.start.assert_not_called()
        await utterance(drive)
        assert [t for t, final in said(drive) if final] == ["Don't Send it."]
        await drive.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    "words,blocked",
    [
        ("Open the second one, not the first.", False),
        ("Don't delete it, archive it.", False),
        ("Pause the music.", False),
        ("No.", True),
        ("I said no.", True),
        ("Don't delete it.", True),
        ("Stop doing that.", True),
        ("Nice.", True),
    ],
)
def test_live_acts_again_on_a_request_that_holds_a_refusing_word(offline, monkeypatch, words, blocked):  # noqa: F811
    from pixelpilot import live
    from pixelpilot.live.fake import FakeLiveBackend

    backend = FakeLiveBackend(script=[])
    backend.name, backend.send_audio = "gemini-live:test", AsyncMock()
    monkeypatch.setattr(live, "make_backend", lambda *args, **kw: backend)

    async def run():
        async with client("drive", provider="chatgpt:test", decider="local") as (_, s):
            await s.live_start(backend.name)
            answers = s.live.answers
            answers.blocked = True  # a step was refused
            answers.recognizer.transcribe = AsyncMock(return_value=words)
            await gemini_mic(s)
            assert answers.blocked is blocked

    asyncio.run(run())


@pytest.mark.parametrize("words", ["No, stop.", "Stop doing that.", "Stop, stop, stop, stop."])
def test_stop_over_a_spoken_reply_is_never_a_request(drive, words):  # noqa: F811
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        hears(drive, words)
        await speaking(drive, True)
        await utterance(drive)
        assert drive.live is None
        drive.start.assert_not_called()
        await drive.close()

    asyncio.run(run())


@pytest.mark.parametrize("words", ["Nice.", "Okay, nice.", "Whoa!", "Oh fuck.", "Okay. Sir", "Oh fine.", "Perfect!"])
def test_a_remark_starts_no_task(drive, words):  # noqa: F811
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        hears(drive, words, words)
        await utterance(drive)
        drive.start.assert_not_called()
        drive.last_end = (1, "asked")  # "Which song?": now it is the answer
        await utterance(drive)
        drive.start.assert_awaited_once_with(words, user=True)
        await drive.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    "words", ["Play nice.", "Open Super Whisper", "Good morning message to John", "Fine tune this."]
)
def test_a_request_with_such_a_word_in_it_starts(drive, words):  # noqa: F811
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        hears(drive, words)
        await utterance(drive)
        drive.start.assert_awaited_once_with(words, user=True)
        await drive.close()

    asyncio.run(run())


def loud(s, seconds, words=True):
    """Speech with short pauses (never long enough to end a phrase), or a steady fan."""
    for _ in range(int(seconds / 0.48)):
        feed(s, 9)
        feed(s, 3, loud=not words)


@pytest.mark.parametrize("seconds", [25, 45])
def test_a_long_request_stays_whole(drive, seconds):  # noqa: F811
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        lengths = []

        async def transcribe(pcm, rate):
            lengths.append(len(pcm) / 2 / rate)
            return "Do all of this."

        drive.live.recognizer.transcribe = transcribe
        loud(drive, seconds)
        await feed(drive, 20, loud=False)
        assert len(lengths) == 1 and lengths[0] > seconds - 1
        drive.start.assert_awaited_once()
        await drive.close()

    asyncio.run(run())


@pytest.mark.parametrize("seconds", [70, 130])
def test_of_an_overlong_request_nothing_runs(drive, seconds):  # noqa: F811
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        drive.live.recognizer.transcribe = AsyncMock(return_value="and delete the rest.")
        loud(drive, 61)
        await drive.live.job
        loud(drive, seconds - 61)
        await feed(drive, 20, loud=False)
        drive.start.assert_not_called()
        assert notices(drive) == [hands_free.TOO_LONG]  # said once
        drive.live.recognizer.transcribe = AsyncMock(return_value="Open the mail.")
        await utterance(drive)  # the next one is heard as usual
        drive.start.assert_awaited_once_with("Open the mail.", user=True)
        await drive.close()

    asyncio.run(run())


def test_a_loud_fan_is_no_overlong_request(drive):  # noqa: F811
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        drive.live.recognizer.transcribe = AsyncMock(side_effect=["", "Open the mail."])
        loud(drive, 61, words=False)
        await drive.live.job
        await utterance(drive)
        assert notices(drive) == []
        drive.start.assert_awaited_once_with("Open the mail.", user=True)
        await drive.close()

    asyncio.run(run())


QUESTION = 'say "I selected three. Should I open them?"\n'


async def ends_on_a_question(ws, s, planner):
    """A spoken request that ends with the model asking the user something."""
    planner.scripts[:] = ["click 15 25\n", QUESTION, 'done "Opened"\n']
    await s.live_start(hands_free.PROVIDER)
    hears(s, "Open the red ones.")
    await utterance(s)
    await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
    await page_moved(ws, s, "green")
    await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])  # the question itself
    async with asyncio.timeout(5):
        while s.open_question is None or s.turn_busy():
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("words", ["Yes.", "Yeah, go ahead.", "Okay, do it.", "Sure."])
def test_yes_to_the_question_a_task_ended_on_goes_on_with_it(planner, words):
    """ "Should I open them?" "Yes." was dropped as a filler word: nothing happened."""

    async def run():
        async with drive_client() as (ws, s):
            await ends_on_a_question(ws, s, planner)
            n = len(planner.calls)
            await corrected(ws, s, words)
            title = f"Open the red ones. Answer: {words}"
            await finished(ws, title)
            asked = prompt(planner, n)
            assert "Should I open them?" in asked and "click 15 25" in asked
            assert not s.answerable()  # once

    asyncio.run(run())


@pytest.mark.parametrize("words", ["No.", "Hmm.", "Thank you."])
def test_only_a_yes_answers_it(planner, words):
    async def run():
        async with drive_client() as (ws, s):
            await ends_on_a_question(ws, s, planner)
            n = len(planner.calls)
            hears(s, words)
            await utterance(s)
            await asyncio.sleep(0.1)
            assert len(planner.calls) == n and not s.turn_busy()

    asyncio.run(run())


async def quiet(s, planner, n):
    await asyncio.sleep(0.15)
    assert len(planner.calls) == n and not s.turn_busy()


@pytest.mark.parametrize("closes", ["No.", "stop", "open"])
def test_an_okay_after_the_question_was_closed_is_no_yes(planner, closes):
    """ "Should I delete these?" "No." ... "Okay, thank you." went on with the deletion."""

    async def run():
        async with drive_client() as (ws, s):
            await ends_on_a_question(ws, s, planner)
            n = len(planner.calls)
            if closes == "stop":
                await s.stop(listening=True)
            elif closes == "open":
                await send(ws, "input.text.append", text="open Notes")
                await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
                async with asyncio.timeout(3):
                    while s.turn_busy():
                        await asyncio.sleep(0.01)
            else:
                hears(s, closes)
                await utterance(s)
            assert s.open_question is None and not s.answerable()
            hears(s, "Okay, thank you.")
            await utterance(s)
            await quiet(s, planner, n)

    asyncio.run(run())


def test_a_go_ahead_said_before_the_question_does_not_answer_it(planner):
    async def run():
        async with drive_client() as (ws, s):
            planner.scripts[:] = ["click 15 25\n", QUESTION, 'done "Opened"\n']
            await s.live_start(hands_free.PROVIDER)
            hears(s, "Open the red ones.", "Okay, go ahead.")
            await utterance(s)
            first = (await until(ws, "computer.commands"))["cmds"][0]
            await utterance(s)  # while it works
            assert not s.live.waiting
            await ack(ws, first)
            await page_moved(ws, s, "green")
            await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
            async with asyncio.timeout(5):
                while s.open_question is None or s.turn_busy():
                    await asyncio.sleep(0.01)
            await quiet(s, planner, 2)
            # Begun before the question, written down after it: the same.
            s.live.ended_on = None
            await s.heard("Okay, go ahead then please", question=None)
            assert "Answer:" not in (s.tasks.get(s.current).title if s.current else "")

    asyncio.run(run())


def test_an_okay_after_a_plain_answer_starts_nothing(planner):
    """The model said "I could not find any red ones." and the task ended.
    "Okay." started it again, as a yes."""

    async def run():
        async with drive_client() as (ws, s):
            planner.scripts[:] = ['say "I could not find any red ones."\n']
            await s.live_start(hands_free.PROVIDER)
            hears(s, "Close the red ones.", "Okay.")
            await utterance(s)
            await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
            async with asyncio.timeout(5):
                while s.last_end is None or s.turn_busy():
                    await asyncio.sleep(0.01)
            n = len(planner.calls)
            assert s.last_end[1] == "asked" and s.open_question is None
            await utterance(s)
            await quiet(s, planner, n)

    asyncio.run(run())


@pytest.mark.parametrize(
    "said, asks",
    [
        ("Should I delete these three?", True),
        ("Did you mean unread emails? The search returned nothing.", True),
        ("Voulez-vous continuer ?", True),
        ("I found none.", False),
        ('Opened "Where are you?" in Notes.', False),
        ("The address is https://example.com/a?b=1.", False),
    ],
)
def test_what_counts_as_a_question(said, asks):
    from pixelpilot.server import session

    assert bool(session._QUESTION.search(session._QUOTED.sub(" ", said))) is asks


def test_a_second_correction_still_tells_what_ran_first(planner):
    async def run():
        async with drive_client() as (ws, s):
            await spoken_task(ws, s)  # ran "click 15 25"
            planner.scripts[:] = ["click 70 40\nclick 80 50\n", "click 70 40\nclick 80 50\n", 'done "ok"\n']
            await corrected(ws, s, "No, the blue one.")
            await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
            await page_moved(ws, s, "green")
            await until(ws, "computer.commands")
            n = len(planner.calls)
            await corrected(ws, s, "No, the green one.")
            await until(ws, "computer.commands")
            assert "click 15 25" in prompt(planner, n)

    asyncio.run(run())


def test_a_late_yes_or_one_after_another_task_is_no_answer(planner):
    async def run():
        async with drive_client() as (ws, s):
            await ends_on_a_question(ws, s, planner)
            tid, question, t = s.open_question
            s.open_question = (tid, question, t - 61)
            assert not s.answerable()
            s.open_question = (tid, question, t)
            assert s.answerable()
            s.last_planned = (tid + 1, None)
            assert not s.answerable()

    asyncio.run(run())


def test_a_typed_yes_answers_it_too(planner):
    async def run():
        async with drive_client() as (ws, s):
            await ends_on_a_question(ws, s, planner)
            await send(ws, "input.text.append", text="yes")
            await page_moved(ws, s, "blue")
            await finished(ws, "Open the red ones. Answer: yes")

    asyncio.run(run())
