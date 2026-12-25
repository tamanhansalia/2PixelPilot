"""Drive with a local microphone and the signed-in ChatGPT planner, without live services."""

import asyncio
import json
from unittest.mock import AsyncMock, Mock

import pytest

from pixelpilot.audio import hands_free
from pixelpilot.config import Config
from pixelpilot.server.session import HEADER, LiveStartError, Session


@pytest.fixture
def drive(monkeypatch):
    s = Session(Config(provider="chatgpt:gpt-6.1-terra", decider="local", stt="openai:whisper-1"))
    s.owner = s.consent = True
    s.mode = "drive"
    s.modes = ["drive", "dry-run"]
    s.start = AsyncMock()
    s.emit = AsyncMock()
    monkeypatch.setattr(hands_free.local_speech, "preload", Mock())
    monkeypatch.setattr(hands_free.local_speech, "problem", lambda spec: None)
    monkeypatch.setattr(hands_free.local_speech, "downloaded", lambda: "parakeet:v3")
    monkeypatch.setattr("pixelpilot.live.make_backend", Mock(side_effect=AssertionError("cloud Live")))
    return s


def utterance(s):
    for i in range(25):
        pcm = b"\x00\x20" * 960 if i < 6 else bytes(1920)
        s.media(HEADER.pack(4, 0.04 * i, i) + pcm)
    return s.live.job


@pytest.mark.parametrize("text,expected", [
    # No wake word needed: a whole phrase is the request.
    ("Open the browser", "Open the browser"), ("What is on my screen?", "What is on my screen?"),
    ("Open Safari and search for the weather.", "Open Safari and search for the weather."),
    # The name in front is dropped, however the speech model wrote it.
    ("Hey, Pilot. Check mail.", "Check mail."), ("2PixelPilot, show settings", "show settings"),
    ("Pilate, read the title of this window.", "read the title of this window."),
    ("Okay Pylot scroll down", "scroll down"), ("Pilot, stop the timer.", "stop the timer."),
    # Stop always counts; one instant command word does too.
    ("Stop!", "Stop!"), ("Undo.", "Undo."),
    ("Hello", "Hello"), ("Refresh", "Refresh"),
    # Noise, the name alone and filler start nothing.
    ("[noise] Pilot!", ""), ("(coughing)", ""), ("Yeah.", ""), ("Okay", ""), ("Thank you.", ""),
    ("Mm-hmm.", ""), ("Thanks for watching!", ""), ("Oh, okay. All right.", ""), ("No", ""),
])
def test_requests_need_no_wake_word(text, expected):
    assert hands_free.command(text) == expected


def test_two_requests_one_session_and_stop(drive):
    async def run():
        s = drive
        await s.live_start(hands_free.PROVIDER)
        assert s.live.recognizer.name == "parakeet:v3"
        s.live.recognizer.transcribe = AsyncMock(side_effect=[
            "Thank you.", "read the screen", "Pilate, tell me more", "open Safari and search for the weather", "stop."
        ])
        for _ in range(5):
            await utterance(s)
        heard = ["read the screen", "tell me more", "open Safari and search for the weather"]
        assert [c.args[0] for c in s.start.await_args_list] == heard
        assert all(c.kwargs == {"user": True} for c in s.start.await_args_list)
        assert s.live is None
        assert [c.kwargs["text"] for c in s.emit.await_args_list if c.args == ("live.transcript",)] == heard
        s.media(HEADER.pack(4, 4, 100) + bytes(1920))
        assert not s.audio
        s.emit.assert_any_await("live.state", on=False, provider=hands_free.PROVIDER)

    asyncio.run(run())


@pytest.mark.parametrize("reason", ["owner", "consent", "mode", "planner", "missing"])
def test_no_cloud_fallback_on_refusal(drive, monkeypatch, reason):
    if reason in ("owner", "consent"):
        setattr(drive, reason, False)
    elif reason == "mode":
        drive.mode = "dry-run"
    elif reason == "planner":
        drive.cfg.provider = "gemini:some-model"
    else:
        monkeypatch.setattr(hands_free.local_speech, "problem", lambda spec: "Download the model")
    with pytest.raises(LiveStartError):
        asyncio.run(drive.live_start(hands_free.PROVIDER))
    assert drive.live is None and not drive.emit.await_args.kwargs["on"]
    assert "API key" not in drive.emit.await_args.kwargs["error"]


