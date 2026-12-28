"""Live mode beside a speech model on this Mac: only the app that started the
brain can say the user chose it, and "voice stays on this Mac" always wins."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from pixelpilot import live
from pixelpilot.config import Config
from pixelpilot.live.fake import FakeLiveBackend
from pixelpilot.server.session import Session


def start(monkeypatch, *, stt, owner=True, **data):
    made = []

    def make(spec, cfg, **kw):
        made.append(spec)
        return FakeLiveBackend()

    monkeypatch.setattr(live, "make_backend", make)

    async def go():
        s = Session(Config(provider="demo", decider="local", stt=stt))
        s.owner, s.emit = owner, AsyncMock()
        msg = {"type": "live.start", "data": {"provider": "gemini-live:gemini-live-1", "speak": True, **data}}
        try:
            await s.receive(json.dumps(msg))
        except ValueError:
            pass
        states = [c.kwargs for c in s.emit.await_args_list if c.args[0] == "live.state"]
        on = s.live is not None
        await s.live_stop(notify=False)
        return on, states

    return (*asyncio.run(go()), made)


def test_the_users_choice_starts_live_beside_the_local_speech_model(monkeypatch):
    on, states, made = start(monkeypatch, stt="parakeet:v3", cloud_voice=True)
    assert on and states[-1]["on"] is True and made == ["gemini-live:gemini-live-1"]


@pytest.mark.parametrize(
    "stt, owner, data",
    [
        ("parakeet:v3", True, {}),  # not said: as before
        ("parakeet:v3", True, {"cloud_voice": False}),
        ("parakeet:v3", True, {"cloud_voice": "yes"}),  # only a real true counts
        ("parakeet:v3", False, {"cloud_voice": True}),  # another program on this Mac
        ("whisper-local", True, {"cloud_voice": True}),  # "Voice stays on this Mac"
    ],
)
def test_otherwise_no_voice_leaves(monkeypatch, stt, owner, data):
    on, states, made = start(monkeypatch, stt=stt, owner=owner, **data)
    assert not on and made == [] and states[-1]["on"] is False and states[-1]["error"]
