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


def feed(s, chunks, loud=True):
    """`chunks` x 40 ms of sound or silence; returns the recognizer's job."""
    for i in range(chunks):
        s.media(HEADER.pack(4, 0.0, i) + (b"\x00\x20" * 960 if loud else bytes(1920)))
    return s.live.job


async def speaking(s, on):
    state = {"held": [], "pointer": {"x": 1, "y": 1}, **({"speaking": True} if on else {})}
    await s.receive(json.dumps({"type": "client.state", "data": state}))


def notices(s):
    return [c.kwargs["text"] for c in s.emit.await_args_list if c.args[0] == "live.transcript" and c.kwargs["role"] == "agent"]


@pytest.mark.parametrize("own_voice", ["Welcome to YouTube.", "What do you mean?", "Yes.", "Open Chrome."])
def test_the_apps_own_voice_is_never_a_request(drive, own_voice):
    async def run():
        s = drive
        s.heard = AsyncMock()
        await s.live_start(hands_free.PROVIDER)
        s.emit.assert_any_await(
            "live.state", on=True, provider=hands_free.PROVIDER, fps=0, audio_rate=24000, replies_aloud=True
        )
        s.live.recognizer.transcribe = AsyncMock(return_value=own_voice)
        await speaking(s, True)
        assert "speaking" not in s.state  # about the microphone: never in the planner's context
        await utterance(s)
        s.heard.assert_not_awaited()
        assert notices(s) == []
        # The reply ends; what is said next is a request again, complete.
        await speaking(s, False)
        feed(s, 10, loud=False)
        s.live.recognizer.transcribe = AsyncMock(return_value="Open Chrome.")
        await utterance(s)
        s.heard.assert_awaited_once_with("Open Chrome.")
        await s.live_stop()

    asyncio.run(run())


def test_an_answer_right_after_the_reply_is_not_joined_to_it(drive):
    async def run():
        s = drive
        s.heard = AsyncMock()
        await s.live_start(hands_free.PROVIDER)
        s.live.recognizer.transcribe = AsyncMock(return_value="Riptide.")
        await speaking(s, True)
        feed(s, 20)  # the end of the reply, still open in the detector
        await speaking(s, False)
        feed(s, 10, loud=False)  # 0.4 s: shorter than the end-of-speech wait
        feed(s, 6)
        await feed(s, 20, loud=False)
        s.heard.assert_awaited_once_with("Riptide.")
        assert s.live.recognizer.transcribe.await_count == 1  # the reply's own end was dropped unheard
        await s.live_stop()

    asyncio.run(run())


def test_stop_counts_while_a_reply_is_read_aloud(drive):
    async def run():
        s = drive
        s.stop = AsyncMock()
        await s.live_start(hands_free.PROVIDER)
        s.live.recognizer.transcribe = AsyncMock(return_value="Stop.")
        await speaking(s, True)
        await utterance(s)
        s.stop.assert_awaited_once()
        assert s.live is None

    asyncio.run(run())


@pytest.mark.parametrize("before", [True, False])
def test_someone_who_talks_across_the_reply_is_asked_to_say_it_again(drive, before):
    # Half a request must never run ("don't delete it" without its "don't").
    async def run():
        s = drive
        s.heard = AsyncMock()
        await s.live_start(hands_free.PROVIDER)
        s.live.recognizer.transcribe = AsyncMock(return_value="delete it")
        if before:
            feed(s, 6)
            await speaking(s, True)
            feed(s, 4)
        else:
            await speaking(s, True)
            feed(s, 6)
            await speaking(s, False)
            feed(s, 12)  # still talking when the reply is over
        await feed(s, 20, loud=False)
        s.heard.assert_not_awaited()
        assert notices(s) == ["I was still talking. Please say that again."]
        await s.live_stop()

    asyncio.run(run())


def test_the_apps_own_yes_never_approves(drive):
    async def run():
        s = drive
        await s.live_start(hands_free.PROVIDER)
        s.live.recognizer.transcribe = AsyncMock(return_value="Yes.")
        s.asking = ("confirm_1", True)
        s.resolve = Mock()
        await speaking(s, True)
        await utterance(s)
        s.resolve.assert_not_called()
        await speaking(s, False)
        feed(s, 10, loud=False)
        await utterance(s)
        s.resolve.assert_called_once_with("confirm_1", True)
        await s.live_stop()

    asyncio.run(run())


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


def test_stop_while_busy_discards_the_held_request(drive):
    async def run():
        s = drive
        await s.live_start(hands_free.PROVIDER)
        s.acting = True
        s.live.recognizer.transcribe = AsyncMock(side_effect=["continue with the next step", "Pilot, stop!"])
        await utterance(s)
        live = s.live
        assert live.held == "continue with the next step"
        await utterance(s)
        assert s.live is None and not live.held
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


def test_busy_followup_waits_for_explicit_run_next_and_runs_once(drive):
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        live = drive.live
        live.recognizer.transcribe = AsyncMock(side_effect=["read the title", "run next", "run next", "run next"])
        drive.acting = True
        await utterance(drive)
        assert live.held == "read the title"
        assert "run next" in drive.emit.await_args.kwargs["text"]
        await utterance(drive)
        drive.acting = False
        drive.start.assert_not_called()
        await utterance(drive)
        await utterance(drive)
        drive.start.assert_awaited_once_with("read the title", user=True)
        assert not live.held and live.expiry is None

    asyncio.run(run())