@pytest.mark.parametrize("event", ["escape", "stop", "disconnect", "consent"])
def test_ends_cancel_pending_recognition(drive, event):
    async def run():
        s = drive
        await s.live_start(hands_free.PROVIDER)
        entered = asyncio.Event()

        async def slow(pcm, rate):
            entered.set()
            await asyncio.Event().wait()

        s.live.recognizer.transcribe = slow
        task = utterance(s)
        await asyncio.wait_for(entered.wait(), 2)
        if event == "escape":
            await s.receive(json.dumps(dict(type="computer.input.nack", data={"scope": "escape"})))
        elif event == "stop":
            await s.live_stop()
        elif event == "consent":
            await s.receive(json.dumps(dict(type="client.state", data={"drive_consent": False})))
        else:
            await s.close()
        assert task.cancelled() and s.live is None
        s.start.assert_not_called()

    asyncio.run(run())


@pytest.mark.parametrize("text,expected", [
    ("Yes.", True), ("Yeah", True), ("Go ahead!", True), ("Pilot, do it", True), ("Okay, go ahead.", True),
    ("No.", False), ("Don't do it", False), ("Cancel", False),
    ("Yeah, go ahead.", True), ("That's fine", True), ("Okay then", True), ("Haan, kar do", True),
    ("No, go ahead", False), ("It is not okay", False), ("Nahi", False),
    # A request, or thanks, is not an answer.
    ("Yes and then open mail", None), ("Open Safari", None), ("Go to Safari", None), ("Do it in Chrome", None),
    ("Thank you.", None), ("Right", None), ("yes yes yes okay sure go ahead", None), ("", None),
])
def test_spoken_yes_and_no(text, expected):
    assert hands_free.yes_no(text) is expected


@pytest.mark.parametrize("heard,forced,expected", [
    ("Yes.", False, True), ("No.", False, False),
    # Credentials, signatures and payments take a spoken no, never a spoken yes.
    ("Yes.", True, None), ("No.", True, False),
    ("Open Safari instead", False, None),
])
def test_a_question_on_screen_is_answered_by_voice(drive, heard, forced, expected):
    async def run():
        s = drive
        await s.live_start(hands_free.PROVIDER)
        s.acting = True  # a task is running and waits for the answer
        answer = s.pending["q1"] = asyncio.get_running_loop().create_future()
        s.asking = ("q1", not forced)
        s.live.recognizer.transcribe = AsyncMock(return_value=heard)
        await utterance(s)
        assert (answer.result() if answer.done() else None) is expected
        assert s.live is not None
        s.start.assert_not_called()

    asyncio.run(run())


def test_an_answer_ends_sooner_than_a_request(drive):
    async def run():
        s = drive
        await s.live_start(hands_free.PROVIDER)
        s.media(HEADER.pack(4, 0, 0) + bytes(1920))
        assert s.live.vad.hangover_ms == hands_free.HANGOVER_MS
        s.asking = ("q1", True)
        s.media(HEADER.pack(4, 0.04, 1) + bytes(1920))
        assert s.live.vad.hangover_ms == hands_free.ANSWER_HANGOVER_MS >= 500  # vad.py: below 500 ms cuts words

    asyncio.run(run())


def test_busy_requests_discarded_but_stop_still_works(drive):
    async def run():
        s = drive
        await s.live_start(hands_free.PROVIDER)
        s.acting = True
        s.live.recognizer.transcribe = AsyncMock(side_effect=["continue with the next step", "Pilot, stop!"])
        await utterance(s)
        assert s.live is not None
        await utterance(s)
        assert s.live is None
        s.start.assert_not_called()

    asyncio.run(run())


def test_local_speech_failure_ends_listening(drive):
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        drive.live.recognizer.transcribe = AsyncMock(side_effect=OSError("private detail"))
        await utterance(drive)
        assert drive.live is None
        assert "Settings" in drive.emit.await_args.kwargs["error"]
        assert "private detail" not in str(drive.emit.await_args)
        drive.start.assert_not_called()

    asyncio.run(run())


def test_stop_during_slow_recognition_preempts_the_first_command(drive):
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        ready, release = asyncio.Event(), asyncio.Event()

        async def slow(pcm, rate):
            if not ready.is_set():
                ready.set()
                await release.wait()
                return "Pilot, do something"
            return "Stop."

        drive.live.recognizer.transcribe = slow
        job = utterance(drive)
        await asyncio.wait_for(ready.wait(), 2)
        assert utterance(drive) is job
        release.set()
        await job
        assert drive.live is None
        drive.start.assert_not_called()

    asyncio.run(run())


def test_mode_change_ends_listening(drive):
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        await drive.call("set_mode", mode="dry-run")
        assert drive.mode == "dry-run"
        assert drive.live is None

    asyncio.run(run())
