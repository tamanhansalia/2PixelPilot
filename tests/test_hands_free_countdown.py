"""A filtered inbox and its approval card. No real mail, audio, input or model."""

import asyncio
import json
from unittest.mock import AsyncMock, Mock

import pytest

from pixelpilot.audio import hands_free
from pixelpilot.audio.local_speech import Transcript
from pixelpilot.cli import _config_from_args, build_parser
from pixelpilot.providers.fake import FakeProvider
from pixelpilot.server.session import Session
from test_hands_free import feed, utterance
from test_instant import NoNetwork, ack, client, page_moved, send, until
from test_named_targets import CHECKBOX, DELETE, chain_at
from test_scroll_context import STATE


# Sounds during the countdown that are neither a yes nor a no.
HEARD = {"noise", "noise yeah", "mumble", "mumble no", "mumble twice", "music", "fan"}


def heard(text, sure):
    said = Transcript(text)
    said.sure = sure
    return said


async def no_wait():
    pass


@pytest.fixture
def offline(monkeypatch):
    network = NoNetwork(monkeypatch)
    monkeypatch.setattr(hands_free.local_speech, "preload", Mock())
    monkeypatch.setattr(hands_free.local_speech, "problem", lambda spec: None)
    monkeypatch.setattr(hands_free.local_speech, "downloaded", lambda: "parakeet:v3")
    monkeypatch.setattr(Session, "warm_provider", AsyncMock())
    monkeypatch.setattr(Session, "prime_planner", Mock())
    yield
    assert not network.calls


def test_app_can_override_the_file_including_explicit_off(tmp_path, monkeypatch):
    from pixelpilot import config

    path = tmp_path / "config.toml"
    path.write_text("confirm_auto_s = 5\n")
    monkeypatch.setattr(config, "CONFIG_PATHS", [path])
    monkeypatch.delenv("PIXELPILOT_CONFIRM_AUTO_S", raising=False)
    for args, expected in [([], 5), (["--confirm-auto-s", "7"], 7), (["--confirm-auto-s", "0"], 0)]:
        assert _config_from_args(build_parser().parse_args(["serve", *args])).confirm_auto_s == expected


