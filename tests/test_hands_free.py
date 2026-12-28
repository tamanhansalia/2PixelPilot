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
    return [
        c.kwargs["text"]
        for c in s.emit.await_args_list
        if c.args[0] == "live.transcript" and c.kwargs["role"] == "agent"
    ]


def said(s):
    """The user's words as shown: (text, final)."""
    shown = [c.kwargs for c in s.emit.await_args_list if c.args[0] == "live.transcript" and c.kwargs["role"] == "user"]
    return [(k["text"], k["final"]) for k in shown]


async def settle(seconds=0.3):
    """Long enough for the waiting line to look again (IDLE_POLL_S) and start what it can."""
    await asyncio.sleep(seconds)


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


@pytest.mark.parametrize(
    "text,expected",
    [
        # No wake word needed: a whole phrase is the request.
        ("Open the browser", "Open the browser"),
        ("What is on my screen?", "What is on my screen?"),
        ("Open Safari and search for the weather.", "Open Safari and search for the weather."),
        # The name in front is dropped, however the speech model wrote it.
        ("Hey, Pilot. Check mail.", "Check mail."),
        ("2PixelPilot, show settings", "show settings"),
        ("Pilate, read the title of this window.", "read the title of this window."),
        ("Okay Pylot scroll down", "scroll down"),
        ("Pilot, stop the timer.", "stop the timer."),
        # Stop always counts; one instant command word does too.
        ("Stop!", "Stop!"),
        ("Undo.", "Undo."),
        ("Hello", "Hello"),
        ("Refresh", "Refresh"),
        # Noise, the name alone and filler start nothing.
        ("[noise] Pilot!", ""),
        ("(coughing)", ""),
        ("Yeah.", ""),
        ("Okay", ""),
        ("Thank you.", ""),
        ("Mm-hmm.", ""),
        ("Thanks for watching!", ""),
        ("Oh, okay. All right.", ""),
        ("No", ""),
        # The tail of a request already made asks nothing by itself ("Review this page." ... "And let me know.").
        ("And let me know.", ""),
        ("Okay, then let me know.", ""),
        ("Let me see.", ""),
        ("Just let me know.", ""),
        # With something of its own in it, it is a request.
        ("Let me know when the build is done.", "Let me know when the build is done."),
        ("Then open Gmail.", "Then open Gmail."),
        ("Tell me.", "Tell me."),
        ("Show me.", "Show me."),
    ],
)
def test_requests_need_no_wake_word(text, expected):
    assert hands_free.command(text) == expected


def test_two_requests_one_session_and_stop(drive):
    async def run():
        s = drive
        await s.live_start(hands_free.PROVIDER)
        assert s.live.recognizer.name == "parakeet:v3"
        s.live.recognizer.transcribe = AsyncMock(
            side_effect=[
                "Thank you.",
                "read the screen",
                "Pilate, tell me more",
                "open Safari and search for the weather",
                "stop.",
            ]
        )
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


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Yes.", True),
        ("Yeah", True),
        ("Go ahead!", True),
        ("Pilot, do it", True),
        ("Okay, go ahead.", True),
        ("No.", False),
        ("Don't do it", False),
        ("Cancel", False),
        ("Yeah, go ahead.", True),
        ("That's fine", True),
        ("Okay then", True),
        ("Haan, kar do", True),
        ("No, go ahead", False),
        ("It is not okay", False),
        ("Nahi", False),
        # A request, or thanks, is not an answer.
        ("Yes and then open mail", None),
        ("Open Safari", None),
        ("Go to Safari", None),
        ("Do it in Chrome", None),
        ("Thank you.", None),
        ("Right", None),
        ("yes yes yes okay sure go ahead", None),
        ("", None),
    ],
)
def test_spoken_yes_and_no(text, expected):
    assert hands_free.yes_no(text) is expected


@pytest.mark.parametrize(
    "heard,forced,expected",
    [
        ("Yes.", False, True),
        ("No.", False, False),
        # Credentials, signatures and payments take a spoken no, never a spoken yes.
        ("Yes.", True, None),
        ("No.", True, False),
        ("Open Safari instead", False, None),
    ],
)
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


