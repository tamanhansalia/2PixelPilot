"""Hands-free Drive: segment PCM on this computer, then submit each spoken request as a normal one.

No wake word is needed: a whole phrase that is not filler starts a task. "Pilot" (or
"Hey Pilot", "2PixelPilot") in front is still accepted and dropped, with the ways speech
models write it ("Pilate", "Pylot"): on-device Parakeet hears "Pilot, read ..." as "Pilate, read ...".
"""

from __future__ import annotations

import asyncio
import re
import sys
import time

from .. import instant
from . import local_speech
from .stt import make_stt
from .utterance import clean_transcript, is_stop
from .vad import EnergyVAD

PROVIDER = "local-speech:drive"
RATE = 24000
_ADDRESS = re.compile(
    r"^(?:(?:hey|hi|ok|okay)[,\s]+)?(?:(?:(?:two|to|too|2)\s*)?pixel\s*)?(?:pilots?|pilates?|pylot|pilet)\b"
    r"[\s,.:;!?\-–—]*",
    re.I,
)
# What an open microphone picks up between requests. Alone, none of it is a request.
_FILLER = {
    "thank you", "thank you very much", "thank you so much", "thanks a lot", "thanks for watching",
    "all right", "oh okay", "okay okay", "oh yeah", "yeah yeah", "mm hmm", "uh huh", "you know", "i see",
    "i mean", "oh no", "oh my god", "never mind",
}  # fmt: skip


def command(text: str) -> str:
    """The request in what was heard, or "" when there is nothing to act on.

    A stop word always counts. After the optional name, whatever follows is
    the request. Without the name, one word alone is a request only when it
    is an instant command ("undo"), and filler is none."""
    text = clean_transcript(text)
    if is_stop(text):
        return text
    if match := _ADDRESS.match(text):
        return clean_transcript(text[match.end() :])
    words = re.findall(r"\w+", text.lower())
    if " ".join(words) in _FILLER:
        return ""
    if len(words) < 2 and instant.match(text) is None:
        return ""
    return text


def note(line: str) -> None:
    """One line in brain.log. Never the words heard: only what was done with them."""
    print(f"Hands-free: {line}", file=sys.stderr, flush=True)


class HandsFree:
    name = PROVIDER

    def __init__(self, session):
        if not session.owner or session.mode != "drive" or not session.consent:
            raise ValueError("Hands-free requires Drive consent and the local brain started by this app.")
        if not session.cfg.provider.startswith("chatgpt:"):
            raise ValueError("Select your ChatGPT plan and reconnect to start Hands-free.")
        spec = session.cfg.stt
        if not local_speech.is_local(spec):
            spec = local_speech.downloaded() or local_speech.DEFAULT
        if problem := local_speech.problem(spec):
            raise ValueError(problem)
        # Never use the cloud speech fallback, even if push-to-talk uses it.
        self.recognizer = make_stt(spec, session.cfg)
        self.session = session
        self.vad = EnergyVAD(rate=RATE, hangover_ms=680)
        self.job = None
        self.busy = False
        self.pending = None
        local_speech.preload(spec)
        note(f"listening with {spec} on this computer")

    @property
    def backend(self):
        return self

    def active(self):
        s = self.session
        return s.live is self and not s.closing and s.mode == "drive" and s.consent and not s.guard_tripped()

    def feed_audio(self, payload: bytes):
        if not self.active():
            return
        for event in self.vad.feed(payload, emit_speech=False):
            if event.kind == "start":
                self.busy = self.session.turn_busy()
            elif event.kind == "end" and len(event.pcm) < self.vad.max_utterance_s * RATE * 2:
                # Never submit a cut-off command or build up a backlog.
                if self.job is None or self.job.done():
                    self.job = asyncio.create_task(self.recognize(event.pcm, self.busy or self.session.turn_busy()))
                else:
                    # Keep at most one more phrase for Stop, including during a cold model load.
                    self.pending = event.pcm

    async def recognize(self, pcm: bytes, busy: bool):
        s = self.session
        try:
            while self.active():
                began = time.perf_counter()
                text = command(await self.recognizer.transcribe(pcm, RATE))
                took = f"{len(pcm) / 2 / RATE:.1f} s of speech, recognized in {(time.perf_counter() - began) * 1000:.0f} ms"
                if not self.active():
                    return
                if is_stop(text):
                    note(f"heard stop ({took})")
                    await s.stop()
                    if s.live is self:
                        await s.live_stop()
                    return
                if not text:
                    note(f"nothing to act on ({took})")
                elif busy or self.pending or s.turn_busy():
                    note(f"heard a request while a task was running; not started ({took})")
                else:
                    note(f"heard a request of {len(text.split())} words; starting it ({took})")
                    await s.emit("live.transcript", role="user", text=text, final=True)
                    if self.active() and not s.turn_busy():
                        await s.heard(text)
                if self.pending is None:
                    return
                pcm, self.pending = self.pending, None
                busy = True
        except Exception as exc:
            note(f"speech recognition failed ({type(exc).__name__})")
            if s.live is self:
                await s.live_stop(reason="Hands-free stopped. Check the on-device speech model in Settings > Voice.")

    def cancel_tools(self):
        self.pending = None
        self.vad = EnergyVAD(rate=RATE, hangover_ms=680)
        if self.job and self.job is not asyncio.current_task() and not self.job.done():
            self.job.cancel()
            return [self.job]
        return []

    async def close(self):
        await asyncio.gather(*self.cancel_tools(), return_exceptions=True)