@pytest.mark.parametrize(
    "reply",
    [
        "yes",
        "allow",
        "approve that",
        "click",
        "yes, delete it",
        "silent",
        "mic stalled",
        "no",
        "late no",
        "pause",
        "changed",
        "unclear",
        "noise",
        "noise yeah",
        "mumble",
        "mumble no",
        "mumble twice",
        "music",
        "fan",
    ],
)
def test_inbox_highlight_then_one_question_and_at_most_one_trash_click(offline, monkeypatch, reply):
    planner = FakeProvider(
        script=[
            "click 15 25\n",
            'box 60 20 14 12 "Move to trash"\nclick 67 25\n',
            'done "Moved selected conversations to Trash"\n',
        ],
        chunk=500,
    )
    planner.name, planner.close_after_done = "chatgpt:test", True
    monkeypatch.setattr(Session, "planner", lambda *args: planner)

    async def run():
        async with client("drive", provider="chatgpt:test", decider="local", confirm_auto_s=5) as (ws, s):
            s.capabilities.update({"ax.query", "ax.at", "draw"})
            await send(ws, "memory.set", text="enabled")
            await send(ws, "client.state", **STATE)
            await page_moved(ws, s, "gray")
            await s.live_start(hands_free.PROVIDER)
            title = "Select all and delete it."
            await send(ws, "input.text.append", text=title)
            clicks, questions, boxes = [], [], []
            async with asyncio.timeout(12):
                while True:
                    event = json.loads(await ws.recv())
                    kind, d = event["type"], event["data"]
                    if kind == "ax.query" and "at" not in d:  # no dialog is left open
                        await send(ws, "ax.result", query_id=d["query_id"], frame=[128, 96], elements=[])
                    elif kind == "ax.query":
                        await send(
                            ws,
                            "ax.result",
                            query_id=d["query_id"],
                            app="Mail",
                            frame=[128, 96],
                            at=d["at"],
                            elements=chain_at([CHECKBOX, DELETE], *d["at"]),
                        )
                    elif kind == "confirm.request":
                        questions.append(d)
                        assert len(boxes) == 1 and d["voice_allowed"] and "Delete" in d["summary"]
                        assert d.get("auto_s") == 5 or len(questions) > 1
                        # Feedback is visible to the user. Capture still sees the selected list.
                        await page_moved(ws, s, "orange" if reply == "changed" else "green")
                        live = s.live
                        live.recognizer.transcribe = AsyncMock(
                            return_value={
                                "late no": "No, don't delete them",
                                "unclear": "Which ones?",
                                "noise": "",
                                "noise yeah": heard("Yeah.", 0.6),
                                "music": "All the single ladies",
                                "fan": "",
                            }.get(reply, heard("Bon a fair", 0.3) if reply.startswith("mumble") else reply)
                        )
                        if len(questions) > 1:
                            # The same question again, never a new one.
                            assert d["confirm_id"] == questions[0]["confirm_id"]
                            assert clicks == ["click 15 25"] and s.asking[0] == d["confirm_id"]
                            if reply in {"mumble", "fan"} or (reply == "mumble twice" and len(questions) == 2):
                                assert d["auto_s"] == 5  # its countdown starts over, once
                                await (utterance(s) if reply == "mumble twice" else feed(s, 4, loud=False) or no_wait())
                                await send(ws, "confirm.reply", confirm_id=d["confirm_id"], approved=True, auto=True)
                                continue
                            assert ("auto_s" in d) == (reply == "mumble no")
                            # A leftover timer of the card before it approves nothing now.
                            if "auto_s" not in d:
                                await send(ws, "confirm.reply", confirm_id=d["confirm_id"], approved=True, auto=True)
                            live.recognizer.transcribe.return_value = "No." if reply == "mumble no" else "Yes."
                            await feed(s, 20, loud=False)
                            await utterance(s)
                            continue
                        if reply == "late no":
                            feed(s, 6)  # speech before zero, endpoint after zero
                        if reply == "click":
                            await send(ws, "confirm.reply", confirm_id=d["confirm_id"], approved=True)
                            await send(ws, "confirm.reply", confirm_id=d["confirm_id"], approved=True, auto=True)
                        elif reply in {"silent", "changed", "late no", "unclear", "mic stalled"} | HEARD:
                            if reply in {"silent", "changed"}:
                                feed(s, 4, loud=False)
                            if reply in {"music", "fan"}:
                                feed(s, 6)  # and it does not end
                            elif reply in HEARD | {"unclear"}:
                                await utterance(s)
                            await send(ws, "confirm.reply", confirm_id=d["confirm_id"], approved=True, auto=True)
                            if reply == "late no":
                                await asyncio.sleep(hands_free.ANSWER_GRACE_S + 0.06)
                                assert s.asking and s.asking[0] == d["confirm_id"]
                                await feed(s, 20, loud=False)
                        else:
                            await utterance(s)
                    elif kind == "computer.commands":
                        for cmd in d["cmds"]:
                            line = cmd["line"]
                            await ack(ws, cmd)
                            if line.startswith("box "):
                                boxes.append(line)
                            if line.startswith("click "):
                                clicks.append(line)
                                if line == "click 67 25":
                                    assert cmd["confirmed"] and cmd["cmd_id"] == questions[0]["cmd_id"]
                                await page_moved(ws, s, "green" if line == "click 15 25" else "purple")
                    elif kind == "task.updated" and d["title"] == title and d["state"] in {"done", "stopped"}:
                        await s.job
                        ok = reply in {"yes", "allow", "approve that", "click", "yes, delete it", "silent", "unclear"}
                        ok = ok or reply in HEARD - {"mumble no"}
                        assert len(questions) == {"mumble twice": 3}.get(
                            reply, 2 if reply in {"unclear", "mumble", "mumble no", "music", "fan"} else 1
                        )
                        assert clicks == ["click 15 25"] + (["click 67 25"] if ok else [])
                        assert d["state"] == ("done" if ok else "stopped")
                        assert s.live is not None
                        break

    asyncio.run(run())


