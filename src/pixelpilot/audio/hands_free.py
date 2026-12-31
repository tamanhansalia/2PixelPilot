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

from .. import chrome_profiles, instant
from . import local_speech, steering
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
    "thank thanks the uh uhm um very much lot for watching well wow yeah yep yes you know all "
    # The tail of a request already made ("Review this page." ... "And then let me know."): it asks nothing.
    "let me then just".split()
)
# A remark about what just happened: praise, surprise, swearing. "Nice." started a task that took the screen
# (28 Dec 2026). Not while the app waits to hear something: "Perfect" can be the name of the song.
_REACTIONS = set(
    "nice great good cool perfect awesome amazing excellent lovely wonderful brilliant super fine sorry oops whoa "
    "woah damn shit fuck fucking hell bro dude man sir".split()
)
# Answers to the question on screen while the app waits for a yes or a no.
# A spoken answer to a question on screen: a short phrase made only of these
# words. A yes needs one word that means yes; any word that means no makes it a no.
_AGREE = set(
    "yes yeah yep yup yah ya sure ok okay confirm confirmed allow allowed approve approved proceed continue "
    "fine haan han".split()
)
_REFUSE = set("no nope nah cancel deny denied reject dont not never nahi nahin mat pause wait".split())
_AROUND = set(
    "go ahead do it that this please just and then now thanks thank you so well alright right is its "
    "thats theek hai karo kar".split()
)
_AGREE_PHRASES = ("go ahead", "do it", "please do", "kar do", "theek hai")
ANSWER_WORDS = 5
# Words beside a no that ask for nothing: "I said no", "No, not that".
_INSISTS = set("i said told you not oh hey my god".split())
# Silence that ends a request, and the shorter one that ends an answer (ms).
HANGOVER_MS, ANSWER_HANGOVER_MS = 680, 500
# Audio arrives in packets. A syllable that starts just before zero can
# cross the voice detector's 90 ms threshold after the timer message.
ANSWER_GRACE_S = 0.22
ANSWER_FINISH_S = 4.0
# How sure the speech model must be of words that do something (Transcript.sure). Measured 30 Dec 2026 with Parakeet
# v3: this drops 13 of 16 noises that came out as a request, and 1 of 231 spoken ones, which was misheard.
SURE = 0.5
# "Yeah." and "Okay." are what a noise most often comes out as: 16 of 482, at 0.67 at most.
SURE_YES = 0.7
_NOISY_YES = {"yeah", "ok", "okay"}
# Requests said while a task runs wait in line and start by themselves when it
# ends: at most this many, so an open microphone beside a talking video cannot
# line up task after task.
MAX_WAITING = 3
# How often the line looks again while a turn is held without a job to wait
# for (a stop in progress, a question on screen).
IDLE_POLL_S = 0.05
# How long after a spoken reply ends its last sound can still reach the
# microphone (a Bluetooth speaker plays about a quarter second late).
REPLY_TAIL_MS = 300

# A request cut off by a pause ("I want to search the song and the name is"):
# how much longer to listen for its other half, and for how many halves.
REST_MS, MAX_RESTS = 1500, 3
# A request may be this long. The voice detector's own 20 s cut the start off a longer one and ran its end.
MAX_REQUEST_S = 60.0
TOO_LONG = "That was too long. Say it in parts."
# How much of an overlong recording is written down, to tell someone talking from a loud fan.
OVERLONG_TAIL_S = 10
# After "wait" or "don't send it" stopped a task, how long what is said next is still about it.
INSTEAD_S = 15.0
# Words no request ends on. The speech model also leaves the full stop off a
# sentence that was cut short and writes one when it was finished ("Tell me
# what this is."), so both must hold (`unfinished`).
_DANGLING = set(
    "a an the my your our their and or but of for to from with into than because if called named titled until till".split()
)
# Cut off here, a request says the opposite of what was meant ("Delete everything except", "Don't"). The speech model
# writes a full stop after these too ("Write an email to John saying."), so it does not count.
_REVERSES = {"except", "without", "unless", "dont"}
_NEVER_LAST = _REVERSES | {"saying"}
NO_END = "I did not hear the end of that. Please say it again."
# ... but "what is this about" and "what is she saying" are whole.
_ABOUT, _ASKS = {"about", "saying"}, {"what", "who", "which", "whom", "all"}
_IS = {"is", "are", "was"}  # ... but "here it is" and "what this is" end on these
_IS_AFTER = set("i it this that he she we you there they these those what who where which".split())
# "Okay, now open" and nothing after it. "Leave it open" is a whole request.
_NO_OBJECT = re.compile(r"(?:^|\b(?:to|you|here|okay|ok|now|please|and|then)[,.\s]+)(?:open|type)$", re.I)
_HESITATION = set("ah eh er erm hm hmm mhm mm uh uhm um".split())

