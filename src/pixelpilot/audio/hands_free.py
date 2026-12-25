"""Hands-free Drive: segment PCM on this computer, then submit addressed speech as a normal request."""

from __future__ import annotations

import asyncio
import re

from . import local_speech
from .stt import make_stt
from .utterance import clean_transcript, is_stop
from .vad import EnergyVAD

PROVIDER = "local-speech:drive"
RATE = 24000
_ADDRESS = re.compile(r"^(?:hey[,\s]+)?(?:(?:(?:two|2)\s*)?pixel\s*)?pilot\b[\s,.:;!?\-–—]*", re.I)


def command(text: str) -> str:
    """Ignore conversation. A standalone stop works even without an address."""
    text = clean_transcript(text)
    if is_stop(text):
        return text
    match = _ADDRESS.match(text)
    return clean_transcript(text[match.end() :]) if match else ""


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
                text = command(await self.recognizer.transcribe(pcm, RATE))
                if not self.active():
                    return
                if is_stop(text):
                    await s.stop()
                    if s.live is self:
                        await s.live_stop()
                    return
                if text and not busy and not self.pending and not s.turn_busy():
                    await s.emit("live.transcript", role="user", text=text, final=True)
                    if self.active() and not s.turn_busy():
                        await s.heard(text)
                if self.pending is None:
                    return
                pcm, self.pending = self.pending, None
                busy = True
        except Exception:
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