def test_unclear_words_start_nothing_but_a_stop_always_counts(offline):
    """ "Ah, money.", "Bon.": tasks nobody asked for, made of noise (30 Dec 2026)."""

    async def run():
        async with client("drive", provider="chatgpt:test", decider="local", stt_early="off") as (_, s):
            await s.live_start(hands_free.PROVIDER)
            live, s.heard, s.emit = s.live, AsyncMock(), AsyncMock()

            async def say(text, sure):
                live.recognizer.transcribe = AsyncMock(return_value=heard(text, sure))
                await utterance(s)

            await say("Bon.", 0.3)
            await say("Ah, money.", 0.49)
            s.heard.assert_not_awaited()
            told = [c.kwargs["text"] for c in s.emit.await_args_list if c.kwargs.get("role") == "agent"]
            assert told == ["I did not catch that. Please say it again."]  # not for one stray word
            await say("Open Safari.", 0.51)
            assert s.heard.await_args.args == ("Open Safari.",)
            # The other half of a request is kept, however it was heard.
            await say("Write an email to John saying", 0.8)
            await say("I am late", 0.4)
            assert s.heard.await_args.args == ("Write an email to John saying I am late",)
            s.stop, s.live_stop = AsyncMock(), AsyncMock()
            await say("Stop.", 0.2)
            s.stop.assert_awaited_once()

    asyncio.run(run())


@pytest.mark.parametrize("voice_only", [False, True])
def test_noise_never_says_yes(offline, voice_only):
    """ "Yeah." at 0.39 to 0.67 is what 15 of 482 noises came out as. No countdown here: a send, a payment."""

    async def run():
        async with client("drive", provider="chatgpt:test", decider="local", stt_early="off") as (_, s):
            await s.live_start(hands_free.PROVIDER)
            s.asking = ("q", not voice_only)
            answer = s.pending["q"] = asyncio.get_running_loop().create_future()
            for said in (heard("Yeah.", 0.67), heard("Okay.", 0.4), heard("Yes.", 0.49)):
                s.live.recognizer.transcribe = AsyncMock(return_value=said)
                await utterance(s)
                assert not answer.done()
            s.live.recognizer.transcribe = AsyncMock(return_value=heard("Yes.", 0.56))
            await utterance(s)
            assert answer.done() == (not voice_only) and (voice_only or answer.result() is True)

    asyncio.run(run())


def test_no_to_an_instant_step_clears_the_next_spoken_task(offline):
    async def run():
        async with client("drive", provider="chatgpt:test", decider="local") as (ws, s):
            await s.live_start(hands_free.PROVIDER)
            live = s.live
            live.recognizer.transcribe = AsyncMock(side_effect=["Press command w.", "Previous tab.", "No."])
            await send(ws, "input.text.append", text="next tab")
            first = (await until(ws, "computer.commands"))["cmds"][0]
            await utterance(s)
            await utterance(s)
            assert len(live.waiting) == 2
            await ack(ws, first)
            await until(ws, "confirm.request")
            await utterance(s)
            await asyncio.wait_for(live.runner, 2)
            assert not live.waiting and s.last_end[1] == "stopped"
            assert len(s.acted) == 1 and s.live is live

    asyncio.run(run())


