"""A spoken request cut off by a pause waits for its other half; every other
request starts at once, as before. No microphone, model or live service."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from pixelpilot.audio import hands_free
from pixelpilot.audio.hands_free import joined, unfinished
from test_hands_free import drive, notices, utterance  # noqa: F401  (drive is a fixture)


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(hands_free, "REST_MS", 60)


async def listen(s, *heard):
    await s.live_start(hands_free.PROVIDER)
    s.live.recognizer.transcribe = AsyncMock(side_effect=list(heard))
    return s.live


def started(s):
    return [c.args[0] for c in s.start.await_args_list]


async def settled(live):
    await asyncio.sleep(0.15)
    if live.job and not live.job.done():
        await live.job


@pytest.mark.parametrize(
    "text",
    [
        # As the on-device model wrote sentences cut short: no full stop.
        "I want to search the song and the name is", "Check any comments is", "Okay. Oh here open", "Okay, now open",
        "I want you to open the", "Search for", "I want you to go to", "Play the song called", "Open Chrome and",
        "Send this to my", "Open the video with", "Can you find the email from", "The title of the song is",
        "Open the folder named", "I want you to", "Wait until", "Tell John about", "Open the mail,",
        # Without its other half it would do the opposite. A full stop does not make these whole: the
        # model wrote one after "saying" for two of four voices.
        "Delete everything except", "Close all the tabs except.", "Don't", "Do not", "Send it without.",
        "Close the window unless.", "Write an email to John saying.",
    ],
)  # fmt: skip
def test_a_request_cut_short_is_unfinished(text):
    assert unfinished(text)


@pytest.mark.parametrize(
    "text",
    [
        # A full stop: the model heard the sentence end.
        "Tell me what this is.", "Here it is.", "Who is this from?", "I want you to go to.", "Keep it open.",
        # No full stop, but a last word a request does end on.
        "Here it is", "Tell me what this is", "Leave it open", "Is the window open", "Why this is not working",
        "Open YouTube in a new tab", "Search for 4K videos", "Zoom in", "Turn it on", "Log in", "Scroll down",
        "What is this about", "What is she saying", "Except for that one, close all.", "Turn on do not disturb",
        "Now select all and delete it", "I want you to go to there", "4K videos", "go back", "undo", "press a", "press cmd a", "", "…",
    ],
)  # fmt: skip
def test_a_whole_request_never_waits(text):
    assert not unfinished(text)


@pytest.mark.parametrize(
    "before,heard,whole",
    [
        ("the name is", "Riptide.", "the name is Riptide."),
        # Words that start nothing by themselves can finish a sentence.
        ("send it to", "me.", "send it to me."),
        ("Delete everything except", "The invoices.", "Delete everything except The invoices."),
        ("Write an email to John saying.", "I will be late.", "Write an email to John saying I will be late."),
        ("click on the", "Right.", "click on the Right."),
        # A hesitation, or noise, is not the other half.
        ("search for", "Hmm.", "search for"),
        ("search for", "[noise]", "search for"),
        # Said again from the start: once is enough.
        ("I want to search the", "I want to search the song Riptide.", "I want to search the song Riptide."),
    ],
)
def test_two_halves_make_one_request(before, heard, whole):
    assert joined(before, heard) == whole


def test_the_other_half_joins_the_request(drive):  # noqa: F811
    async def run():
        live = await listen(drive, "I want to search the song and the name is", "Riptide.")
        await utterance(drive)
        drive.start.assert_not_called()  # it waits, and shows what it heard so far
        drive.emit.assert_any_await(
            "live.transcript", role="user", text="I want to search the song and the name is …", final=False
        )
        await utterance(drive)
        assert started(drive) == ["I want to search the song and the name is Riptide."]
        assert not live.partial and live.rest is None
        await drive.close()

    asyncio.run(run())


def test_with_no_other_half_it_goes_as_it_is(drive, quick):  # noqa: F811
    async def run():
        live = await listen(drive, "Check any comments is")
        await utterance(drive)
        drive.start.assert_not_called()
        await settled(live)
        assert started(drive) == ["Check any comments is"]
        await settled(live)
        assert len(started(drive)) == 1  # once
        await drive.close()

    asyncio.run(run())


def test_a_whole_request_starts_with_no_wait(drive):  # noqa: F811
    async def run():
        live = await listen(drive, "Open YouTube in a new tab")
        await utterance(drive)
        assert started(drive) == ["Open YouTube in a new tab"] and live.rest is None
        await drive.close()

    asyncio.run(run())


def test_noise_does_not_lose_or_hold_the_request_for_ever(drive, quick):  # noqa: F811
    async def run():
        live = await listen(drive, "Search for", *["Hmm."] * 6)
        await utterance(drive)
        for _ in range(3):
            assert not started(drive)
            await utterance(drive)
        assert started(drive) == ["Search for"]  # after MAX_RESTS waits it goes
        await utterance(drive)
        await settled(live)
        assert len(started(drive)) == 1
        await drive.close()

    asyncio.run(run())


def test_stop_drops_an_unfinished_request(drive, quick):  # noqa: F811
    async def run():
        live = await listen(drive, "I want you to open the", "Stop.")
        await utterance(drive)
        await utterance(drive)
        assert drive.live is None
        await settled(live)
        drive.start.assert_not_called()

    asyncio.run(run())


@pytest.mark.parametrize("end", ["live_stop", "close", "mode"])
def test_nothing_starts_after_listening_ended(drive, quick, end):  # noqa: F811
    async def run():
        live = await listen(drive, "I want you to open the")
        await utterance(drive)
        assert live.rest is not None
        if end == "mode":
            await drive.live_stop()
            drive.mode = "dry-run"
        else:
            await getattr(drive, end)()
        await settled(live)
        drive.start.assert_not_called()
        assert not live.partial and live.rest is None

    asyncio.run(run())


def test_an_unfinished_request_said_during_a_task_waits_whole(drive, quick):  # noqa: F811
    async def run():
        live = await listen(drive, "Now search for", "Riptide.")
        drive.acting = True
        await utterance(drive)
        assert not live.waiting
        await utterance(drive)
        assert live.waiting == ["Now search for Riptide."]
        drive.start.assert_not_called()
        drive.acting = False  # the task ends: the whole request starts, once
        await asyncio.wait_for(live.runner, 2)
        assert started(drive) == ["Now search for Riptide."]
        await drive.close()

    asyncio.run(run())


def test_a_question_that_came_up_meanwhile_keeps_the_request(drive, quick):  # noqa: F811
    async def run():
        live = await listen(drive, "Now search for the", "Blue.")
        await utterance(drive)
        drive.asking = ("confirm-1", True)
        await utterance(drive)  # not an answer: ignored, as before
        await settled(live)
        assert live.waiting == ["Now search for the"]
        drive.start.assert_not_called()
        await drive.close()

    asyncio.run(run())


def test_the_other_half_said_during_a_slow_first_recognition(drive):  # noqa: F811
    async def run():
        live = await listen(drive)
        ready, release = asyncio.Event(), asyncio.Event()

        async def slow(pcm, rate):
            if not ready.is_set():
                ready.set()
                await release.wait()
                return "Play the song called"
            return "Riptide."

        live.recognizer.transcribe = slow
        job = utterance(drive)
        await asyncio.wait_for(ready.wait(), 2)
        assert utterance(drive) is job
        release.set()
        await job
        assert started(drive) == ["Play the song called Riptide."] and not live.waiting
        await drive.close()

    asyncio.run(run())


def test_the_wait_goes_on_while_they_talk(drive, quick):  # noqa: F811
    async def run():
        live = await listen(drive, "I want you to open the", "Calculator app.")
        await utterance(drive)
        speech, silence = b"\x00\x20" * 2400, bytes(4800)
        for _ in range(4):  # still talking when the wait would have ended
            live.feed_audio(speech)
            await asyncio.sleep(0.03)
        drive.start.assert_not_called()
        for _ in range(20):
            live.feed_audio(silence)
        await settled(live)
        assert started(drive) == ["I want you to open the Calculator app."]
        await drive.close()

    asyncio.run(run())


def test_stop_said_while_the_unfinished_request_is_sent(drive, quick):  # noqa: F811
    async def run():
        live = await listen(drive, "Check any comments is", "Stop.")
        sending, release = asyncio.Event(), asyncio.Event()

        async def start(*a, **k):
            sending.set()
            await release.wait()

        drive.start = AsyncMock(side_effect=start)
        await utterance(drive)
        await asyncio.wait_for(sending.wait(), 2)
        job = utterance(drive)
        assert live.pending
        release.set()
        await job
        assert drive.live is None

    asyncio.run(run())


def test_the_apps_own_voice_neither_ends_nor_loses_the_request(drive, quick):  # noqa: F811
    async def run():
        live = await listen(drive, "Play the song called", *["Opened YouTube."] * 5, "Riptide.")
        monkey = hands_free.REST_MS
        hands_free.REST_MS = 5000  # the wait itself is not under test here
        await utterance(drive)
        live.speaking(True)
        for _ in range(5):  # more phrases than MAX_RESTS
            await utterance(drive)
            assert live.partial == "Play the song called" and live.rest is not None
        drive.start.assert_not_called()
        live.speaking(False)
        for _ in range(12):
            live.feed_audio(bytes(1920))
        await utterance(drive)
        assert started(drive) == ["Play the song called Riptide."]
        hands_free.REST_MS = monkey
        await drive.close()

    asyncio.run(run())


def test_the_request_still_goes_when_a_reply_covers_the_wait(drive, quick):  # noqa: F811
    async def run():
        live = await listen(drive, "Check any comments is", "Opened YouTube.")
        await utterance(drive)
        live.speaking(True)
        await utterance(drive)
        live.speaking(False)
        for _ in range(12):
            live.feed_audio(bytes(1920))
        await settled(live)
        assert started(drive) == ["Check any comments is"]
        await drive.close()

    asyncio.run(run())


def test_only_for_english(drive):  # noqa: F811
    async def run():
        drive.cfg.stt_language = "de"
        await listen(drive, "Mach das Licht an")
        await utterance(drive)
        assert started(drive) == ["Mach das Licht an"]
        await drive.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    "half", ["Delete everything except", "Close all the tabs except.", "Send the mail without", "Don't"]
)
def test_a_half_that_means_the_opposite_never_runs_alone(drive, quick, half):  # noqa: F811
    async def run():
        live = await listen(drive, half)
        await utterance(drive)
        await settled(live)
        assert started(drive) == [] and not live.partial
        assert notices(drive) == ([] if half == "Don't" else [hands_free.NO_END])
        await drive.close()

    asyncio.run(run())
