"""Hands-free: words said while a task runs stop it or change it, over the real
WebSocket. The planner is scripted and the recognizer returns set lines. No
microphone, model or network."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from pixelpilot.audio import hands_free
from test_hands_free import drive, notices, utterance  # noqa: F401  (drive is a fixture)
from test_hands_free_countdown import gemini_mic, offline  # noqa: F401  (offline is a fixture)
from test_instant import client


def hears(s, *lines):
    s.live.recognizer.transcribe = AsyncMock(side_effect=list(lines))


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


@pytest.mark.parametrize("words", ["Yes.", "Go ahead.", "Yes, delete it.", "No, don't.", "I said no."])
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


@pytest.mark.parametrize(
    "words,blocked",
    [
        ("Open the second one, not the first.", False),
        ("Don't delete it, archive it.", False),
        ("Pause the music.", False),
        ("No.", True),
        ("I said no.", True),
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