@pytest.mark.parametrize("reply", ["No.", "Yes."])
def test_short_reply_over_hands_free_playback_can_only_veto(offline, reply):
    async def run():
        async with client("drive", provider="chatgpt:test", decider="local", stt_early="off") as (_, s):
            await s.live_start(hands_free.PROVIDER)
            live = s.live
            s.asking = ("q", True)
            answer = s.pending["q"] = asyncio.get_running_loop().create_future()
            live.recognizer.transcribe = AsyncMock(return_value=reply)
            live.speaking(True)
            feed(s, 6)
            live.speaking(False)
            await feed(s, 18, loud=False)
            if reply == "No.":
                assert answer.result() is False
            else:
                assert not answer.done()

    asyncio.run(run())


def test_overflow_does_not_replace_an_undecoded_stop(offline):
    async def run():
        async with client("drive", provider="chatgpt:test", decider="local", stt_early="off") as (_, s):
            await s.live_start(hands_free.PROVIDER)
            live = s.live
            s.start = AsyncMock()

            async def slow(pcm, rate):
                await asyncio.Event().wait()

            live.recognizer.transcribe = slow
            first = utterance(s)
            await asyncio.sleep(0)
            utterance(s)  # a possible stop waiting to be decoded
            await utterance(s)
            assert first.cancelled() and s.live is None
            s.start.assert_not_called()

    asyncio.run(run())


def gemini_mic(s, *, loud=6, quiet=18):
    from pixelpilot.server.session import HEADER

    for i in range(loud + quiet):
        s.media(HEADER.pack(2, 0.04 * i, i) + (b"\x00\x20" * 960 if i < loud else bytes(1920)))
    return s.live.answers.job if s.live.answers else None


async def show_selection(ws, s, color):
    # Direct calls into the agent must wait for both WebSocket messages
    # (the picture and its display metadata) to reach the server.
    previous = s.ring.seq
    await page_moved(ws, s, color)
    async with asyncio.timeout(2):
        while s.ring.seq == previous or s.ring.newest().meta.get("display") != 7:
            await asyncio.sleep(0.005)


