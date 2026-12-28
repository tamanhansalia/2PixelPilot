"""Hands-free from the microphone to the finished task, over the real
WebSocket: speech (kind 4 audio) -> end of speech -> transcript -> planner ->
safety gate -> a question on screen -> a spoken yes or no -> the command.
The planner is scripted and the recognizer returns set lines; the rest is the
brain as the app runs it. Before this, a question that nobody clicked within
its countdown stopped every task that pressed Return or typed a phrase."""

import asyncio
import json
import sys
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock

from websockets.asyncio.client import unix_connect
from websockets.asyncio.server import unix_serve

import pytest
from test_chatgpt_provider import jpeg_frame, send

from pixelpilot.audio import hands_free
from pixelpilot.config import Config
from pixelpilot.providers.fake import FakeProvider
from pixelpilot.server import Hub
from pixelpilot.server.session import HEADER, Session

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="unix sockets")

# One reply per planner turn: the two steps, then the report once it has looked again.
SCRIPT = ['type "beast mode song"\nkey return\n', 'done "Searched for beast mode song"\n']


async def speak(ws, seq):
    """A quarter second of sound, then silence past the end-of-speech wait."""
    for i in range(25):
        pcm = b"\x00\x20" * 960 if i < 6 else bytes(1920)
        await ws.send(HEADER.pack(4, seq + 0.04 * i, seq * 100 + i) + pcm)


async def run(lines, monkeypatch, *, timeout=False, expected_reason=None):
    """Play `lines` (what the recognizer hears, one per question after the
    first, which is the task) and return (final state, events, session)."""
    monkeypatch.setattr(hands_free.local_speech, "preload", Mock())
    monkeypatch.setattr(hands_free.local_speech, "problem", lambda spec: None)
    monkeypatch.setattr(hands_free.local_speech, "downloaded", lambda: "parakeet:v3")
    planners = []

    def planner(self, spec):
        planners.append(FakeProvider("scripted", SCRIPT))
        return planners[-1]

    async def warm(self):
        return None

    monkeypatch.setattr(Session, "planner", planner)
    monkeypatch.setattr(Session, "warm_provider", warm)
    cfg = Config(provider="chatgpt:gpt-stub-terra", decider="local")
    hub = Hub(cfg)
    events, asked = [], []
    with TemporaryDirectory(dir="/tmp") as tmp:
        async with (
            unix_serve(hub.websocket, tmp + "/ws"),
            unix_connect(tmp + "/ws", uri="ws://localhost/v1/session") as ws,
        ):
            await send(ws, "session.create", mode="dry-run", modes=["dry-run"], target_app="FixtureApp")
            async with asyncio.timeout(5):
                while json.loads(await ws.recv())["type"] != "session.created":
                    pass
            s = next(iter(hub.sessions))
            # What the app's own brain grants once the user accepted Drive.
            s.owner = s.consent = True
            s.mode, s.modes = "drive", ["drive", "dry-run"]
            await send(ws, "live.start", provider=hands_free.PROVIDER)
            spoken = iter(lines)
            async with asyncio.timeout(20):
                while True:
                    ev = json.loads(await ws.recv())
                    events.append(ev["type"])
                    d = ev["data"]
                    if ev["type"] == "live.state" and d.get("on"):
                        s.live.recognizer.transcribe = AsyncMock(side_effect=lambda *a, **k: next(spoken))
                        await ws.send(jpeg_frame(1))
                        await speak(ws, 1)
                    elif ev["type"] == "confirm.request":
                        asked.append(d["summary"])
                        if timeout:
                            await send(ws, "confirm.reply", confirm_id=d["confirm_id"], timed_out=True, approved=False)
                        else:
                            await speak(ws, 1 + len(asked))
                    elif ev["type"] == "computer.commands":
                        for c in d["cmds"]:
                            await send(
                                ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)]
                            )
                    elif ev["type"] == "task.updated" and d.get("state") in ("done", "stopped", "failed"):
                        if expected_reason:
                            assert expected_reason in str(d["notes"])
                        return d["state"], asked, planners, s.live is not None


def test_a_spoken_yes_lets_the_task_type_and_press_return(monkeypatch):
    state, asked, planners, listening = asyncio.run(
        run(["I want you to search the song beast mode", "Yes.", "Pilot, go ahead"], monkeypatch)
    )
    assert state == "done"
    # Both steps reach whatever has focus, and Drive has no element table: each asks.
    assert len(asked) == 2 and asked[0].startswith("type") and asked[1].startswith("key return")
    assert listening  # still hands-free for the next request
    # The planner is told the task came through speech recognition.
    system = " ".join(str(m) for m in planners[0].calls[0]["messages"])
    assert "written down by speech recognition" in system


def test_a_spoken_no_stops_the_task_and_keeps_listening(monkeypatch):
    state, asked, _, listening = asyncio.run(
        run(["search the song beast mode", "No."], monkeypatch, expected_reason="Confirmation declined.")
    )
    assert state == "stopped"
    assert len(asked) == 1
    assert listening


def test_a_confirmation_expiring_reports_the_timeout_in_history(monkeypatch):
    state, asked, _, listening = asyncio.run(
        run(["search the song beast mode"], monkeypatch, timeout=True, expected_reason="Confirmation timed out.")
    )
    assert state == "stopped" and listening and len(asked) == 1


def test_a_terminal_line_cannot_skip_a_pending_confirmation(monkeypatch):
    # Simulate the Codex stream closing immediately after a terminal line
    # while dispatch still has to ask for permission to type.
    monkeypatch.setattr(FakeProvider, "close_after_done", True, raising=False)
    monkeypatch.setitem(globals(), "SCRIPT", ['type "beast mode song"\ndone "typed"\n'])
    state, asked, _, listening = asyncio.run(
        run(["search the song beast mode", "No."], monkeypatch, expected_reason="Confirmation declined.")
    )
    assert state == "stopped" and listening and len(asked) == 1
