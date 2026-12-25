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
# What an open microphone picks up between requests. A phrase made only of these words is no request.
_FILLER = set(
    "a ah alright and bye eh god hm hmm huh i mean mhm mm my never mind no nope oh ok okay right see so "
    "thank thanks the uh uhm um very much lot for watching well wow yeah yep yes you know all".split()
)
# Answers to the question on screen while the app waits for a yes or a no.
# A spoken answer to a question on screen: a short phrase made only of these
# words. A yes needs one word that means yes; any word that means no makes it a no.
_AGREE = set("yes yeah yep yup yah ya sure ok okay confirm confirmed allow allowed approve approved proceed continue "
             "fine haan han".split())
_REFUSE = set("no nope nah cancel deny denied reject dont not never nahi nahin mat".split())
_AROUND = set("go ahead do it that this please just and then now thanks thank you so well alright right is its "
              "thats theek hai karo kar".split())
_AGREE_PHRASES = ("go ahead", "do it", "please do", "kar do", "theek hai")
ANSWER_WORDS = 5
# Silence that ends a request, and the shorter one that ends an answer (ms).
HANGOVER_MS, ANSWER_HANGOVER_MS = 680, 500

SPEECH_HINT = (
    "This task was spoken and written down by speech recognition on this computer, so words may be misheard "
    '(for example "NewTeb" for "new tab", or a name written by its sound). Read it by how it sounds and by '
    "what is on screen, and do what the user most likely meant. Phrases such as \"I want you to\" are not part "
    "of what to type or search for."
)


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower().replace("'", "").replace("’", ""))


def yes_no(text: str) -> bool | None:
    """True for a spoken yes, False for a no, None for anything else.

    "Yeah, go ahead", "okay do it" and "no, don't" count; a request such as
    "go to Safari" or "do it in Chrome" does not: it has a word of its own."""
    text = clean_transcript(text)
    if match := _ADDRESS.match(text):
        text = text[match.end() :]
    said = _words(text)
    if not said or len(said) > ANSWER_WORDS or any(w not in _AGREE | _REFUSE | _AROUND for w in said):
        return None
    if any(w in _REFUSE for w in said):
        return False
    # "go ahead" and "do it" say yes without a yes word.
    return True if any(w in _AGREE for w in said) or " ".join(said) in _AGREE_PHRASES else None


def command(text: str) -> str:
    """The request in what was heard, or "" when there is nothing to act on.

    A stop word always counts. After the optional name, whatever follows is
    the request. Without the name, a phrase made only of filler words
    ("yeah", "thank you") is none; anything else is, one word included."""
    text = clean_transcript(text)
    if is_stop(text):
        return text
    if match := _ADDRESS.match(text):
        return clean_transcript(text[match.end() :])
    if all(word in _FILLER for word in _words(text)) and instant.match(text) is None:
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
        self.vad = EnergyVAD(rate=RATE, hangover_ms=HANGOVER_MS)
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
        # A one-word answer to a question on screen needs a shorter wait for
        # the end of speech than a request with pauses in it.
        self.vad.hangover_ms = ANSWER_HANGOVER_MS if self.session.asking else HANGOVER_MS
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
                heard = await self.recognizer.transcribe(pcm, RATE)
                text = command(heard)
                took = f"{len(pcm) / 2 / RATE:.1f} s of sound, recognized in {(time.perf_counter() - began) * 1000:.0f} ms"
                if not self.active():
                    return
                answer = yes_no(heard) if s.asking else None
                if answer is not None:
                    # The app is waiting for a yes or a no. A no always counts. A yes
                    # counts unless the question is one that must be clicked
                    # (credentials, a signature, a payment).
                    key, by_voice = s.asking
                    if answer and not by_voice:
                        note(f"heard yes, but this question needs a click ({took})")
                    else:
                        note(f"heard {'yes' if answer else 'no'} to the question on screen ({took})")
                        s.resolve(key, answer)
                elif is_stop(text):
                    note(f"heard stop ({took})")
                    await s.stop()
                    if s.live is self:
                        await s.live_stop()
                    return
                elif not text:
                    note(f"nothing to act on: {len(_words(heard))} word(s), none a request ({took})")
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
        self.vad = EnergyVAD(rate=RATE, hangover_ms=HANGOVER_MS)
        if self.job and self.job is not asyncio.current_task() and not self.job.done():
            self.job.cancel()
            return [self.job]
        return []

    async def close(self):
        await asyncio.gather(*self.cancel_tools(), return_exceptions=True)