SPEECH_HINT = (
    "This task was spoken and written down by speech recognition on this computer, so words may be misheard "
    '(for example "NewTeb" for "new tab", or a name written by its sound). Read it by how it sounds and by '
    'what is on screen, and do what the user most likely meant. Phrases such as "I want you to" are not part '
    "of what to type or search for."
)


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower().replace("'", "").replace("’", ""))


def yes_no(text: str, *, deleting: bool = False) -> bool | None:
    """True for a spoken yes, False for a no, None for anything else.

    "Yeah, go ahead", "okay do it" and "no, don't" count; a request such as
    "go to Safari" or "do it in Chrome" does not: it has a word of its own."""
    text = clean_transcript(text)
    if match := _ADDRESS.match(text):
        text = text[match.end() :]
    said = _words(text)
    if any(w in _REFUSE for w in said):
        return False  # "No, don't delete those" is a veto too.
    if " ".join(said) in {"i approve", "i approve that", "allow this action", "approve this action"}:
        return True
    if (
        deleting
        and said
        and said[0] in {"yes", "yeah", "yep"}
        and said[1:] in (["delete"], ["delete", "it"], ["delete", "them"], ["delete", "those"], ["delete", "these"])
    ):
        return True
    if not said or len(said) > ANSWER_WORDS or any(w not in _AGREE | _REFUSE | _AROUND for w in said):
        return None
    # "go ahead" and "do it" say yes without a yes word.
    return True if any(w in _AGREE for w in said) or " ".join(said) in _AGREE_PHRASES else None


def sure(heard: str, least: float = SURE) -> bool:
    """Did someone say this? Noise comes out as words the model is not sure
    of. A recognizer that does not say how sure it is counts as sure."""
    return getattr(heard, "sure", 1.0) >= least


def sure_yes(heard: str) -> bool:
    """A yes clear enough to act on."""
    return sure(heard, SURE_YES if set(_words(clean_transcript(heard))) <= _NOISY_YES else SURE)


def always_counts(heard: str) -> bool:
    """A stop, a wait or a no, however unclear: heard wrongly, it costs one more try."""
    text = command(heard)
    if is_stop(text) or steering.stops(text) or steering.holds(text):
        return True
    return yes_no(heard) is False and only_answers(heard)


def only_answers(text: str) -> bool:
    """A yes or a no and nothing more, so there is no request in it to lose.
    "Pause the music" and "Open the second one, not the first" hold a word
    that refuses, but ask for something."""
    said = _words(clean_transcript(text))
    if yes_no(text, deleting=True) is True or steering.holds(text):
        return True
    return any(w in _REFUSE for w in said) and all(w in _AGREE | _REFUSE | _AROUND | _INSISTS for w in said)


def command(text: str, asked: bool = False) -> str:
    """The request in what was heard, or "" when there is nothing to act on.

    A stop word always counts. After the optional name, whatever follows is
    the request. Without the name, a phrase made only of filler words
    ("yeah", "thank you") or of a remark ("nice!") is none; anything else is,
    one word included. `asked`: the last task ended on a question to the user,
    so "perfect" may be the answer."""
    text = clean_transcript(text)
    if is_stop(text):
        return text
    if match := _ADDRESS.match(text):
        return clean_transcript(text[match.end() :])
    ignored = _FILLER if asked else _FILLER | _REACTIONS
    if all(word in ignored for word in _words(text)) and instant.match(text) is None:
        return ""
    return text


def reverses(text: str) -> bool:
    """Does it end on a word whose missing half would turn the request around?"""
    said = _words(clean_transcript(text))
    return bool(said) and (said[-1] in _REVERSES or said[-2:] == ["do", "not"])


