"""Local confirmation replies for Gemini Live. The cloud cannot answer its own question."""

from __future__ import annotations

import asyncio
import re
import time

from . import local_speech, steering
from .hands_free import ANSWER_HANGOVER_MS, RATE, VoiceCountdown, _words, command, note, only_answers
from .stt import make_stt
from .utterance import is_stop
from .vad import EnergyVAD

# A Live tool call has no trusted user task. Only a recent, explicit local
# request for the matching action can make a single Trash click eligible.
_TRASH = re.compile(
    r"(?:(?:please|now|okay|ok|just) )*"
    r"(?:select (?:all|everything)(?: of (?:them|these))?(?: and)? (?:then )?)?"
    r"(?:delete (?:it|this|that|them|these|those|all|everything|the selected)"
    r"(?: (?:emails|messages|conversations))?|move (?:it|them|these|those) to (?:the )?trash)(?: please)?"
)


class LiveAnswers(VoiceCountdown):
    @classmethod
    def create(cls, agent):
        s = agent.s
        if not (
            s.owner
            and s.mode == "drive"
            and s.consent
            and agent.backend.name.startswith(("gemini-live:", "gemini-duplex:"))
        ):
            return None
        spec = s.cfg.stt
        if not local_speech.is_local(spec) or local_speech.problem(spec):
            spec = local_speech.downloaded()
        if not spec:
            return None
        local_speech.preload(spec)
        return cls(agent, make_stt(spec, s.cfg))

    def __init__(self, agent, recognizer):
        self.agent, self.session, self.recognizer = agent, agent.s, recognizer
        self.vad = EnergyVAD(rate=RATE, hangover_ms=ANSWER_HANGOVER_MS)
        self.job = self.question = None
        self.trash_until = self.echo_until = float("-inf")
        self.over_reply = False
        self.request_scope = None
        self.blocked = False

    def active(self):
        s = self.session
        return s.live is self.agent and not s.closing and s.mode == "drive" and s.consent and not s.guard_tripped()

    def reset(self):
        if self.job and not self.job.done() and self.job is not asyncio.current_task():
            self.job.cancel()
        self.job = self.question = None
        self.over_reply = False
        self.vad = EnergyVAD(rate=RATE, hangover_ms=ANSWER_HANGOVER_MS, noise_db=self.vad.noise_db)
        self.trash_until = float("-inf")

    def requested_trash(self):
        return (
            self.active()
            and time.monotonic() < self.trash_until
            and self.request_scope is not None
            and self.request_scope == self.scope()
        )

    def scope(self):
        s = self.session
        app = s.target_app or s.state.get("frontmost_app")
        if not app or s.frames_held or s.ring.newest() is None:
            return None
        # The same app can return to a different view. A capture interruption
        # or any changed frame since the request requires an explicit answer.
        # Unchanged heartbeat frames do not count. No pixels are retained here.
        return (app, s.state.get("frontmost_bundle"), s.display, s.recent_work.generation, s.ring.changes)

    async def begin(self):
        # Do not join pre-prompt speech to a reply. Stop any queued playback
        # and never treat audio from the speakers as a spoken yes.
        self.reset()
        if self.session.clock.now() < self.agent.playing_until + 0.3:
            self.echo_until = time.monotonic() + 0.3
            self.agent._voice_dropped()
            await self.session.emit("live.activity", who="agent", active=False, interrupted=True)

    def feed(self, pcm):
        s = self.session
        if not self.active():
            return
        if pcm:
            self.last_pcm = time.monotonic()
        if not s.asking and not (s.cfg.confirm_auto_s or self.blocked):
            return
        if not s.asking and (time.monotonic() < self.echo_until or s.clock.now() < self.agent.playing_until + 0.3):
            self.reset()
            return
        for event in self.vad.feed(pcm, emit_speech=False):
            if event.kind == "start":
                self.question = s.asking
                # The voice detector opens a little after the first sound.
                # A reply overlapping speaker playback can veto the step,
                # but cannot authorize it or count as silence.
                self.over_reply = time.monotonic() - self.vad.start_ms / 1000 < self.echo_until
                # A display resize can clear RecentWork before client.state arrives.
                # Establish the current generation before sampling the request.
                if not self.question:
                    s.recent_work.sync(s)
                self.request_scope = self.scope()
                self.trash_until = float("-inf")
                if self.job and not self.job.done():
                    self.job.cancel()
                    if self.question:
                        s.resolve(self.question[0], False)
                        return
            elif event.kind == "end" and len(event.pcm) < self.vad.max_utterance_s * RATE * 2:
                self.job = asyncio.create_task(self.decode(event.pcm, self.question, self.over_reply))

    @staticmethod
    def stops(text):
        return is_stop(command(text)) or steering.stops(command(text))

    async def decode(self, pcm, question, over_reply):
        s = self.session
        try:
            text = await self.recognizer.transcribe(pcm, RATE)
            if not self.active() or s.asking != question or self.job is not asyncio.current_task():
                return
            if question:
                if not self.resolve_answer(text, question, over_reply=over_reply) and self.stops(text):
                    s.resolve(question[0], False)
                    await s.stop()
            elif request := command(text):
                # "Open the second one, not the first" is a request, although
                # it holds a word that refuses.
                if only_answers(text) or self.stops(text):
                    return
                self.blocked = False
                if _TRASH.fullmatch(" ".join(_words(request))):
                    self.trash_until = time.monotonic() + 20
        except Exception as exc:
            note(f"local Live recognition failed ({type(exc).__name__})")
            if question:
                s.resolve(question[0], False)
