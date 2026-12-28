"""Live heard its own reply from the speakers, took it for the user talking
over it, and stopped after a word or two ("Okay, let's"). Measured with a USB
microphone beside a laptop's speakers: 5 replies cut off in one session.

Offline: made-up syllables (a few tones each) stand in for the two voices."""

import array
import asyncio
import math
import random
from types import SimpleNamespace

import pytest

from pixelpilot.live.agent import LiveAgent, MicGate
from pixelpilot.live.base import LiveEvent
from pixelpilot.live.echo import BANDS, EDGES, Echo, slices

RATE, CHUNK = 24_000, 960  # 40 ms, as the client sends it


def talk(seconds, seed, level=0.12):
    """Speech-like sound: syllables of 80 to 260 ms, each with its own tones, and pauses."""
    rng, out = random.Random(seed), []
    while len(out) < seconds * RATE:
        n = int(rng.uniform(0.08, 0.26) * RATE)
        tones = [(2 * math.pi * rng.uniform(260, 3400) / RATE, rng.uniform(0.3, 1.0)) for _ in range(4)]
        loud = level * rng.uniform(0.4, 1.0)
        out += [loud * math.sin(math.pi * i / n) * sum(a * math.sin(w * i) for w, a in tones) / 1.6 for i in range(n)]
        out += [0.0] * int(rng.uniform(0.02, 0.14) * RATE)
    return out[: int(seconds * RATE) // CHUNK * CHUNK]


def heard_in_a_room(sound, gain, late_ms):
    """The speakers in the microphone: later, quieter or louder, and with two reflections."""
    out = [0.0] * (len(sound) + RATE)
    for extra_ms, part in ((0, 1.0), (23, 0.5), (71, 0.25)):
        at = int((late_ms + extra_ms) * RATE / 1000)
        for i, v in enumerate(sound):
            if at + i < len(out):
                out[at + i] += v * gain * part
    return out


def pcm(sound):
    return array.array("h", [int(max(-1.0, min(1.0, v)) * 32767) for v in sound]).tobytes()


def converse(gate, replies, *, gains, late_ms=90, user=None, user_at=2.6, knows=True):
    """Play the replies one after the other. When the gate opened, as (reply, second), and what it let through."""
    now, opened, sent = 50.0, [], []
    for n, reply in enumerate(replies):
        gate.echo.played(pcm(reply), now)
        ends = now + len(reply) / RATE
        mic = heard_in_a_room(reply, gains[n], late_ms)
        if user is not None and n == len(replies) - 1:
            at = int(user_at * RATE)
            for i, v in enumerate(user):
                mic[at + i] += v
        for c in range(len(mic) // CHUNK):
            end = (c + 1) * 0.04
            arrives = now + math.ceil(end / 0.1 - 1e-6) * 0.1  # the Mac hands sound over in 100 ms bursts
            was = gate.open
            playing = arrives < ends + 0.3 or gate.echo.sounding(arrives)
            sent += gate.feed(pcm(mic[c * CHUNK : (c + 1) * CHUNK]), playing, arrives if knows else None)
            if gate.open and not was:
                opened.append((n, round(end, 2)))
        now = ends + 2.0
    return opened, sent


REPLIES = [talk(5, seed) for seed in (1, 2, 3)]


def test_loudness_alone_took_the_reply_for_the_user():
    opened, _ = converse(MicGate(), REPLIES, gains=[0.6] * 3, knows=False)
    assert {n for n, _ in opened} == {0, 1, 2}  # the bug: every reply


@pytest.mark.parametrize("gain", [0.15, 0.6, 1.2])
@pytest.mark.parametrize("late_ms", [40, 250])
def test_a_reply_from_the_speakers_never_counts_as_the_user(gain, late_ms):
    opened, sent = converse(MicGate(), REPLIES, gains=[gain] * 3, late_ms=late_ms)
    assert opened == []


def test_nothing_of_the_reply_reaches_the_model_while_it_plays():
    gate = MicGate()
    now = 50.0
    gate.echo.played(pcm(REPLIES[0]), now)
    mic = heard_in_a_room(REPLIES[0], 0.6, 90)
    for c in range(100):
        out = gate.feed(pcm(mic[c * CHUNK : (c + 1) * CHUNK]), True, now + (c + 1) * 0.04)
        assert not any(map(any, out)) and sum(map(len, out)) == CHUNK * 2  # silence, at the same pace


def test_turning_the_volume_up_does_not_cut_the_next_reply():
    opened, _ = converse(MicGate(), REPLIES, gains=[0.3, 0.3, 0.75])
    assert opened == []


@pytest.mark.parametrize("gain", [0.0, 0.1, 0.4])
def test_the_user_can_still_talk_over_a_reply(gain):
    """With headphones (0.0) and with speakers."""
    gate = MicGate()
    words = talk(1.6, 77, level=0.4)
    opened, sent = converse(gate, REPLIES, gains=[gain] * 3, user=words)
    assert opened and opened[0][0] == 2 and 2.6 < opened[0][1] < 3.6


def test_a_dropped_reply_is_not_expected_any_more():
    echo = Echo()
    echo.played(pcm(REPLIES[0]), 10.0)
    assert echo.sounding(14.0)
    echo.dropped(11.0)
    assert not echo.sounding(12.0)
    assert max(echo._at) < 11.0


def test_microphone_time_is_counted_through_bursts_and_starts_again_after_a_gap():
    echo = Echo()
    starts = [echo.time(1.0 + 0.1 * math.ceil((i + 1) * 0.4 - 1e-9), 0.04) for i in range(200)]
    steps = [b - a for a, b in zip(starts, starts[1:])]
    assert max(abs(s - 0.04) for s in steps) < 0.005
    assert abs(echo.time(60.0, 0.04) - 59.96) < 0.001  # the microphone was off for a while


def test_levels_are_read_from_the_right_band():
    for b in range(BANDS):
        hz = (EDGES[b] + EDGES[b + 1]) / 2
        row = slices(pcm([0.3 * math.sin(2 * math.pi * hz * i / RATE) for i in range(480)]))[0]
        assert max(range(BANDS), key=row.__getitem__) == b
    assert max(slices(bytes(960))[0]) == -90.0


class Backend:
    name, max_fps, prefers_crops = "fake:echo", 1.0, False

    def __init__(self):
        self.sent = []

    async def send_audio(self, chunk, rate):
        self.sent.append(chunk)


def test_the_agent_tells_the_gate_what_it_says():
    """The whole way: voice out, the same voice in the microphone, silence to the model."""
    clock = SimpleNamespace(t=100.0)

    class Host(SimpleNamespace):
        async def emit(self, *a, **k): ...
        async def emit_media(self, *a): ...

    async def run():
        host = Host(clock=SimpleNamespace(now=lambda: clock.t), live=None)
        agent = LiveAgent(host, Backend(), None, None, speak=True)
        reply = REPLIES[1]
        for i in range(0, len(reply), CHUNK):
            await agent._on_event(LiveEvent("audio_out", audio=pcm(reply[i : i + CHUNK])))
        mic = heard_in_a_room(reply, 0.6, 90)
        for c in range(len(reply) // CHUNK):
            clock.t += 0.04
            agent.audio_q.put_nowait(pcm(mic[c * CHUNK : (c + 1) * CHUNK]))
            agent.audio_q.put_nowait(None)
            await agent._audio()
        assert not any(map(any, agent.backend.sent)) and not agent.gate.open
        await agent._on_event(LiveEvent("interrupted"))
        assert not agent.gate.echo.sounding(clock.t + 1)

    asyncio.run(run())