def test_stop_while_busy_clears_what_waits(drive):
    async def run():
        s = drive
        await s.live_start(hands_free.PROVIDER)
        s.acting = True
        s.live.recognizer.transcribe = AsyncMock(side_effect=["continue with the next step", "Pilot, stop!"])
        await utterance(s)
        live = s.live
        assert live.waiting == ["continue with the next step"]
        await utterance(s)
        s.acting = False
        await settle()
        assert s.live is None and not live.waiting and live.runner is None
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


def test_a_request_said_during_a_task_starts_by_itself_when_it_ends(drive):
    """The user's own case: "review this", a pause, more words. Nothing asks
    for "run next": the words wait, marked as next, and start when the task ends."""

    async def run():
        await drive.live_start(hands_free.PROVIDER)
        live = drive.live
        live.recognizer.transcribe = AsyncMock(return_value="Read the title.")
        drive.job = asyncio.create_task(asyncio.sleep(0.2))  # the task that runs
        await utterance(drive)
        assert live.waiting == ["Read the title."]
        drive.start.assert_not_called()
        assert said(drive)[-1] == ("Next: Read the title.", False)
        assert notices(drive) == []  # no "run next", nothing to answer
        await drive.job
        await settle()
        drive.start.assert_awaited_once_with("Read the title.", user=True)
        assert said(drive)[-1] == ("Read the title.", True)
        assert not live.waiting and notices(drive) == []
        await drive.close()

    asyncio.run(run())


def test_requests_said_during_a_task_run_in_the_order_said(drive):
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        live = drive.live
        live.recognizer.transcribe = AsyncMock(side_effect=["First request.", "Second request."])
        first = asyncio.get_running_loop().create_future()

        async def start(text, user=False):
            # Each request is a task of its own: the next one waits for it.
            if text == "First request.":
                drive.job = asyncio.ensure_future(first)

        drive.start = AsyncMock(side_effect=start)
        drive.acting = True
        await utterance(drive)
        await utterance(drive)
        assert live.waiting == ["First request.", "Second request."]
        drive.acting = False
        await settle()
        assert [c.args[0] for c in drive.start.await_args_list] == ["First request."]
        assert live.waiting == ["Second request."]
        first.set_result(None)
        await settle()
        assert [c.args[0] for c in drive.start.await_args_list] == ["First request.", "Second request."]
        await drive.close()

    asyncio.run(run())


def test_a_task_that_ended_while_the_words_were_said_lets_them_start_at_once(drive):
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        live = drive.live
        live.recognizer.transcribe = AsyncMock(return_value="Read the title.")
        drive.acting = True
        for i in range(6):  # they begin to talk while the task runs
            drive.media(HEADER.pack(4, 0.04 * i, i) + b"\x00\x20" * 960)
        drive.acting = False  # it ends before they finish
        for i in range(6, 25):
            drive.media(HEADER.pack(4, 0.04 * i, i) + bytes(1920))
        await live.job
        drive.start.assert_awaited_once_with("Read the title.", user=True)
        assert [t for t, _ in said(drive)] == ["Read the title."]  # never shown as "Next"
        await drive.close()

    asyncio.run(run())


def test_a_stopped_task_starts_nothing_after_it(drive):
    """A takeover or a declined question ends the task as stopped: like Stop
    itself, nothing said before it starts by itself afterwards."""

    async def run():
        await drive.live_start(hands_free.PROVIDER)
        live = drive.live
        live.recognizer.transcribe = AsyncMock(side_effect=["Open the next one.", "Read the title."])

        async def task(status):
            await asyncio.sleep(0.2)
            drive.last_end = (7, status)

        drive.job = asyncio.create_task(task("stopped"))
        await utterance(drive)
        assert live.waiting == ["Open the next one."]
        await drive.job
        await settle()
        drive.start.assert_not_called()
        assert not live.waiting
        assert notices(drive) == ["Stopped. The next request was not started."]
        # A task that failed or finished is no stop: the next request runs.
        drive.job = asyncio.create_task(task("error"))
        await utterance(drive)
        await drive.job
        await settle()
        drive.start.assert_awaited_once_with("Read the title.", user=True)
        await drive.close()

    asyncio.run(run())


