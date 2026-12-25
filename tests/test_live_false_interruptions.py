"""Live replies that stopped in the middle: a small sound counted as the user
talking over the reply. Offline: synthetic tones, no microphone or network."""

import array
import asyncio
import math
from types import SimpleNamespace

from pixelpilot.config import Config
from pixelpilot.live import make_backend
from pixelpilot.live.agent import LiveAgent, MicGate
from pixelpilot.live.base import LiveEvent
from pixelpilot.providers.gemini_live import build_setup_message

MS = 24  # samples in one ms


def tone(ms=40, level=0.1):
    return array.array("h", [int(level * 32767 * math.sin(i * 0.12)) for i in range(ms * MS)]).tobytes()


QUIET = bytes(40 * MS * 2)


def heard(chunks):
    return [any(c) for c in chunks]


def test_outside_a_reply_the_microphone_passes_unchanged():
    gate = MicGate()
    for pcm in (tone(), QUIET, tone(level=0.002)):
        assert gate.feed(pcm, playing=False) == [pcm]


def test_a_short_noise_during_a_reply_goes_out_as_silence():
    gate = MicGate()
    out = []
    for pcm in [QUIET, tone(), tone(), tone(), QUIET, QUIET] * 5:  # a 120 ms knock, again and again
        sent = gate.feed(pcm, playing=True)
        assert sum(map(len, sent)) == len(pcm)  # the stream keeps its pace
        out += sent
    assert not any(heard(out)) and not gate.open


def test_talking_over_a_reply_gets_through_with_its_first_syllable():
    gate = MicGate()
    word = [tone(level=0.05 + i / 100) for i in range(10)]  # 400 ms: "stop"
    out = [c for pcm in word for c in gate.feed(pcm, playing=True)]
    assert gate.open
    assert [c for c in out if any(c)] == word  # all of it, in order, once


def test_speech_that_starts_as_the_reply_ends_keeps_its_start():
    gate = MicGate()
    a, b = tone(level=0.1), tone(level=0.2)
    assert not any(heard(gate.feed(a, playing=True)))
    assert gate.feed(b, playing=False) == [a, b]
    assert gate.feed(QUIET, playing=False) == [QUIET]


def test_the_gate_closes_again_when_the_user_stops_talking():
    gate = MicGate()
    for _ in range(10):
        gate.feed(tone(), playing=True)
    for _ in range(20):
        gate.feed(QUIET, playing=True)
    assert not gate.open
    assert not any(heard(gate.feed(tone(), playing=True)))


class Backend:
    name, max_fps, prefers_crops = "fake:gate", 1.0, False

    def __init__(self):
        self.sent = []

    async def send_audio(self, pcm, rate):
        self.sent.append(pcm)


def live(speak=True):
    class Host(SimpleNamespace):
        async def emit(self, *a, **k): ...
        async def emit_media(self, *a): ...

    host = Host(clock=SimpleNamespace(now=lambda: 100.0), live=None)
    return LiveAgent(host, Backend(), None, None, speak=speak)


async def through(agent, *chunks):
    for c in (*chunks, None):
        agent.audio_q.put_nowait(c)
    await agent._audio()
    return agent.backend.sent


def test_the_agent_gates_only_while_its_voice_plays(capsys):
    async def run():
        idle = await through(live(), tone())
        assert heard(idle) == [True]
        talking = live()
        await talking._on_event(LiveEvent("audio_out", audio=bytes(24_000 * 2 * 4)))  # 4 s of voice
        assert heard(await through(talking, tone(), QUIET)) == [False, False]
        silent = live(speak=False)  # the client plays no voice: nothing to protect
        await silent._on_event(LiveEvent("audio_out", audio=bytes(24_000 * 2 * 4)))
        assert heard(await through(silent, tone())) == [True]
        await talking._on_event(LiveEvent("interrupted"))
        await talking._on_event(LiveEvent("interrupted"))  # nothing left to cut: no second line

    asyncio.run(run())
    lines = [x for x in capsys.readouterr().err.splitlines() if x.startswith("Live: reply cut off")]
    assert lines == [
        "Live: reply cut off with 4.0 s left: the live model reported an interruption "
        "(no clear speech from the microphone)"
    ]


def test_gemini_live_is_told_not_to_react_to_every_sound(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-gemini-key-123")
    cfg = Config()
    b = make_backend("gemini-live:gemini-live-1", cfg, silence_ms=cfg.live_silence_ms)
    vad = build_setup_message(b.model, b.config)["setup"]["realtimeInputConfig"]["automaticActivityDetection"]
    assert vad["startOfSpeechSensitivity"] == "START_SENSITIVITY_LOW"
    assert vad["silenceDurationMs"] == 600
