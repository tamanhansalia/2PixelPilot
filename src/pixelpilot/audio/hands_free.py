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
from dataclasses import dataclass

from .. import instant
from . import local_speech
from .early import EarlyTranscriber, check_mode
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
_AGREE = set(
    "yes yeah yep yup yah ya sure ok okay confirm confirmed allow allowed approve approved proceed continue "
    "fine haan han".split()
)
_REFUSE = set("no nope nah cancel deny denied reject dont not never nahi nahin mat".split())
_AROUND = set(
    "go ahead do it that this please just and then now thanks thank you so well alright right is its "
    "thats theek hai karo kar".split()
)
_AGREE_PHRASES = ("go ahead", "do it", "please do", "kar do", "theek hai")
ANSWER_WORDS = 5
# Silence that ends a request, and the shorter one that ends an answer (ms).
HANGOVER_MS, ANSWER_HANGOVER_MS = 680, 500
HOLD_SECONDS = 45
# How long after a spoken reply ends its last sound can still reach the
# microphone (a Bluetooth speaker plays about a quarter second late).
REPLY_TAIL_MS = 300

SPEECH_HINT = (
    "This task was spoken and written down by speech recognition on this computer, so words may be misheard "
    '(for example "NewTeb" for "new tab", or a name written by its sound). Read it by how it sounds and by '
    'what is on screen, and do what the user most likely meant. Phrases such as "I want you to" are not part '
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


@dataclass
class Phrase:
    pcm: bytes
    busy: bool
    question: tuple[str, bool] | None
    early: EarlyTranscriber | None = None
    # Recorded while the app read a reply aloud, so it may be the app's own
    # voice; `user_spoke`: someone surely talked too (they began before the
    # reply or went on after it).
    over_reply: bool = False
    user_spoke: bool = False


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
        self.question = None
        self.use_early = check_mode(session.cfg.stt_early) != "off"  # this recognizer always runs locally
        # The app is reading a reply aloud (client.state `speaking`), with the
        # microphone open: until `reply_tail` samples after it ends, a phrase
        # counts only when it is a stop word. Matching its words against the
        # reply is not enough: the recognizer misheard about one in ten of the
        # app's own lines ("Opened YouTube" as "Welcome to YouTube").
        self.replying = False
        self.reply_tail = 0
        self.over_reply = self.user_spoke = False  # the open phrase
        self.early: EarlyTranscriber | None = None
        self.decoding: EarlyTranscriber | None = None
        self.pending: Phrase | None = None
        self.held = ""
        self.expiry: asyncio.TimerHandle | None = None
        self.reminder: asyncio.Task | None = None
        local_speech.preload(spec)
        note(f"listening with {spec} on this computer")

    @property
    def backend(self):
        return self

    def active(self):
        s = self.session
        return s.live is self and not s.closing and s.mode == "drive" and s.consent and not s.guard_tripped()

    def speaking(self, on: bool):
        """The app began (or ended) reading a reply aloud."""
        if on:
            if self.vad.utterance() and not self.over_reply:
                self.over_reply = self.user_spoke = True  # they were already talking
            self.replying, self.reply_tail = True, 0
        elif self.replying and not self.reply_tail:
            self.reply_tail = REPLY_TAIL_MS * RATE // 1000

    def reply_heard(self, samples: int):
        """Count down the tail after a reply; at its end, listen afresh, so the
        answer said next is not joined to the reply's own last words."""
        if not self.reply_tail:
            return
        self.reply_tail = max(0, self.reply_tail - samples)
        if self.reply_tail:
            return
        self.replying = False
        if self.vad.utterance() and self.vad.voiced:
            self.user_spoke = True  # the reply is over and someone still talks
            return
        if self.early:
            self.early.cancel()
            self.early = None
        self.over_reply = self.user_spoke = False
        self.vad = EnergyVAD(rate=RATE, hangover_ms=HANGOVER_MS, noise_db=self.vad.noise_db)

    def feed_audio(self, payload: bytes):
        if not self.active():
            return
        s = self.session
        self.reply_heard(len(payload) // 2)
        self.vad.hangover_ms = ANSWER_HANGOVER_MS if s.asking else HANGOVER_MS
        events = self.vad.feed(payload, emit_speech=False)
        if not events and self.early:
            self.early.feed(payload, self.vad.utterance)
        for event in events:
            if event.kind == "start":
                self.busy, self.question = s.turn_busy(), s.asking
                self.over_reply, self.user_spoke = self.replying, False
                if not self.busy and not self.question and not self.replying:
                    s.prime_planner()  # someone began to talk: the request can find its turn open
                if self.use_early and (self.job is None or self.job.done()):
                    # Use the quiet tail to decode locally. EarlyTranscriber throws
                    # away the snapshot if even a soft final word arrives later.
                    self.early = EarlyTranscriber(self.recognizer, RATE)
                    self.early.feed(self.vad.utterance(), self.vad.utterance)
            elif event.kind == "end":
                early, self.early = self.early, None
                if len(event.pcm) >= self.vad.max_utterance_s * RATE * 2:
                    if early:
                        early.cancel()
                    continue
                if early:
                    early.feed(payload, event.pcm)
                phrase = Phrase(
                    event.pcm, self.busy or s.turn_busy(), self.question, early, self.over_reply, self.user_spoke
                )
                self.over_reply = self.user_spoke = False
                if self.job is None or self.job.done():
                    self.decoding = early
                    self.job = asyncio.create_task(self.recognize(phrase))
                else:
                    # Never queue unbounded microphone audio behind a cold load.
                    self.pending = phrase

    def clear_held(self):
        self.held = ""
        if self.reminder:
            self.reminder.cancel()
            self.reminder = None
        if self.expiry:
            self.expiry.cancel()
            self.expiry = None

    async def notice(self, text: str):
        # Local overlay only. This must not start another turn or speak into the mic.
        await self.session.emit("live.transcript", role="agent", text=text, final=True)

    async def hold(self, text: str):
        replacing = bool(self.held)
        self.clear_held()
        self.held = text
        self.expiry = asyncio.get_running_loop().call_later(HOLD_SECONDS, self.clear_held)
        prefix = "Replaced held request" if replacing else f"Held for {HOLD_SECONDS} seconds"
        preview = text if len(text) <= 120 else text[:117] + "…"
        await self.notice(f"{prefix} — “{preview}”. When ready, say “run next” or “discard next”.")
        note("held one follow-up locally for explicit review")
        # The short-lived bubble often disappears behind a running task or
        # approval. Remind once at idle, never execute ambient speech on idle.
        jobs = {j for j in (self.session.job, self.session.list_job) if j is not None and not j.done()}
        if jobs and self.held == text:
            self.reminder = asyncio.create_task(self.remind_at_idle(jobs))

    async def remind_at_idle(self, jobs):
        # Cancelling this reminder must not cancel an active task or list.
        await asyncio.wait(jobs)
        if self.held and self.active() and not self.session.turn_busy() and not self.session.asking:
            try:
                await self.notice("A spoken request is waiting. Say “run next” or “discard next”.")
            except ConnectionError:
                return

    async def submit(self, text: str, busy: bool):
        s = self.session
        if not self.active() or s.asking:
            return
        words = " ".join(_words(text))
        if words == "discard next":
            self.clear_held()
            await self.notice("No request held.")
            return
        if words == "run next":
            if not self.held:
                await self.notice("No request held. Say your request again.")
                return
            if busy or s.turn_busy():
                await self.notice("Still busy. Say “run next” when ready.")
                return
            text = self.held
        elif busy or s.turn_busy():
            await self.hold(text)
            return
        self.clear_held()
        await s.emit("live.transcript", role="user", text=text, final=True)
        if self.active() and not s.asking:
            if s.turn_busy():
                await self.hold(text)
            else:
                # A pointer from an earlier push-to-talk is not a fresh pointing gesture.
                s.request_pointer = None
                await s.heard(text)

    async def decode(self, phrase: Phrase):
        began = time.perf_counter()
        heard = await phrase.early.take() if phrase.early else None
        self.decoding = None
        if heard is None:
            heard = await self.recognizer.transcribe(phrase.pcm, RATE)
        wait = (time.perf_counter() - began) * 1000
        note(f"{len(phrase.pcm) / 2 / RATE:.1f} s of sound, {wait:.0f} ms after end of speech")
        if phrase.over_reply and not is_stop(command(heard)):
            note("not acted on: heard while a reply was read aloud")
            if phrase.user_spoke and command(heard) and self.active():
                await self.notice("I was still talking. Please say that again.")
            return ""
        return heard

    async def recognize(self, phrase: Phrase):
        s = self.session
        try:
            while self.active():
                heard = await self.decode(phrase)
                if not self.active():
                    return
                text = command(heard)
                # A late answer belongs only to the exact prompt visible when
                # speech began. It must never approve the next operation.
                question = phrase.question
                answer = yes_no(heard) if question and question == s.asking else None
                if answer is not None:
                    key, by_voice = question
                    if answer and not by_voice:
                        await self.notice("This action needs a click to approve.")
                    else:
                        s.resolve(key, answer)
                elif is_stop(text):
                    await s.stop()
                    if s.live is self:
                        await s.live_stop()
                    return
                elif question or s.asking:
                    note("ignored a non-answer or an answer to an expired question")
                elif text:
                    # Decode an overlapping phrase before dispatching anything.
                    # Stop preempts the first command, even during model startup.
                    if self.pending:
                        following, self.pending = self.pending, None
                        later = command(await self.decode(following))
                        if not self.active():
                            return
                        if is_stop(later):
                            await s.stop()
                            if s.live is self:
                                await s.live_stop()
                            return
                        await self.submit(text, phrase.busy)
                        if later and not following.question and not s.asking:
                            await self.submit(later, True)
                    else:
                        await self.submit(text, phrase.busy)
                if self.pending is None:
                    return
                phrase, self.pending = self.pending, None
        except Exception as exc:
            note(f"voice input failed ({type(exc).__name__})")
            if s.live is self:
                await s.live_stop(reason="Hands-free stopped. Check the on-device speech model in Settings > Voice.")

    def cancel_tools(self):
        self.clear_held()
        for early in (self.early, self.decoding):
            if early:
                early.cancel()
        self.early = self.decoding = self.pending = None
        self.over_reply = self.user_spoke = False
        self.vad = EnergyVAD(rate=RATE, hangover_ms=HANGOVER_MS)
        if self.job and self.job is not asyncio.current_task() and not self.job.done():
            self.job.cancel()
            return [self.job]
        return []

    async def close(self):
        await asyncio.gather(*self.cancel_tools(), return_exceptions=True)