def unfinished(text: str) -> bool:
    """Was this request cut off by a pause, so its other half is still to come?

    Only when the last word is one a request cannot end on, and the speech
    model wrote no full stop (or the word never ends one). Everything else is
    a whole request and starts at once, as before: a wrong yes here costs
    REST_MS, a wrong no nothing new."""
    text = clean_transcript(text)
    if chrome_profiles.incomplete(text):
        return True
    said = _words(text)
    last = said[-1] if said else ""
    if last in _ABOUT and _ASKS & set(said):
        return False
    if (last in _NEVER_LAST or reverses(text)) and text[-1] not in "!?":
        return True
    if not text or text[-1] in ".!?…":
        return False
    intent = instant.match(text)
    if intent is not None and intent.kind not in ("open", "type"):
        return False  # "press a"
    if not said:
        return False
    if last in _IS:
        return len(said) > 1 and said[-2] not in _IS_AFTER
    return last in _DANGLING | _ABOUT or text[-1] == "," or bool(_NO_OBJECT.search(text))


def joined(before: str, heard: str) -> str:
    """An unfinished request and what was said next, as one request. Words
    that start nothing by themselves ("me", "right", "all") can finish a
    sentence, a "hmm" cannot. Someone who starts the sentence over ("I want
    to search the ... I want to search the song Riptide") said it once."""
    more = clean_transcript(heard)
    said = _words(more)
    if all(w in _HESITATION for w in said):
        return before
    if len(said) > 2 and said[:2] == _words(before)[:2]:
        return more
    if chrome_profiles.incomplete(before) and re.match(r"^files?\b", more, re.I):
        return before.rstrip(" .,…-") + more
    if unfinished(before):
        before = before.rstrip(" .")  # "Write an email to John saying." went on
    return f"{before} {more}"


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
    # Begun right after the phrase before it, as the other half of a sentence is.
    soon: bool = False
    # As long as a request may be, so its end is missing; and what was said
    # after such a one with no pause between: the rest of it.
    full: bool = False
    goes_on: bool = False
    # The question the last task ended on (Session.open_question), as it stood when these words began.
    ended_on: tuple | None = None


class VoiceCountdown:
    """A client timer can finish while the local microphone is still decoding."""

    timed_question: str | None = None
    last_answered = float("-inf")
    last_pcm = float("-inf")

    def countdown_ended(self, key: str, automatic: str) -> None:
        """Keep the socket reading audio while the last syllable is recognized.

        An explicit reply wins. Speech that cannot be resolved is not silence.
        A timer belongs to one question and can never answer a later one.
        """
        s = self.session
        future = s.pending.get(key)
        if not future or future.done() or not s.asking or s.asking[0] != key or key == self.timed_question:
            return
        self.timed_question = key
        loop = asyncio.get_running_loop()

        def decide():
            if future.done() or not s.asking or s.asking[0] != key:
                return
            if not self.active() or time.monotonic() - self.last_pcm > 1:
                note("countdown cancelled: microphone audio unavailable")
                s.resolve(key, False)
                return
            listening = bool(self.vad.utterance()) or (self.job and not self.job.done())
            if self.question != s.asking and not listening:
                s.resolve(key, automatic)
                return
            # The VAD saw speech during this question. A yes or no goes
            # straight to the same future in recognize(), even after zero.
            self.heard_at_zero(key, automatic, listening, future)

        timer = loop.call_later(ANSWER_GRACE_S, decide)
        future.add_done_callback(lambda _: timer.cancel())

    def heard_at_zero(self, key, automatic, listening, future):
        """There was a sound during the countdown, and no answer yet."""
        note("countdown held for a spoken answer")
        delay = ANSWER_FINISH_S if listening else 0
        limit = asyncio.get_running_loop().call_later(delay, self.session.resolve, key, None)
        future.add_done_callback(lambda _: limit.cancel())

    def resolve_answer(self, heard, question, *, over_reply=False):
        s = self.session
        if not question or question != s.asking:
            return False
        answer = yes_no(heard, deleting=s.asking_delete)
        if answer is None:
            return False
        key, by_voice = question
        if answer and (over_reply or not by_voice or not sure_yes(heard)):
            return False
        note("approval by voice" if answer else "declined by voice")
        s.resolve(key, answer)
        return True