@pytest.mark.parametrize("reason", ["discard", "off", "expire", "stop", "disconnect"])
def test_held_speech_never_replays_after_cancellation(drive, monkeypatch, reason):
    async def run():
        if reason == "expire":
            monkeypatch.setattr(hands_free, "HOLD_SECONDS", 0.005)
        await drive.live_start(hands_free.PROVIDER)
        live = drive.live
        live.recognizer.transcribe = AsyncMock(side_effect=["check the page", "discard next", "run next"])
        drive.acting = True
        await utterance(drive)
        drive.acting = False
        if reason == "expire":
            await asyncio.sleep(.03)
        elif reason == "discard":
            await utterance(drive)
            await utterance(drive)
        elif reason == "stop":
            await drive.stop()
        elif reason == "disconnect":
            await drive.close()
        else:
            await drive.live_stop()
        assert not live.held and live.expiry is None
        drive.start.assert_not_called()

    asyncio.run(run())


def test_an_early_transcript_does_not_submit_a_partial_request(drive):
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        live = drive.live
        live.recognizer.transcribe = AsyncMock(side_effect=["open mail", "open mail settings"])
        speech, silence = b"\x00\x20" * 960, bytes(1920)
        for chunk in [speech] * 7 + [silence] * 15:
            live.feed_audio(chunk)
            await asyncio.sleep(0)
        assert live.recognizer.transcribe.await_count == 1
        drive.start.assert_not_called()
        for chunk in [speech] * 6 + [silence] * 19:
            live.feed_audio(chunk)
            await asyncio.sleep(0)
        await live.job
        drive.start.assert_awaited_once_with("open mail settings", user=True)
        assert live.recognizer.transcribe.await_count == 2

    asyncio.run(run())


def test_early_decode_is_cancelled_before_endpoint_on_disconnect(drive):
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        live = drive.live
        started, cancelled = asyncio.Event(), asyncio.Event()

        async def slow(*_):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        live.recognizer.transcribe = slow
        for chunk in [b"\x00\x20" * 960] * 7 + [bytes(1920)] * 10:
            live.feed_audio(chunk)
        await asyncio.wait_for(started.wait(), 1)
        await drive.close()
        await asyncio.wait_for(cancelled.wait(), 1)
        drive.start.assert_not_called()

    asyncio.run(run())


@pytest.mark.parametrize("original", [None, ("old", True)])
def test_a_delayed_yes_cannot_approve_a_new_prompt(drive, original):
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        drive.asking = original
        live = drive.live
        live.recognizer.transcribe = AsyncMock(return_value="Yes.")
        job = utterance(drive)
        current = drive.pending["new"] = asyncio.get_running_loop().create_future()
        drive.asking = ("new", True)
        await job
        assert not current.done()
        drive.start.assert_not_called()

    asyncio.run(run())


def test_held_followup_is_replaced_never_queued_behind_another(drive):
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        live = drive.live
        live.recognizer.transcribe = AsyncMock(side_effect=["first request", "second request", "run next"])
        drive.acting = True
        await utterance(drive)
        await utterance(drive)
        drive.acting = False
        await utterance(drive)
        drive.start.assert_awaited_once_with("second request", user=True)

    asyncio.run(run())


def test_early_decode_can_be_disabled(drive):
    async def run():
        drive.cfg.stt_early = "off"
        await drive.live_start(hands_free.PROVIDER)
        live = drive.live
        live.recognizer.transcribe = AsyncMock(return_value="read the title")
        for chunk in [b"\x00\x20" * 960] * 7 + [bytes(1920)] * 15:
            live.feed_audio(chunk)
            await asyncio.sleep(0)
        live.recognizer.transcribe.assert_not_called()
        for _ in range(5):
            live.feed_audio(bytes(1920))
        await live.job
        drive.start.assert_awaited_once_with("read the title", user=True)

    asyncio.run(run())


def test_run_next_cannot_answer_a_confirmation(drive):
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        live = drive.live
        await live.hold("read the title")
        drive.asking = ("q1", True)
        answer = drive.pending["q1"] = asyncio.get_running_loop().create_future()
        live.recognizer.transcribe = AsyncMock(return_value="run next")
        await utterance(drive)
        assert not answer.done() and live.held == "read the title"
        drive.start.assert_not_called()
        await drive.close()

    asyncio.run(run())


def test_followup_that_overlaps_cold_recognition_is_held_for_review(drive):
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        live = drive.live
        ready, release = asyncio.Event(), asyncio.Event()

        async def slow(pcm, rate):
            if not ready.is_set():
                ready.set()
                await release.wait()
                return "read the title"
            return "summarize the page"

        live.recognizer.transcribe = slow
        job = utterance(drive)
        await asyncio.wait_for(ready.wait(), 2)
        assert utterance(drive) is job
        release.set()
        await job
        drive.start.assert_awaited_once_with("read the title", user=True)
        assert live.held == "summarize the page"
        await drive.close()

    asyncio.run(run())