def test_the_line_is_short(drive):
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        live = drive.live
        heard = [f"Request {n}." for n in range(hands_free.MAX_WAITING + 1)]
        live.recognizer.transcribe = AsyncMock(side_effect=heard)
        drive.acting = True
        for _ in heard:
            await utterance(drive)
        assert live.waiting == heard[:-1]
        assert len(notices(drive)) == 1 and "again" in notices(drive)[0]
        await drive.close()

    asyncio.run(run())


@pytest.mark.parametrize("reason", ["off", "stop", "disconnect", "mode"])
def test_what_waits_never_starts_after_listening_ended(drive, reason):
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        live = drive.live
        live.recognizer.transcribe = AsyncMock(return_value="check the page")
        drive.acting = True
        await utterance(drive)
        assert live.waiting == ["check the page"]
        if reason == "stop":
            await drive.stop()
        elif reason == "disconnect":
            await drive.close()
        elif reason == "mode":
            drive.acting = False  # a mode changes only between tasks
            await drive.call("set_mode", mode="dry-run")
        else:
            await drive.live_stop()
        drive.acting = False
        await settle()
        assert not live.waiting and (live.runner is None or live.runner.done())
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


def test_what_waits_does_not_start_while_a_question_is_on_screen(drive):
    async def run():
        await drive.live_start(hands_free.PROVIDER)
        live = drive.live
        await live.wait("read the title")
        drive.asking = ("q1", True)
        answer = drive.pending["q1"] = asyncio.get_running_loop().create_future()
        await settle()
        assert not answer.done() and live.waiting == ["read the title"]
        drive.start.assert_not_called()
        drive.asking = None
        await settle()
        drive.start.assert_awaited_once_with("read the title", user=True)
        await drive.close()

    asyncio.run(run())


def test_followup_that_overlaps_cold_recognition_runs_after_the_first(drive):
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
        await settle()
        assert [c.args[0] for c in drive.start.await_args_list] == ["read the title", "summarize the page"]
        assert not live.waiting
        await drive.close()

    asyncio.run(run())


def test_words_said_during_a_real_task_start_it_after_the_task_end_to_end(monkeypatch):
    """A whole session over its socket, no mocks of the session: a task waits
    for the app's acknowledgement, a request is said meanwhile, and it starts
    by itself when the task has ended. No model and no network."""
    from test_instant import NoNetwork, ack, client, send, until

    NoNetwork(monkeypatch)
    monkeypatch.setattr(hands_free.local_speech, "preload", Mock())
    monkeypatch.setattr(hands_free.local_speech, "problem", lambda spec: None)
    monkeypatch.setattr(hands_free.local_speech, "downloaded", lambda: "parakeet:v3")

    async def run():
        async with client("drive", provider="chatgpt:gpt-6.1-terra") as (ws, s):
            await s.live_start(hands_free.PROVIDER)
            s.live.recognizer.transcribe = AsyncMock(return_value="Previous tab.")
            await send(ws, "input.text.append", text="next tab")
            first = (await until(ws, "computer.commands"))["cmds"][0]
            assert first["line"] == "press control+tab"
            await utterance(s)  # said while the first task waits for the app
            shown = await until(ws, "live.transcript", role="user")
            assert (shown["text"], shown["final"]) == ("Next: Previous tab.", False)
            assert s.live.waiting == ["Previous tab."] and s.turn_busy()
            await ack(ws, first)  # the first task ends
            shown = await until(ws, "live.transcript", role="user")
            assert (shown["text"], shown["final"]) == ("Previous tab.", True)
            second = (await until(ws, "computer.commands"))["cmds"][0]
            assert second["line"] == "press control+shift+tab"
            await ack(ws, second)
            done = await until(ws, "task.updated", state="done")
            assert done["title"] == "Previous tab."
            assert not s.live.waiting

    asyncio.run(run())