class HandsFree(VoiceCountdown):
    name = PROVIDER

    redirecting = False  # a correction is being sent: what waits must not start in between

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
        self.vad = self.detector()
        self.job = None
        self.busy = False
        self.question = self.ended_on = None
        # What was heard during the question on screen that is no answer:
        # (its id, 1 for unclear words or 2 for clear ones). Noise leaves none.
        self.doubt: tuple[str, int] = ("", 0)
        self.asked_again = ""  # the question whose countdown was started over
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
        # Requests said while a task ran, in the order said, and the job that
        # starts each one when the task before it has ended.
        self.waiting: list[str] = []
        self.runner: asyncio.Task | None = None
        # A request cut off by a pause: its words so far, whether a task ran
        # when they were said, how many times it waited, and until when.
        self.partial = ""
        self.partial_busy = False
        self.rests = 0
        self.rest: asyncio.TimerHandle | None = None
        # Sound since the last phrase ended (samples), and whether it was cut
        # at MAX_REQUEST_S; whether that one held words, so its rest must not run.
        self.since_end: int | None = None
        self.was_full = self.soon = self.goes_on = self.too_long = False
        self.instead_until = float("-inf")
        self.english = (getattr(session.cfg, "stt_language", "") or "en").lower().startswith("en")
        local_speech.preload(spec)
        note(f"listening with {spec} on this computer")

    @staticmethod
    def detector(**kwargs) -> EnergyVAD:
        return EnergyVAD(rate=RATE, hangover_ms=HANGOVER_MS, max_utterance_s=MAX_REQUEST_S, **kwargs)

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
        if self.vad.utterance() and (self.vad.voiced or self.question):
            # Keep even a short, already quiet "no" until its endpoint.
            self.user_spoke = self.user_spoke or self.vad.voiced
            return
        if self.early:
            self.early.cancel()
            self.early = None
        self.over_reply = self.user_spoke = False
        self.vad = self.detector(noise_db=self.vad.noise_db)

    def feed_audio(self, payload: bytes):
        if not self.active():
            return
        if payload:
            self.last_pcm = time.monotonic()
        s = self.session
        self.reply_heard(len(payload) // 2)
        if self.since_end is not None:
            self.since_end += len(payload) // 2
        self.vad.hangover_ms = ANSWER_HANGOVER_MS if s.asking else HANGOVER_MS
        events = self.vad.feed(payload, emit_speech=False)
        if not events and self.early:
            self.early.feed(payload, self.vad.utterance)
        for event in events:
            if event.kind == "start":
                self.busy, self.question, self.ended_on = s.turn_busy(), s.asking, s.open_question
                quiet_ms = float("inf") if self.since_end is None else self.since_end * 1000 / RATE
                self.soon = quiet_ms <= REST_MS
                self.goes_on = self.was_full and quiet_ms <= HANGOVER_MS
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
                pcm = event.pcm
                self.since_end, self.was_full = 0, len(pcm) >= self.vad.max_utterance_s * RATE * 2
                if self.was_full:
                    # Neither its start nor its end may run alone: only
                    # whether it held words is asked of it (decode).
                    if early:
                        early.cancel()
                    early, pcm = None, pcm[-OVERLONG_TAIL_S * RATE * 2 :]
                if early:
                    early.feed(payload, pcm)
                phrase = Phrase(
                    pcm,
                    self.busy or s.turn_busy(),
                    self.question,
                    early,
                    self.over_reply,
                    self.user_spoke,
                    self.soon,
                    self.was_full,
                    self.goes_on,
                    self.ended_on,
                )
                self.over_reply = self.user_spoke = False
                if self.job is None or self.job.done():
                    self.decoding = early
                    self.job = asyncio.create_task(self.recognize(phrase))
                elif self.pending is not None:
                    # Never overwrite an undecoded "no" or "stop" under load.
                    # Stop instead of acting on a partial sequence of phrases.
                    self.job.cancel()
                    self.job = asyncio.create_task(self.stop_overflow())
                else:
                    # Never queue unbounded microphone audio behind a cold load.
                    self.pending = phrase

    async def stop_overflow(self):
        if self.active():
            await self.session.stop()
            await self.session.live_stop(reason="Speech recognition fell behind. Stopped before continuing.")

    def stop_waiting(self):
        if self.rest:
            self.rest.cancel()
            self.rest = None

    def take_partial(self) -> tuple[str, bool]:
        """The unfinished request, which is then no longer waiting."""
        self.stop_waiting()
        text, busy = self.partial, self.partial_busy
        self.partial, self.partial_busy, self.rests = "", False, 0
        return text, busy

    def wait_for_rest(self):
        self.stop_waiting()
        self.rest = asyncio.get_running_loop().call_later(REST_MS / 1000, self.no_rest)

    def no_rest(self):
        """Nothing more was said: the request goes as it is, as it always did
        (but never "Delete everything except")."""
        self.rest = None
        if not self.partial or not self.active():
            return
        if self.vad.utterance() or (self.job is not None and not self.job.done()):
            self.wait_for_rest()  # someone is talking, or a phrase is being written down: it may be the other half
            return
        self.job = asyncio.create_task(self.submit_partial())

    async def submit_partial(self):
        text, busy = self.take_partial()
        note("an unfinished request got no other half")
        try:
            if steering.bare_no(text) or steering.holds(text):
                note("nothing followed; there is no request in it")
            elif reverses(text):
                await self.notice(NO_END)
            elif self.session.asking:
                await self.wait(text)  # never lost to a question that came up meanwhile
            else:
                await self.submit(text, busy)
        except Exception as exc:
            await self.failed(exc)
            return
        if self.pending:  # said while this was sent: "stop" must not wait for a next phrase
            phrase, self.pending = self.pending, None
            await self.recognize(phrase)

    def doubted(self, heard: str, key: str) -> None:
        """Words during a question that did not answer it."""
        # Not `command(heard)` alone: "Oops" is no request, but no silence either.
        if yes_no(heard) is True or not command(heard, asked=True):
            return
        level = 2 if sure(heard) else 1
        self.doubt = (key, max(level, self.doubt[1] if self.doubt[0] == key else 0))

    def heard_at_zero(self, key, automatic, listening, future):
        task = asyncio.create_task(self.weigh(key, automatic, listening, future))
        future.add_done_callback(lambda _: task.cancel())

    async def weigh(self, key, automatic, listening, future):
        """The countdown ran out and something was heard during it. A noise is
        silence: the step goes ahead. Unclear words, or a sound at the very
        end: ask once more, with a new countdown (1 of 75 spoken noes came out
        as nothing, and there must be time to say it again). Clear words that
        are no answer: wait for one. Nothing here stops the task, which is
        what a cough did on 30 Dec 2026."""
        s = self.session
        limit = time.monotonic() + ANSWER_FINISH_S
        try:
            while self.vad.utterance() or (self.job and not self.job.done()):
                if time.monotonic() < limit:
                    await asyncio.sleep(IDLE_POLL_S)
                    continue
                # A sound that does not end (music, a fan), or a slow computer.
                sound = self.vad.utterance()[-OVERLONG_TAIL_S * RATE * 2 :]
                heard = await self.recognizer.transcribe(sound, RATE) if sound else None
                if future.done():
                    return
                if heard is not None and self.resolve_answer(heard, s.asking, over_reply=self.over_reply):
                    return
                if heard is None or (self.over_reply and yes_no(heard)):
                    self.doubt = (key, 2)
                else:
                    self.doubted(heard, key)
                break
            level = self.doubt[1] if self.doubt[0] == key else 0
            if future.done() or not self.active():
                return
            first = self.asked_again != key
            if not level and not (listening and first):
                note("only noise during the countdown: it counts as silence")
                s.resolve(key, automatic)
                return
            again = level < 2 and first
            self.doubt = ("", 0)
            if again:
                self.asked_again, self.timed_question = key, None
                if not self.vad.utterance():
                    self.question = None  # the new countdown starts in silence
            note("unclear sound during the countdown: asking " + ("once more" if again else "until it is answered"))
            await self.notice("I did not catch that. Please say yes or no." if level < 2 else "Please say yes or no.")
            await s.ask_again(key, countdown=again)
        except Exception as exc:
            note(f"could not tell what was said ({type(exc).__name__})")
            s.resolve(key, None)

    async def failed(self, exc: Exception):
        note(f"voice input failed ({type(exc).__name__})")
        if self.session.live is self:
            await self.session.live_stop(
                reason="Hands-free stopped. Check the on-device speech model in Settings > Voice."
            )

    async def whole(self, heard: str, text: str, busy: bool) -> tuple[str, bool] | None:
        """The request to submit for a phrase, joined to the unfinished one
        before it; None while the rest of it is still awaited. `heard` is
        what was said, `text` the request in it."""
        rests = self.rests
        if self.partial:
            before, was_busy = self.take_partial()
            text, busy = joined(before, heard), busy or was_busy
        if rests >= MAX_RESTS or not self.english or not unfinished(text):
            return text, busy
        self.partial, self.partial_busy, self.rests = text, busy, rests + 1
        note("the request sounds unfinished; listening for the rest")
        await self.session.emit("live.transcript", role="user", text=f"{text} …", final=False)
        return None

    def clear_waiting(self):
        self.waiting.clear()
        runner, self.runner = self.runner, None
        if runner and runner is not asyncio.current_task() and not runner.done():
            runner.cancel()

    async def notice(self, text: str):
        # Local overlay only. This must not start another turn or speak into the mic.
        await self.session.emit("live.transcript", role="agent", text=text, final=True)

    async def wait(self, text: str, first: bool = False):
        """A request said while a task runs: it starts by itself when the task
        has ended, after the ones said before it. Nothing to say or press.
        `first`: it was already next and a task took the turn before it.

        The line is kept here, not in the session's task list (queue_next):
        that one refuses an instant command ("scroll down") while a task runs
        and ends at a task that failed. Here each request starts exactly as
        one said at the moment the task ended would."""
        if first:
            self.waiting.insert(0, text)
        elif len(self.waiting) >= MAX_WAITING:
            note("a request said during a task was not kept: the line is full")
            await self.notice(f"{MAX_WAITING} requests are waiting already. Say that one again after them.")
            return
        else:
            self.waiting.append(text)
            preview = text if len(text) <= 120 else text[:117] + "…"
            # Shown as the user's words, marked as next; the tag stays on the running task.
            await self.session.emit("live.transcript", role="user", text=f"Next: {preview}", final=False)
            note("a request said during a task waits; it starts when the task ends")
        if self.waiting and (self.runner is None or self.runner.done()):
            self.runner = asyncio.create_task(self.run_waiting())

    async def run_waiting(self):
        """Start each waiting request when nothing runs any more, as if it
        were said at that moment. A task that was stopped (Stop, Esc twice, a
        takeover, a declined question) starts nothing after it."""
        s = self.session
        try:
            while self.waiting and self.active():
                jobs = {j for j in (s.job, s.list_job) if j is not None and not j.done()}
                if jobs:
                    before = s.last_end
                    # Waiting must not cancel the task or the list when this job is cancelled.
                    await asyncio.wait(jobs)
                    ended = s.last_end
                    if self.waiting and ended is not before and ended[1] == "stopped":
                        note(f"the task was stopped: {len(self.waiting)} waiting request(s) not started")
                        rest = "request was" if len(self.waiting) == 1 else "requests were"
                        self.waiting.clear()
                        if self.active():
                            await self.notice(f"Stopped. The next {rest} not started.")
                    continue
                if s.turn_busy() or s.asking or self.redirecting:
                    await asyncio.sleep(IDLE_POLL_S)
                    continue
                text = self.waiting.pop(0)
                if not await self.send(text):
                    self.waiting.insert(0, text)
                    await asyncio.sleep(IDLE_POLL_S)
        except ConnectionError:
            pass  # the app went away: its session is closing
        except Exception as exc:
            note(f"a waiting request did not start ({type(exc).__name__})")
        finally:
            if not self.active():
                self.waiting.clear()

    def answers_it(self, heard: str) -> bool:
        """Only a yes or a no, for the question the last task ended on."""
        if self.partial or not self.session.answerable():
            return False
        return sure_yes(heard) if yes_no(heard) is True else only_answers(heard)

    async def send(self, text: str, question=None) -> bool:
        """Hand one request to the session. False when a task or a question
        took the turn first: the request still waits. `question`: these words
        answer it (Session.listen)."""
        s = self.session
        await s.emit("live.transcript", role="user", text=text, final=True)
        if not self.active():
            return True  # listening ended meanwhile: nothing starts
        if s.asking or s.turn_busy():
            return False
        self.instead_until = float("-inf")
        # A pointer from an earlier push-to-talk is not a fresh pointing gesture.
        s.request_pointer = None
        await s.heard(text, **({"question": question} if question else {}))
        return True

    async def hold(self, text: str):
        """ "Wait", "don't send it": the task stops at once, like at "stop", but
        listening goes on, because what to do instead usually follows."""
        s = self.session
        waited = len(self.waiting)
        self.clear_waiting()
        self.take_partial()
        note("the task was stopped by voice; listening goes on")
        await s.emit("live.transcript", role="user", text=text, final=True)
        await s.stop(listening=True)
        self.instead_until = time.monotonic() + INSTEAD_S
        if self.active():
            rest = " What was waiting will not start." if waited else ""
            await self.notice(f"Stopped.{rest} What should I do instead?")

    async def steer(self, text: str, soon: bool = False) -> bool:
        """Words about the task that runs, or was stopped a moment ago, act on
        it now (steering.py) instead of waiting in line behind it."""
        s = self.session
        if not self.english:
            return False
        if steering.holds(text):
            if s.turn_busy():
                await self.hold(text)
                return True
            return time.monotonic() < self.instead_until  # said again: it has stopped already
        if s.correctable() is None:
            return False
        if steering.corrects(text) or (time.monotonic() < self.instead_until and s.plain_request(text)):
            await self.redirect(text)
            return True
        if soon and steering.adds(text) and s.untouched():
            await self.redirect(text, "more")
            return True
        return False

    async def redirect(self, text: str, about: str = "correction"):
        """The running task goes on with these words in it (Session.correct).
        What waits in line still starts after it."""
        s = self.session
        self.redirecting, self.instead_until = True, float("-inf")
        try:
            await s.emit("live.transcript", role="user", text=text, final=True)
            if self.active():
                s.request_pointer = None
                await s.heard(text, about)
        finally:
            self.redirecting = False

    async def submit(self, text: str, busy: bool, soon: bool = False):
        """`busy`: a task ran when the phrase began. If it has ended since and
        nothing waits, the request starts now, as one said a moment later would."""
        s = self.session
        if not self.active() or s.asking or steering.bare_no(text) or await self.steer(text, soon):
            return
        if s.turn_busy() or self.waiting:
            if only_answers(text):
                # "Okay, go ahead" while it works asks for nothing. Started
                # after it, it would answer a question nobody had heard yet.
                note("not kept waiting: a yes or a no to nothing that was asked")
                return
            await self.wait(text)
        elif not await self.send(text):
            await self.wait(text, first=True)

    async def decode(self, phrase: Phrase):
        began = time.perf_counter()
        heard = await phrase.early.take() if phrase.early else None
        self.decoding = None
        if heard is None:
            heard = await self.recognizer.transcribe(phrase.pcm, RATE)
        wait = (time.perf_counter() - began) * 1000
        note(f"{len(phrase.pcm) / 2 / RATE:.1f} s of sound, {wait:.0f} ms after end of speech")
        rest = phrase.goes_on and self.too_long
        self.too_long = rest or (phrase.full and bool(command(heard)))
        if self.too_long and not is_stop(command(heard)):
            note("not acted on: longer than a request may be")
            self.take_partial()  # nor does the half before it run alone
            if not rest and self.active():
                await self.notice(TOO_LONG)
            self.too_long = phrase.full
            return ""
        if phrase.over_reply and not (is_stop(command(heard)) or steering.stops(command(heard))):
            if phrase.question and yes_no(heard) is False:
                return heard  # a possible echo can veto, never approve
            note("not acted on: heard while a reply was read aloud")
            if phrase.user_spoke and command(heard) and self.active():
                await self.notice("I was still talking. Please say that again.")
            if phrase.question and (phrase.user_spoke or yes_no(heard)):
                self.doubt = (phrase.question[0], 2)  # someone may have answered: ask, do not go ahead
            return ""
        if not (sure(heard) or phrase.question or self.session.asking or self.partial or always_counts(heard)):
            note("not acted on: the words were not clear")
            if not phrase.busy and len(_words(command(heard))) > 1 and self.active():
                await self.notice("I did not catch that. Please say it again.")
            return ""
        return heard

    async def recognize(self, phrase: Phrase):
        s = self.session
        try:
            while self.active():
                heard = await self.decode(phrase)
                if not self.active():
                    return
                text = command(heard, asked=s.last_end is not None and s.last_end[1] == "asked")
                # A late answer belongs only to the exact prompt visible when
                # speech began. It must never approve the next operation.
                question = phrase.question
                # Something "No, stop" can be about: a task, a question, or a reply read aloud.
                running = phrase.busy or s.turn_busy() or phrase.over_reply or bool(question or s.asking)
                answers = only_answers(heard)
                if (
                    (question or s.asking)
                    and not (answers or phrase.over_reply or steering.stops(text))
                    and steering.corrects(text)
                    and self.english
                    and s.correctable()
                ):
                    # "No, archive it instead" declines the step and says what
                    # to do. Never a yes, whatever else is in it.
                    await self.redirect(text)
                elif self.resolve_answer(heard, question):
                    if yes_no(heard) is False and not (answers or phrase.over_reply or steering.stops(text)):
                        await self.notice("I took that as a no. If you want something else, please say it again.")
                elif question and question == s.asking and yes_no(heard, deleting=s.asking_delete):
                    if question[1]:  # "Yeah." is also what a cough sounds like
                        note("ignored a yes that was not clear")
                        await self.notice("Was that a yes? Please say it again.")
                    elif sure_yes(heard):
                        await self.notice("This action needs a click to approve.")
                elif is_stop(text) or (running and steering.stops(text)):
                    await s.stop()
                    if s.live is self:
                        await s.live_stop()
                    return
                elif question or s.asking:
                    note("ignored a non-answer or an answer to an expired question")
                    if question and question == s.asking:
                        self.doubted(heard, question[0])
                    if text and not answers and sure(heard):
                        await self.notice(
                            "Please answer yes or no first. Then say that again."
                            if s.asking
                            else "That question has closed. Please say that again."
                        )
                elif s.turn_busy() and self.english and steering.holds(text):
                    await self.hold(text)
                    if unfinished(text):  # "Don't" ... "send it" must not become "send it"
                        self.partial, self.rests = text, 1
                elif s.turn_busy() and self.english and not self.partial and steering.bare_no(heard):
                    # "No." and a pause, then "the blue one": one correction.
                    self.partial, self.partial_busy, self.rests = clean_transcript(heard), True, 1
                elif phrase.ended_on is not None and phrase.ended_on is s.open_question and self.answers_it(heard):
                    # "Should I delete these?" "Yes." Only words begun after it was asked.
                    if not await self.send(clean_transcript(heard), phrase.ended_on):
                        note("ignored an answer: something else runs now")
                elif time.monotonic() - self.last_answered < 3 and answers:
                    note("ignored an answer said twice")
                elif text or (self.partial and heard.strip()):  # nothing heard (or the app's own voice): wait on
                    busy = phrase.busy
                    # Decode an overlapping phrase before dispatching anything.
                    # Stop preempts the first command, even during model startup.
                    if self.pending and not self.pending.question:
                        following, self.pending = self.pending, None
                        more = await self.decode(following)
                        later = command(more)
                        if not self.active():
                            return
                        if is_stop(later) or steering.stops(later):
                            await s.stop()
                            if s.live is self:
                                await s.live_stop()
                            return
                        if self.partial:
                            before, was_busy = self.take_partial()
                            text, busy = joined(before, heard), busy or was_busy
                        if later and self.english and unfinished(text) and not following.question:
                            text, later = joined(text, more), ""
                        await self.submit(text, busy, phrase.soon)
                        if later and not following.question and not s.asking:
                            await self.submit(later, True, following.soon)
                    elif ready := await self.whole(heard, text, busy):
                        await self.submit(*ready, phrase.soon)
                if self.partial and not self.rest:
                    self.wait_for_rest()
                if self.pending is None:
                    return
                phrase, self.pending = self.pending, None
        except Exception as exc:
            await self.failed(exc)

    def cancel_tools(self):
        self.clear_waiting()
        self.take_partial()
        for early in (self.early, self.decoding):
            if early:
                early.cancel()
        self.early = self.decoding = self.pending = None
        self.over_reply = self.user_spoke = False
        self.vad = self.detector()
        if self.job and self.job is not asyncio.current_task() and not self.job.done():
            self.job.cancel()
            return [self.job]
        return []

    async def close(self):
        await asyncio.gather(*self.cancel_tools(), return_exceptions=True)