@pytest.mark.parametrize(
    "reply",
    [
        "yes",
        "allow",
        "approve that",
        "no",
        "pause",
        "cancel",
        "silent",
        "late no",
        "changed",
        "unclear",
        "click",
        "off",
        "off yes",
        "off changed",
        "off single changed",
        "echo no",
        "echo yes",
        "echo then yes",
        "no mic request",
        "no model",
        "no model changed",
    ],
)
def test_gemini_approval_belongs_to_local_mic_or_button_only(offline, monkeypatch, reply):
    from pixelpilot import live
    from pixelpilot.live.base import LiveEvent
    from pixelpilot.live.fake import FakeLiveBackend

    backend = FakeLiveBackend(script=[])
    backend.name = "gemini-live:test"
    backend.send_audio = AsyncMock()
    monkeypatch.setattr(live, "make_backend", lambda *args, **kw: backend)
    monkeypatch.setattr(Session, "planner", lambda *args: FakeProvider())
    no_model = reply.startswith("no model")
    if no_model:
        monkeypatch.setattr(hands_free.local_speech, "downloaded", lambda: None)

    async def run():
        seconds = 0 if reply.startswith("off") else 5
        async with client("drive", provider="chatgpt:test", decider="local", confirm_auto_s=seconds) as (ws, s):
            s.capabilities.update({"ax.query", "ax.at"})
            await send(ws, "client.state", **STATE)
            await show_selection(ws, s, "gray")
            await s.live_start(backend.name)
            agent = s.live
            agent.duplex = True
            agent._resolve_line = AsyncMock(return_value=("click 67 25", None))
            words = "Delete it." if reply == "off single changed" else "Select all and delete it."
            await agent._on_event(LiveEvent("transcript_in", text=words, final=True))
            local_request = bool(seconds and reply != "no mic request" and not no_model)
            if local_request:
                agent.answers.recognizer.transcribe = AsyncMock(return_value=words)
                await gemini_mic(s)
                assert agent.answers.requested_trash()
                original = s.state["frontmost_app"]
                s.state["frontmost_app"] = "Other"
                assert not agent.answers.requested_trash()
                s.state["frontmost_app"] = original
            target = ['click @"Delete"']
            act = asyncio.create_task(agent.tool_act(target))
            await page_moved(ws, s, "gray")
            query = await until(ws, "ax.query")
            await send(
                ws,
                "ax.result",
                query_id=query["query_id"],
                app="Mail",
                frame=[128, 96],
                at=query["at"],
                elements=[DELETE],
            )
            d = await until(ws, "confirm.request")
            assert d["voice_allowed"] == (not no_model)
            assert d.get("auto_s") == (5 if local_request else None)
            await agent._on_event(LiveEvent("activity", active=True))
            await agent._on_event(LiveEvent("transcript_in", text="Yes.", final=True))
            assert not s.pending[d["confirm_id"]].done()
            backend.send_audio.reset_mock()
            if agent.answers:
                agent.answers.recognizer.transcribe = AsyncMock(
                    return_value={"late no": "No!", "unclear": "Which?"}.get(reply, reply)
                )
            if reply.startswith("echo "):
                # The first word overlaps the tail of a spoken reply. A no
                # must count even then. A possible echo cannot say yes.
                voice = agent.answers
                voice.echo_until = float("inf")
                voice.recognizer.transcribe = AsyncMock(return_value="No" if reply == "echo no" else "Yes")
                gemini_mic(s, quiet=0)
                voice.echo_until = float("-inf")
                job = gemini_mic(s, loud=0)
                assert job is not None
                await job
                if reply != "echo no":
                    assert not s.pending[d["confirm_id"]].done()
                    if reply == "echo then yes":
                        await gemini_mic(s)
                    else:
                        await send(ws, "confirm.reply", confirm_id=d["confirm_id"], approved=True, auto=True)
            elif reply in ("off changed", "off single changed", "off yes"):
                if reply.endswith("changed"):
                    await show_selection(ws, s, "green")
                agent.answers.recognizer.transcribe = AsyncMock(return_value="Approve that")
                await gemini_mic(s)
            elif reply == "click" or no_model:
                if no_model:
                    gemini_mic(s, quiet=0)
                    await asyncio.sleep(0.08)
                if reply == "no model changed":
                    await show_selection(ws, s, "green")
                await send(ws, "confirm.reply", confirm_id=d["confirm_id"], approved=True)
            elif reply in ("silent", "late no", "changed", "unclear", "off", "no mic request"):
                gemini_mic(s, loud=0)
                if reply == "changed":
                    await show_selection(ws, s, "green")
                if reply == "late no":
                    gemini_mic(s, quiet=0)
                if reply == "unclear":
                    await gemini_mic(s)
                await send(ws, "confirm.reply", confirm_id=d["confirm_id"], approved=True, auto=True)
                if reply == "late no":
                    await asyncio.sleep(hands_free.ANSWER_GRACE_S + 0.06)
                    assert s.asking
                    await gemini_mic(s, loud=0)
            else:
                await gemini_mic(s)
            ok = reply in ("yes", "allow", "approve that", "silent", "click", "no model", "off yes", "echo then yes")
            if ok:
                cmds = (await until(ws, "computer.commands"))["cmds"]
                assert len(cmds) == 1 and cmds[0]["line"] == "click 67 25" and cmds[0]["confirmed"]
                await ack(ws, cmds[0])
            result = await asyncio.wait_for(act, 3)
            assert result["ok"] == ok, result
            assert all(not any(call.args[0]) for call in backend.send_audio.await_args_list)
            if agent.answers:
                assert not agent.answers.requested_trash()
                assert not (await asyncio.wait_for(agent.tool_act(target), 1))["ok"]
                assert agent._resolve_line.await_count == 1

    asyncio.run(run())
