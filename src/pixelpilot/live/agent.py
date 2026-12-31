"""The always-on live session: one realtime model hears the user and watches
the screen; its function calls become 2PixelPilot line commands.

    mic PCM ──────────────┐
    screen frames (≤fps) ─┼─> LiveBackend (Gemini Live / OpenAI Realtime / Qwen)
                          │         │ tool calls          │ transcripts, audio
                          │         v                     v
                          │   act / find / check / say / task   -> client bubble, speaker
                          │     │      │      │            └─ delegate -> planner loop
                          │     │      │      └─ Decider (Decisions API)
                          │     │      └─ Resolver: AX tree -> grounding model
                          │     └─ Session.live_act -> safety gate -> computer.commands
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any

from PIL import Image, ImageChops

from .. import chrome_profiles, draw, instant
from ..audio.utterance import is_stop
from ..commands import MAX_ACT_LINES, POINTER, VERB_ALIASES, Command, Rejected, parse_line
from ..decide.base import Question
from ..types import Frame, ToolSpec
from .echo import STEP_S, Echo, slices
from .base import PER_MINUTE, LiveBackend, LiveEvent, Usage
from .resolve import Found, Resolver

LIVE_PROMPT = f"""You are 2PixelPilot, a voice and screen assistant on the user's {
    "Windows PC" if sys.platform == "win32" else "Mac"
}. You hear the user live and see their screen as a video (about one frame per second; the newest frame is the current screen).

Act with tools as soon as the request is clear. For profiles and accounts wait for the full request. Keep spoken replies to a few words and never read out coordinates.
{chrome_profiles.HINT} In Chrome use act with press {
    "control" if sys.platform == "win32" else "cmd"
}+shift+m. After a refused action stop and wait for a new request.

Tools:
- act(lines): run 2PixelPilot command lines in order, one per item:
    click @"target"    double @"target"    move @"target"    scroll @"target" 0 5
    type "text"        press enter         press {"ctrl" if sys.platform == "win32" else "cmd"}+a       wait 300
  @"target" is a short description of a visible element ("search field", "Search button", "second result"); 2PixelPilot locates it. A ref from find (@t1) also works. Never write pixel coordinates.
  To fill a field: click @"the field", then type "text", then press enter if it should submit.{
    ""
    if sys.platform == "win32"
    else '''
  To launch an app or bring it to the front: open "App Name" (open "Notes"). Never press cmd+space or cmd+tab: app search and the app switcher are refused in Background mode.
  For a hidden setting inside the app or site, look for its sidebar, avatar, username or overflow menu. Open the visible parent alone, then find the next target on the new screen. Use check to verify the result.
  Follow corrections in the context of the visible draft. "Refresh this message" can mean rewrite it in place. Preserve facts and recipient. Never reload a draft to edit it. Send only on an explicit request, in a separate act after checking the revised text and recipient. If ambiguous, ask. Verify once and never retry a send automatically.'''
}
- find(target): check whether an element exists and where; returns a ref like t1.
- check(question): yes/no question about the current screen, answered by a fast verifier. Use it to confirm an outcome instead of guessing.
- say(text): show a short message on screen (for things the user must read).
- draw(lines): draw on the user's screen to show where, never acting, one line per item:
    circle @"target" 30    step 1 @"target" "Type here"    label @"target" "This one"    arrow 40 40 @"target"
    answer "a written answer with details"    clear
  @"target" becomes the target's centre. Drawings fade after a few seconds; Esc clears them.
- task(op, text): op "delegate" hands long or multi-app jobs to the planner (it works while you keep talking; you get a note when it ends), "add" notes a task for later, "status" lists tasks, "stop" stops the delegated job.

If a tool fails, fix it or tell the user in a few words. If the user corrects you, follow the correction. Spelled letters ("J E V") mean that exact word."""

# The shared act batch cap (src/pixelpilot/commands.py): the brain refuses a bigger
# batch too, so the number lives in one place.
ACT_LINE_LIMIT = MAX_ACT_LINES
DRAW_LINE_LIMIT = 12
OUT_RATE = 24_000  # the agent's voice, PCM16 mono, to the client
# Agent voice counts as still playing this long after its estimated end:
# the client starts playing a little after the audio arrives here.
PLAYBACK_SLACK_S = 1.0
NOT_PLAYING = float("-inf")
# The mic gate stays on this long after the estimated end of a reply: the
# client starts to play a little after the audio was sent.
GATE_TAIL_S = 0.3
# What the user said lately, for the safety gate (LiveAgent.request): the last
# few sentences, and how long to wait for one still being transcribed.
SAID_KEPT, SAID_FOR_S, SAID_WAIT_S = 3, 60.0, 1.0
BARGED_IN = "stopped: the user started talking over you"
HEARD_STOP = "refused: the user said stop; nothing runs until they ask again"
# The live model sometimes sends the same act twice for one request, before it
# has seen what the first one did: a search was typed twice ("RiptideRiptide").
# Not run again within this long, unless the user spoke in between.
REPEAT_S = 6.0
ALREADY_RAN = (
    "These lines were already sent. Do not repeat them. Check the result on the new screen before reporting success. "
    "Something wanted several times goes in one act call."
)

TOOLS = [
    ToolSpec(
        "act",
        'Run 2PixelPilot command lines in order (click @"target", type "text", press KEY, scroll, wait; on a Mac open "App Name" '
        'to launch or switch apps). Use @"description" or a find ref instead of coordinates.',
        {
            "type": "object",
            "properties": {
                "lines": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": f"One command per item, at most {ACT_LINE_LIMIT} per call.",
                }
            },
            "required": ["lines"],
        },
    ),
    ToolSpec(
        "find",
        "Locate a visible UI element by description. Returns a ref (t1, t2...) for act, or found=false.",
        {"type": "object", "properties": {"target": {"type": "string"}}, "required": ["target"]},
    ),
    ToolSpec(
        "check",
        "Ask a fast verifier a yes/no question about the current screen, e.g. 'Does the result list show Jev?'.",
        {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]},
    ),
    ToolSpec(
        "say",
        "Show a short message to the user on screen.",
        {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
    ),
    ToolSpec(
        "draw",
        'Draw on the user\'s screen to show where (circle, arrow, step badge, label, answer card, clear). Never acts. Use @"description" for a place.',
        {
            "type": "object",
            "properties": {
                "lines": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": f"One draw line per item, at most {DRAW_LINE_LIMIT} per call.",
                }
            },
            "required": ["lines"],
        },
    ),
    ToolSpec(
        "task",
        "Task list and delegation. op: delegate (planner runs a long job in the background), add, status, stop.",
        {
            "type": "object",
            "properties": {
                "op": {"type": "string", "enum": ["delegate", "add", "status", "stop"]},
                "text": {"type": "string"},
            },
            "required": ["op"],
        },
    ),
]

_VERB = re.compile(r"^\s*(?:[-*•>]+\s*|\d+[.)]\s+|`+)?([A-Za-z_]+)\b")
REF = re.compile(r'(?:(?<=^)|(?<=[\s(,]))@(?:"([^"]+)"|\'([^\']+)\'|(t\d+)\b)')
# Lines whose @"target" / @tN become coordinates: pointer actions, and
# Guide's `point` (it shows a place, never acts), whose target is only the
# word right after it: `point "instruction"` is text and stays verbatim.
REF_VERBS = POINTER | {"point"}
RAW_TOLERANCE_PX = 16


@dataclass
class LiveTarget:
    found: Found
    description: str
    view: tuple | None


@dataclass
class LiveMetrics:
    started_t: float = 0.0
    frames_sent: int = 0
    frames_skipped: int = 0
    crops_sent: int = 0
    audio_s: float = 0.0
    tool_calls: list[dict] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    decisions: int = 0
    decision_tokens: int = 0
    interrupts: int = 0
    errors: list[str] = field(default_factory=list)
    speech_events: list[tuple[float, bool]] = field(default_factory=list)


def voiced(pcm: bytes, threshold: float = 0.01) -> bool:
    """Cheap energy check on PCM16LE (RMS over full scale)."""
    import array
    import math

    a = array.array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2][:4800])  # first 100 ms is plenty
    if not a:
        return False
    return math.sqrt(sum(x * x for x in a[::4]) / len(a[::4])) / 32768 > threshold


class MicGate:
    """What the live model hears while its own voice is playing.

    The server drops the rest of a reply as soon as it takes any sound for the
    user talking: a key press, a cough, a chair, the reply itself from the
    speakers. So during a reply the microphone goes out as silence until there
    was speech-level sound for `need_ms` of the last `window_ms`, with no gap of
    `gap_ms` in it (knocks and typing have those, a word does not). Then the held
    audio follows first, so an interruption ("stop", "no, the other one") loses
    no syllable. Outside a reply everything passes unchanged.

    Speech from the speakers is speech too: with `at`, sound the reply itself
    explains (echo.Echo) does not count. It is no gap either, as the user's
    words drown in it here and there."""

    def __init__(self, need_ms: float = 240, window_ms: float = 640, gap_ms: float = 120, quiet_ms: float = 600):
        self.need_ms, self.window_ms, self.gap_ms, self.quiet_ms = need_ms, window_ms, gap_ms, quiet_ms
        self.echo = Echo()
        self.open = False  # the user is talking over the reply
        self._quiet = 0.0
        self._held: list[tuple[bytes, float, bool]] = []  # pcm, ms, voiced

    def feed(self, pcm: bytes, playing: bool, at: float | None = None) -> list[bytes]:
        """The chunks to send for `pcm`, in order. `at`: when it ended, on the
        clock the reply was given to `echo` in."""
        ms, sound = len(pcm) / 2 / OUT_RATE * 1000, voiced(pcm)
        loud = sound
        start = self.echo.time(at, ms / 1000) if at is not None else 0.0
        if playing and at is not None:
            rows = slices(pcm)
            theirs = [self.echo.others(start + i * STEP_S, row) >= self.echo.OTHERS for i, row in enumerate(rows)]
            loud = sound and any(theirs)
        if not playing:
            # Speech that began just before the reply ended keeps its start.
            out = [c for c, _, _ in self._held] if loud and any(v for _, _, v in self._held) else []
            self._held.clear()
            self.open, self._quiet = False, 0.0
            return [*out, pcm]
        if self.open:
            self._quiet = 0.0 if loud else self._quiet + ms
            self.open = self._quiet < self.quiet_ms
            return [pcm]
        self._quiet = 0.0 if sound else self._quiet + ms
        if self._quiet >= self.gap_ms:
            self._held.clear()  # that was a noise, not a word
            return [bytes(len(pcm))]
        self._held.append((pcm, ms, loud))
        while len(self._held) > 1 and sum(m for _, m, _ in self._held) > self.window_ms:
            self._held.pop(0)
        if sum(m for _, m, v in self._held if v) < self.need_ms:
            return [bytes(len(pcm))]
        if at is not None and self.echo.same(round(self.window_ms / 1000 / STEP_S)):
            return [bytes(len(pcm))]  # still held: words that go on are let through whole
        out = [c for c, _, _ in self._held]
        self._held.clear()
        self.open, self._quiet = True, 0.0
        return out


def diff_box(
    prev: Image.Image | None, cur: Image.Image, threshold: int = 24
) -> tuple[float, tuple[int, int, int, int] | None]:
    """(changed fraction 0..1, bounding box in `cur` pixels) between frames."""
    if prev is None or prev.size != cur.size:
        return 1.0, (0, 0, cur.width, cur.height)
    w = 160
    h = max(1, round(cur.height * w / cur.width))
    a = prev.convert("L").resize((w, h))
    b = cur.convert("L").resize((w, h))
    d = ImageChops.difference(a, b).point(lambda v: 255 if v > threshold else 0)
    box = d.getbbox()
    if box is None:
        return 0.0, None
    sx, sy = cur.width / w, cur.height / h
    full = (int(box[0] * sx), int(box[1] * sy), int(box[2] * sx) + 1, int(box[3] * sy) + 1)
    frac = (box[2] - box[0]) * (box[3] - box[1]) / (w * h)
    return frac, full


QUEUED_AFTER_DENY = "skipped: an earlier action was denied, so this one did not run"


def _log_outcome(result: dict) -> str:
    """Keep only fixed outcomes. Even a parser exception may quote user text."""
    if result.get("ok", True):
        if result.get("note") == ALREADY_RAN:
            return "repeat skipped"
        if result.get("found") is False:
            return "no match"
        return "ok"
    error = str(result.get("error", ""))
    if error.startswith("type ") and error.endswith("(denied: background mode)"):
        return 'error: type "..." (denied: background mode)'
    for prefix, category in (
        ("could not find ", "target missing"),
        ("unknown ref ", "unknown ref"),
        ("bad line ", "invalid line"),
        ("bad arguments:", "bad arguments"),
        ("not a command:", "invalid command"),
        ("Invalid click.", "invalid click"),
        ("Profile step already sent", "profile retry blocked"),
        ("Step finished.", "retry blocked"),
        ("busy:", "busy"),
    ):
        if error.startswith(prefix):
            return "error: " + category
    if act_denied(error):
        return "error: denied"
    return "error: stale target" if "stale_target" in error else "error: failed"


# Outcome words that mean the line did not run. They also appear inside text
# the user asked to type, so only the outcome is inspected, never the command.
_ACT_FAIL = ("denied", "error", "skipped", "busy", "refused")


def _escaped(text: str, i: int) -> bool:
    """Whether the quote at text[i] is escaped: an odd run of backslashes
    before it. quote() writes a name ending in a backslash as two backslashes
    and then the closing quote, which is not escaped."""
    n = 0
    while i - n - 1 >= 0 and text[i - n - 1] == "\\":
        n += 1
    return n % 2 == 1


def _trailing_group(text: str) -> str | None:
    """The text inside the last balanced parenthesis group at the end of
    `text`, or None. Parentheses inside double-quoted text (element names,
    typed text; inner quotes are backslash-escaped) do not count."""
    if not text.endswith(")"):
        return None
    depth, quoted = 0, False
    for i in range(len(text) - 1, -1, -1):
        c = text[i]
        if c == '"' and not _escaped(text, i):
            quoted = not quoted
        elif quoted:
            continue
        elif c == ")":
            depth += 1
        elif c == "(":
            depth -= 1
            if depth == 0:
                return text[i + 1 : -1]
    return None


def act_denied(status: str) -> bool:
    """True when one `act` or `draw` result says the safety gate or the user
    denied that line: a bare `denied: ...` or the brain's trailing
    `(denied: ...)` group."""
    text = (status or "").strip()
    if text.startswith("denied"):
        return True
    return (_trailing_group(text) or "").startswith("denied")


def act_failed(status: str) -> bool:
    """True when one `act` result says that line did not run.

    A result is either a bare outcome (`busy: ...`, `denied: ...`) or a command
    plus the outcome the brain appends (`type "busy" (ok)`,
    `click 1 2 (denied: risk 1.00 (not confirmed))`).
    """
    text = (status or "").strip()
    if not text or text == "no result":
        return True
    # Only the brain's own trailing group counts: a reason can quote an
    # element name such as button "Send (ok)", which must never read as ok.
    outcome = _trailing_group(text)
    if outcome is None or not outcome.startswith((*_ACT_FAIL, "ok", "pointer ")):
        # No outcome group the brain wrote (bare "busy: ...", or a status
        # that cannot be read): fail closed, so it never lets a batch go on.
        return not text.endswith("(ok)")
    if outcome.startswith("ok"):
        return False
    if outcome.startswith("pointer "):
        kind = outcome.split()[1].rstrip(",") if len(outcome.split()) > 1 else ""
        return kind not in {"done", "pressed"}
    return outcome.startswith(_ACT_FAIL)


# How long Live's close waits for its pumps to finish a send and stop. A
# backend whose send ignores the cancellation is left behind: holding the
# session's stop is worse (session.py waits the same brief time for Live tools).
PUMP_CLOSE_WAIT_S = 2.0


def _consume_result(task: asyncio.Task) -> None:
    """Retrieve a pump's result: its failure is already in metrics.errors, and
    an unretrieved task exception is noise in brain.log."""
    if not task.cancelled():
        task.exception()


class LiveAgent:
    answers = None  # optional, local microphone answers in Drive
    closed = False  # set by close(); a closed agent never starts or runs a tool
    _last_batch: tuple[tuple[str, ...], int] | None = None  # the last act that ran whole, and `_heard` then
    _heard = 0  # how many times the user began to talk
    _sentence = 0  # counts actual words, not microphone activity or repeated transcript fragments
    _profile_handled = None
    _last_click = None

    def __init__(
        self,
        session,
        backend: LiveBackend,
        resolver: Resolver,
        decider,
        *,
        crop_below: float = 0.3,
        keepalive_s: float = 60.0,
        idle_gap_s: float = 3.0,
        busy_hold_s: float = 4.0,
        burst_s: float = 2.0,
        speak: bool = False,
    ):
        self.s = session
        self.backend = backend
        self.resolver = resolver
        self.decider = decider
        self.crop_below = crop_below
        self.keepalive_s = keepalive_s
        # Frame pacing (LiveKit-style): the backend's max fps while the user
        # speaks or the agent acts, one frame per `idle_gap_s` otherwise.
        self.idle_gap_s = idle_gap_s
        self.busy_hold_s = busy_hold_s
        # For `burst_s` after an act line ran, changed frames go out at the
        # backend's `burst_fps` (public #71): the next step usually depends
        # on what the action just changed on screen.
        self.burst_s = burst_s
        # Spoken replies are opt-in: the model's voice goes to the client only
        # when it asked for it (live.start speak: true); transcripts always do.
        self.speak = speak
        self.last_voice_t = -1e9
        self.last_tool_t = -1e9
        self.said: list[tuple[float, str]] = []  # (when, sentence), newest last
        self._new_words = True  # the next words start a sentence
        self._words = asyncio.Event()  # cleared while a sentence has no words yet
        self._words.set()
        self._sentence_done = asyncio.Event()
        self._sentence_done.set()
        self.trace: list[dict[str, Any]] = []
        self.metrics = LiveMetrics()
        self.refs: dict[str, LiveTarget] = {}
        self._ref_number = 0
        self.tasks: set[asyncio.Task] = set()
        self._tool_tasks: dict[str, asyncio.Task] = {}
        self._cancelled_calls: set[str] = set()
        # Answers to finished calls by id (the newest 64): a call the
        # server delivers again, after a reconnect, gets its answer again
        # and never runs a second time.
        self._answered: dict[str, dict] = {}
        self.repeated_calls = 0
        self.loops: list[asyncio.Task] = []
        self.audio_q: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=500)
        self.act_lock = asyncio.Lock()
        # Bumped when an act or draw line is denied. A call queued behind the
        # denied one (waiting on act_lock) sees it change and does not run.
        self.denials = 0
        self.last_act_t: float | None = None
        # Set by the session: what the user's memory says about them, added to
        # the prompt ("" = none), and who gets each whole sentence they say.
        self.about_user = ""
        self.heard: Callable[[str], Awaitable[None]] | None = None
        self.agent_text = ""
        self.user_text = ""
        self.closed = False
        # Full-duplex models (gemini-live-duplex-1) send no `interrupted` and
        # cancel no tool calls: the agent does both when the user talks.
        self.duplex = getattr(backend, "full_duplex", False) is True
        self.playing_until = NOT_PLAYING  # session clock: estimated end of the voice sent
        self.gate = MicGate()
        self._barged: set[str] = set()  # call ids cancelled by a barge-in
        # Set by a spoken "stop" until the user speaks again: the agent's
        # voice is dropped and its tool calls (duplex ones come late) refused.
        self.heard_stop = False

    # ---------------------------------------------------------------- lifecycle
    async def start(self) -> None:
        await self.backend.connect(LIVE_PROMPT + self.about_user, TOOLS)
        self.metrics.started_t = self.s.clock.now()
        self.loops = [
            asyncio.create_task(self._events()),
            asyncio.create_task(self._frames()),
            asyncio.create_task(self._audio()),
        ]

    async def close(self) -> None:
        self.closed = True
        self.cancel_tools()
        # A provider disconnect initiates shutdown from the event loop task itself.
        others = [t for t in self.loops if t is not asyncio.current_task()]
        for t in others:
            t.cancel()
            t.add_done_callback(_consume_result)
        if others:
            # Bounded: a send that never comes back must not hold the stop.
            await asyncio.wait(others, timeout=PUMP_CLOSE_WAIT_S)
        await self.backend.close()

    def cancel_tools(self) -> list[asyncio.Task]:
        """Cancel the running tool calls and return them, so a caller can wait
        until they have let go of the session. The calling task is left
        alone: `task stop` is itself a tool and has to finish Session.stop
        and send its reply."""
        caller = asyncio.current_task()
        cancelled = [t for t in list(self.tasks) if t is not caller and not t.done()]
        for t in cancelled:
            t.cancel()
        if self.answers:
            self.answers.reset()
        return cancelled

    def _confirming(self):
        return bool(getattr(self.s, "asking", None)) and (
            self.answers is not None or self.backend.name.startswith(("gemini-live:", "gemini-duplex:"))
        )

    def feed_audio(self, pcm: bytes) -> None:
        """Client mic PCM16 24 kHz. Never blocks the receive loop."""
        if self.answers:
            self.answers.feed(pcm)
        # A missing local recognizer makes approval click-only. Audio during
        # a Gemini confirmation stays local in either case.
        if self._confirming():
            pcm = bytes(len(pcm))
        try:
            self.audio_q.put_nowait(pcm)
        except asyncio.QueueFull:
            pass

    # ------------------------------------------------------------------- pumps
    async def _send_failed(self, what: str, exc: Exception) -> None:
        """A backend that cannot take what we send has stopped hearing or
        seeing the user. Live stops and says why, instead of leaving the pump
        dead under a Live light: a quiet microphone with Live on reads as the
        model ignoring you, and nothing in the app can tell the difference."""
        self.metrics.errors.append(f"{what}: {type(exc).__name__}: {exc}"[:200])
        if self.s.live is self:
            await self.s.live_stop(disconnected=True, reason=f"Live stopped: {what} could not be sent")

    async def _audio(self) -> None:
        while True:
            pcm = await self.audio_q.get()
            if pcm is None:
                return
            self.metrics.audio_s += len(pcm) / 2 / 24000
            if voiced(pcm):
                self.last_voice_t = self.s.clock.now()
            now = self.s.clock.now()
            playing = now < self.playing_until + GATE_TAIL_S or self.gate.echo.sounding(now)
            try:
                for chunk in self.gate.feed(pcm, playing, now):
                    await self.backend.send_audio(chunk, 24000)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self._send_failed("audio", exc)
                return

    def frame_gap(self) -> float:
        """Seconds between frames right now (see __init__)."""
        now = self.s.clock.now()
        fast = 1.0 / max(0.05, self.backend.max_fps)
        if self.last_act_t is not None and now - self.last_act_t < self.burst_s:
            burst = getattr(self.backend, "burst_fps", self.backend.max_fps)
            return min(fast, 1.0 / max(0.05, burst))
        busy = now - self.last_voice_t < 1.0 or now - self.last_tool_t < self.busy_hold_s or bool(self.tasks)
        return fast if busy else max(fast, self.idle_gap_s)

    def frame_held(self, f: Frame) -> bool:
        """True while the client holds frames, or for a frame from before the
        hold cleared (Session.frame_hold): such a frame is never sent, at any
        rate. Without a session hold check, nothing counts as held."""
        hold = getattr(self.s, "frame_hold", None)
        return hold is not None and hold(f) is not None

    async def _frames(self) -> None:
        """Change-gated frames at <= the backend's fps (paced by activity);
        crops of small changes for backends that bill each image separately."""
        ring = self.s.ring
        last_seq, last_sent, prev = 0, -1e9, None
        while True:
            f = await ring.wait_for(lambda f, after=last_seq: f.seq > after, timeout=5)
            if f is None:
                f = ring.newest()
                idle = getattr(self.backend, "idle_s", 0.0)
                # While the client holds frames the newest one may be stale:
                # never resend it as if it were the screen now.
                held = getattr(self.s, "frames_held", None) is not None or (f is not None and self.frame_held(f))
                if f is not None and prev is not None and idle > self.keepalive_s and not held:
                    await self.backend.send_frame(f)  # keeps the 120 s idle timer away
                continue
            # Wait out the gap, but wake early when the user starts talking.
            while (wait := self.frame_gap() - (time.monotonic() - last_sent)) > 0:
                await asyncio.sleep(min(wait, 0.1))
            f = ring.newest()
            last_seq = f.seq
            if self.frame_held(f):
                self.metrics.frames_skipped += 1
                continue
            try:
                with Image.open(BytesIO(f.jpeg)) as im:
                    img = im.convert("RGB")
            except Exception:
                continue
            frac, box = diff_box(prev, img)
            if box is None:
                self.metrics.frames_skipped += 1
                continue
            send, note = f, ""
            if self.backend.prefers_crops and prev is not None and frac < self.crop_below:
                send, note = self._crop(f, img, box)
                self.metrics.crops_sent += 1
            try:
                sent = await self.backend.send_frame(send, note)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self._send_failed("screen", exc)
                return
            if sent:
                self.metrics.frames_sent += 1
                last_sent = time.monotonic()
                prev = img

    def _crop(self, f: Frame, img: Image.Image, box) -> tuple[Frame, str]:
        x0, y0, x1, y1 = box
        pad = 24
        x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
        x1, y1 = min(img.width, x1 + pad), min(img.height, y1 + pad)
        buf = BytesIO()
        img.crop((x0, y0, x1, y1)).save(buf, "JPEG", quality=75)
        note = f"Screen update: only the region x={x0} y={y0} w={x1 - x0} h={y1 - y0} of the {img.width}x{img.height} screen changed; this image is that region."
        return Frame(
            buf.getvalue(), x1 - x0, y1 - y0, f.t, seq=f.seq, meta=dict(f.meta, crop=[x0, y0, x1 - x0, y1 - y0])
        ), note

    async def _events(self) -> None:
        async for ev in self.backend.events():
            try:
                await self._on_event(ev)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.metrics.errors.append(f"{type(exc).__name__}: {exc}"[:200])
            if ev.kind == "closed":
                if self.s.live is self:
                    await self.s.live_stop(disconnected=True)
                return

    async def _on_event(self, ev: LiveEvent) -> None:
        s = self.s
        if ev.kind == "tool_call" and self.closed:
            # close() waits only PUMP_CLOSE_WAIT_S for the event pump: one
            # left behind must never start a tool, so nothing acts after
            # Live is off.
            self.trace.append({"t": round(s.clock.now(), 3), "after_close": ev.name})
            return
        if ev.kind == "tool_call":
            if ev.call_id and (ev.call_id in self._tool_tasks or ev.call_id in self._answered):
                # The same call again (a reconnect that resends it): never a
                # second click. A running call answers when it finishes.
                self.repeated_calls += 1
                self.trace.append({"t": round(s.clock.now(), 3), "repeated_call": ev.name})
                if ev.call_id in self._answered:
                    await self._reply(ev, self._answered[ev.call_id])
                return
            if self.heard_stop:
                self.trace.append({"t": round(s.clock.now(), 3), "refused_after_stop": ev.name})
                await self._reply(ev, {"ok": False, "error": HEARD_STOP})
                return
            t = asyncio.create_task(self._tool(ev))
            self.tasks.add(t)
            if ev.call_id:
                self._tool_tasks[ev.call_id] = t

            def _done(task: asyncio.Task, cid: str = ev.call_id) -> None:
                self.tasks.discard(task)
                if cid:
                    self._cancelled_calls.discard(cid)
                    self._barged.discard(cid)
                    # Cancelled before it answered: still never run again.
                    self._answered.setdefault(cid, {"ok": False, "error": "cancelled"})
                    if self._tool_tasks.get(cid) is task:
                        self._tool_tasks.pop(cid, None)

            t.add_done_callback(_done)
        elif ev.kind == "tool_cancel":
            for cid in ev.args.get("ids") or ():
                cid_str = str(cid)
                task = self._tool_tasks.get(cid_str)
                if task is not None and not task.done():
                    self._cancelled_calls.add(cid_str)
                    task.cancel()
        elif ev.kind == "transcript_in":
            text = (self.user_text + ev.text) if not ev.final else ev.text
            # A final transcript is the whole utterance, so the next partial
            # starts a new caption, even with no speech start in between.
            self.user_text = "" if ev.final else text
            self._note_said(text, ev.final)
            self.trace.append({"t": round(s.clock.now(), 3), "user": text[-200:]})
            await s.emit("live.transcript", role="user", text=text[-400:], final=ev.final)
            # The whole utterance, or its last piece ("wait, " + "stop"): a
            # backend that sends the utterance in pieces gives it as args["last"].
            if ev.final and self.duplex and (is_stop(ev.text) or is_stop(ev.args.get("last") or "")):
                await self._spoken_stop()
            elif ev.final and self.heard is not None:
                await self.heard(text)
        elif ev.kind == "transcript_out":
            if self.heard_stop:
                return
            self.agent_text += ev.text
            await s.emit("live.transcript", role="agent", text=self.agent_text[-400:], final=False)
        elif ev.kind == "audio_out":
            if self.speak and not self.heard_stop and not self._confirming():
                now = s.clock.now()
                starts = max(now, self.playing_until)
                self.playing_until = starts + len(ev.audio) / 2 / OUT_RATE
                self.gate.echo.played(ev.audio, starts)
                await s.emit_media(3, ev.audio)
        elif ev.kind == "activity":
            if self._confirming():
                return
            self.metrics.speech_events.append((s.clock.now(), ev.active))
            self.trace.append({"t": round(s.clock.now(), 3), "vad": "start" if ev.active else "end"})
            if ev.active:
                self._heard += 1
                self.user_text = ""
                self._new_words = True
                self._words.clear()
                self._sentence_done.clear()
                if self.duplex:
                    self.heard_stop = False
                    await self._barge_in()
            await s.emit("live.activity", who="user", active=ev.active)
        elif ev.kind == "interrupted":
            # Discard the partial reply before either turn_complete or the next reply arrives.
            self._log_cut("the live model reported an interruption")
            self.agent_text = ""
            self._voice_dropped()
            self.metrics.interrupts += 1
            await s.emit("live.activity", who="agent", active=False, interrupted=True)
        elif ev.kind == "turn_complete":
            if self.agent_text.strip():
                self.trace.append({"t": round(s.clock.now(), 3), "agent": self.agent_text[-200:]})
                await s.emit("live.transcript", role="agent", text=self.agent_text[-400:], final=True)
            self.agent_text = ""
        elif ev.kind == "usage" and ev.usage:
            self.metrics.usage.add(ev.usage)
        elif ev.kind == "error":
            self.metrics.errors.append(ev.text[:200])

    def _note_said(self, text: str, final: bool) -> None:
        if not text.strip():
            return
        if self._new_words:
            self._sentence += 1
            self._last_click = self._last_batch = None
        if final:
            self._sentence_done.set()
        else:
            self._sentence_done.clear()
        if self.said and not self._new_words:
            self.said.pop()  # the same sentence, further along
        self.said = [*self.said, (self.s.clock.now(), text.strip())][-SAID_KEPT:]
        self._new_words = final
        self._words.set()

    async def request(self) -> str:
        """What the user said in the last minute, for the safety gate: the
        model writes "press cmd+a", "press backspace" for "delete all my
        notes", and only the user's words show what that does."""
        with suppress(TimeoutError):
            async with asyncio.timeout(SAID_WAIT_S):
                await self._words.wait()
        self._words.set()  # a cough has no words: wait for them once
        since = self.s.clock.now() - SAID_FOR_S
        return " / ".join(text[-300:] for t, text in self.said if t >= since)

    def _voice_dropped(self) -> None:
        """The client is told to play no more of the reply."""
        self.playing_until = NOT_PLAYING
        self.gate.echo.dropped(self.s.clock.now())

    def _log_cut(self, why: str) -> None:
        """One line in brain.log for a reply that did not play to its end:
        why, how much was left, and whether the microphone had speech. No words."""
        left = self.playing_until - self.s.clock.now()
        if left > 0:
            mic = "you were talking" if self.gate.open else "no clear speech from the microphone"
            print(f"Live: reply cut off with {left:.1f} s left: {why} ({mic})", file=sys.stderr, flush=True)

    async def _barge_in(self) -> None:
        """The user started talking on a full-duplex backend, which sends no
        `interrupted` and cancels nothing itself: tool calls still running
        stop before their next line and answer that the user talked over
        them, and while the agent's voice is still playing the client is
        told to drop it (`interrupted`), as the server does on other models."""
        s = self.s
        for cid, task in list(self._tool_tasks.items()):
            if not task.done():
                self._barged.add(cid)
                task.cancel()
        if s.clock.now() < self.playing_until + PLAYBACK_SLACK_S:
            self._log_cut("the live model heard speech")
            self._voice_dropped()
            self.agent_text = ""
            self.metrics.interrupts += 1
            self.trace.append({"t": round(s.clock.now(), 3), "barge_in": True})
            await s.emit("live.activity", who="agent", active=False, interrupted=True)

    async def _spoken_stop(self) -> None:
        """The user's whole utterance was a stop word ("stop", "arrête"...):
        stop like Esc twice (tools, a delegated job), drop the agent's queued
        voice, and refuse its tool calls until the user speaks again."""
        s = self.s
        self.heard_stop = True
        self._voice_dropped()
        self.agent_text = ""
        self.trace.append({"t": round(s.clock.now(), 3), "spoken_stop": True})
        await s.emit("live.activity", who="agent", active=False, interrupted=True)
        await s.stop()

    # ------------------------------------------------------------------- tools
    async def _tool(self, ev: LiveEvent) -> None:
        t0 = self.s.clock.now()
        self.last_tool_t = t0
        handler = {
            "act": self.tool_act,
            "find": self.tool_find,
            "check": self.tool_check,
            "say": self.tool_say,
            "task": self.tool_task,
            "draw": self.tool_draw,
        }.get(ev.name)
        try:
            if self.closed:
                # Live closed before this call ran: it never acts.
                result = {"ok": False, "error": "stopped: Live is off"}
            elif handler:
                result = await handler(**ev.args)
            else:
                result = {"ok": False, "error": f"unknown tool {ev.name}"}
        except asyncio.CancelledError:
            if ev.call_id in self._cancelled_calls:
                self._cancelled_calls.discard(ev.call_id)
                raise
            barged = ev.call_id in self._barged
            self._barged.discard(ev.call_id)
            result = {"ok": False, "error": BARGED_IN if barged else "stopped by the user"}
            await self._reply(ev, result)
            raise
        except TypeError as exc:
            result = {"ok": False, "error": f"bad arguments: {exc}"[:200]}
        except Exception as exc:
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
        done = self.s.clock.now()
        self.last_tool_t = done
        self.metrics.tool_calls.append(
            {"t": t0, "done_t": done, "name": ev.name, "args": ev.args, "ok": bool(result.get("ok", True))}
        )
        self.trace.append(
            {"t": round(t0, 3), "ms": round((done - t0) * 1000), "tool": ev.name, "args": ev.args, "result": result}
        )
        # The brain console (brain.log) shows each Live tool call and how it
        # ended (public #1359): never its arguments, which can hold typed text.
        name = ev.name if handler else "unknown"
        print(f"live tool {name}: {_log_outcome(result)} ({round((done - t0) * 1000)} ms)", flush=True)
        await self._reply(ev, result)

    async def _reply(self, ev: LiveEvent, result: dict) -> None:
        if ev.call_id:
            self._answered[ev.call_id] = result
            while len(self._answered) > 64:
                self._answered.pop(next(iter(self._answered)))
        try:
            await self.backend.send_tool_result(ev.call_id, ev.name, result)
        except Exception as exc:
            self.metrics.errors.append(f"tool reply: {exc}"[:200])

    def _view(self):
        s = self.s
        if not getattr(s, "mac_acting", lambda: False)():
            return None
        app = s.target_app or s.state.get("frontmost_app")
        return (app, s.display, s.capture_mode, s.ring.changes)

    def _ref(self, found: Found, description: str) -> str:
        self._ref_number += 1
        key = f"t{self._ref_number}"
        self.refs[key] = LiveTarget(found, description, self._view())
        if len(self.refs) > 128:
            del self.refs[next(iter(self.refs))]
        return key

    async def _target(self, key: str, field: bool = False) -> Found | None:
        """A menu can move between find and act. Never replay an old point."""
        ref = self.refs.get(key)
        if not ref:
            return None
        view = self._view()
        if ref.view == view:
            return ref.found
        if not view or not ref.view or view[:-1] != ref.view[:-1]:
            return None
        current = await self.resolver.find(ref.description, field=field)
        if current is None or self._view() != view:
            return None
        self.refs[key] = LiveTarget(current, ref.description, view)
        return current

    async def tool_find(self, target: str = "") -> dict:
        if self.answers and self.answers.blocked:
            return {"ok": False, "error": "Wait for a new request. Do not retry."}
        if not await self._chrome_request_ready() or self._profile_handled == self._sentence:
            return {"ok": True, "found": False, "note": "Wait for a new request. Do not retry."}
        if chrome_profiles.is_menu_target(target) or self._profile_request() is not None:
            return {"ok": True, "found": False, "note": chrome_profiles.HINT + " Use act with the shortcut."}
        f = await self.resolver.find(target, wait_s=0.6)
        if f is None:
            return {"ok": True, "found": False, "target": target}
        key = self._ref(f, target)
        await self.s.emit(
            "ink.draw",
            shape="circle",
            params={"x": f.x - 14, "y": f.y - 14, "w": 28, "h": 28},
            color="#4285ff",
            ttl_ms=900,
        )
        return {"ok": True, "found": True, "ref": key, "label": f.label, "via": f.via}

    def _again(self, batch: tuple[str, ...]) -> bool:
        """The same act as the last one, which just ran, with no word from the
        user since. Only one that clicks or types: scrolling on, or pressing
        the same key again, is how a long page or a list is walked."""
        verbs = {m.group(1).lower() for line in batch if (m := _VERB.match(line))}
        return (
            self._last_batch == (batch, self._heard)
            and self.last_act_t is not None
            and self.s.clock.now() - self.last_act_t < REPEAT_S
            and bool({VERB_ALIASES.get(v, v) for v in verbs} & {"click", "double", "type"})
        )

    async def _resolve_line(self, line: str, typed_next: bool = False) -> tuple[str | None, str | None]:
        """Replace @"target" / @tN with coordinates. Returns (line, error).
        `typed_next`: the line after this one types there."""
        m_verb = _VERB.match(line)
        verb = VERB_ALIASES.get(m_verb.group(1).lower(), m_verb.group(1).lower()) if m_verb else ""
        resolved = line
        if verb in REF_VERBS and REF.search(resolved):
            parts: list[str] = []
            pos = 0
            target_at = len(line) - len(line[m_verb.end() :].lstrip())
            for m in REF.finditer(resolved):
                if verb == "point" and m.start() != target_at:
                    continue
                parts.append(resolved[pos : m.start()])
                desc = m.group(1) or m.group(2)
                if desc:
                    if chrome_profiles.is_menu_target(desc) and verb in POINTER:
                        return None, chrome_profiles.HINT
                    f = await self.resolver.find(desc, field=True) if typed_next else await self.resolver.find(desc)
                    if f is None:
                        return None, f"could not find {desc!r} on screen"
                    self._ref(f, desc)
                else:
                    f = await self._target(m.group(3), typed_next)
                    if f is None:
                        return None, f"unknown ref {m.group(3)} on this screen, use find again"
                parts.append(f"{f.x} {f.y}")
                pos = m.end()
            parts.append(resolved[pos:])
            resolved = "".join(parts)
        frame = self.s.ring.newest()
        p = parse_line(resolved, width=frame.width if frame else None, height=frame.height if frame else None)
        if isinstance(p, Rejected):
            return None, f"bad line {line!r}: {p.reason}"
        if p is None:
            if verb == "click":
                return (
                    None,
                    'Invalid click. Use click @"visible label" or find the target and use its ref, e.g. click @t1.',
                )
            return None, f"not a command: {line!r}"
        if p.verb in POINTER:
            pts = (
                [(p.args["x1"], p.args["y1"]), (p.args["x2"], p.args["y2"])]
                if p.verb == "drag"
                else [(p.args["x"], p.args["y"])]
            )
            view = self._view()
            for x, y in pts:
                near = any(
                    ref.view == view
                    and abs(ref.found.x - x) <= RAW_TOLERANCE_PX
                    and abs(ref.found.y - y) <= RAW_TOLERANCE_PX
                    for ref in self.refs.values()
                )
                if not near:
                    return None, f'{line!r}: use @"description" or a find ref, not raw coordinates'
        return resolved, None

    async def _chrome_request_ready(self):
        """A tool can arrive in the middle of 'switch the Chrome pro...file'.
        Don't resolve an account or start a planner task on that fragment."""
        if not getattr(self.s, "state", None) or not chrome_profiles.in_chrome(self.s):
            return True
        if not self._sentence_done.is_set() and (
            not self._words.is_set()
            or self.s.profile_question
            or (self.said and re.search(r"\b(?:switch|change|chrome|profiles?)\b", self.said[-1][1], re.I))
        ):
            try:
                async with asyncio.timeout(SAID_WAIT_S):
                    await self._sentence_done.wait()
            except TimeoutError:
                return False
        return not (self.said and chrome_profiles.incomplete(self.said[-1][1]))

    def _profile_request(self):
        """Only the latest user sentence can supply a name. Never infer one
        from a toolbar label, previous request or the model's tool arguments."""
        if not getattr(self, "said", None):
            return None
        when, text = self.said[-1]
        if self.s.clock.now() - when > SAID_FOR_S:
            return None
        state = getattr(self.s, "state", {})
        app = getattr(self.s, "target_app", None) or state.get("frontmost_app")
        intent = instant.match(text, app=app, platform=getattr(self.s, "platform", None))
        if intent and intent.kind == "chrome_profile":
            return intent
        if not intent and (name := chrome_profiles.answer(self.s, text)):
            return instant.Intent("chrome_profile", text=name)
        return None

    async def _profile_act(self, intent):
        done = []
        sentence = self._sentence
        self._profile_handled = sentence

        async def run(line, step):
            if self.closed or self._sentence != sentence or self.heard_stop or (self.answers and self.answers.blocked):
                done.append("stopped: request changed")
                return False
            out = await self.s.live_act([line], profile_step=step)
            status = out[-1] if out else "no result"
            done.append(status)
            self.last_act_t = self.s.clock.now()
            if act_denied(status):
                self.denials += 1
            return not act_failed(status)

        question = await chrome_profiles.switch(self.s, intent.text, run, followup=not intent.keys)
        if question:
            await self.s.emit("say", text=question)
            return {
                "ok": True,
                "done": done,
                "note": question + " Stop and wait for the user. No profile was switched.",
            }
        if done and act_failed(done[-1]):
            return {"ok": False, "done": done, "error": done[-1]}
        return {"ok": True, "done": done, "note": "Check the new Chrome window before reporting success. Do not retry."}

    async def tool_act(self, lines: list[str] | str = ()) -> dict:
        if isinstance(lines, str):
            lines = [l for l in lines.splitlines() if l.strip()]
        if not lines:
            return {"ok": False, "error": "no lines"}
        # Refuse an oversized batch before taking the turn or sending a line.
        # Running only its first lines and reporting success would make the
        # model retry the whole batch and repeat the part that already ran.
        if len(lines) > ACT_LINE_LIMIT:
            return {"ok": False, "done": [], "error": f"act accepts at most {ACT_LINE_LIMIT} lines. No lines ran."}
        batch = tuple(lines)  # the checked batch, unchanged across awaits
        done: list[str] = []
        denials = self.denials
        async with self.act_lock:
            if self.denials != denials:
                return {"ok": False, "done": done, "error": QUEUED_AFTER_DENY}
            if self.answers and self.answers.blocked:
                return {"ok": False, "done": done, "error": "Step finished. Wait for a new request. Do not retry."}
            if self.closed:
                return {"ok": False, "done": done, "error": "stopped: Live is off"}
            if not await self._chrome_request_ready():
                return {"ok": False, "done": done, "error": "Request incomplete. Wait for the user to finish."}
            if self._profile_handled == self._sentence:
                return {"ok": False, "done": done, "error": "Profile step already sent. Wait for a new request."}
            profile = self._profile_request()
            if profile is None and self._again(batch):
                return {"ok": True, "done": done, "note": ALREADY_RAN}
            self._last_batch, heard = None, self._heard
            # One turn for the whole batch: a typed request, an instant
            # command or a delegated task cannot start between two lines
            # (while the next target is looked up) and act in the middle.
            with self.s.live_turn() as held:
                if not held:
                    return {
                        "ok": False,
                        "done": done,
                        "error": "busy: another action is running (task stop to cancel it)",
                    }
                if profile is not None:
                    return await self._profile_act(profile)
                if getattr(self.s, "profile_question", None):
                    self.s.profile_question = None
                for i, line in enumerate(batch):
                    if self.answers and self.answers.blocked:
                        return {"ok": False, "done": done, "error": "Remaining steps skipped. Wait for a new request."}
                    if self.closed:
                        return {"ok": False, "done": done, "error": "stopped: Live is off"}
                    then = _VERB.match(batch[i + 1]) if i + 1 < len(batch) else None
                    line = line.strip()
                    if then and then.group(1).lower() == "type":
                        resolved, err = await self._resolve_line(line, True)
                    else:
                        resolved, err = await self._resolve_line(line)
                    if err:
                        return {"ok": False, "done": done, "error": err}
                    # Different descriptions and find refs can resolve to the
                    # same control. A renamed retry on an unchanged view is
                    # still the same click, even if the earlier batch stopped.
                    click = parse_line(resolved) if i == 0 else None
                    if isinstance(click, Command) and click.verb in ("click", "double"):
                        key = (
                            click.args["x"],
                            click.args["y"],
                            click.args.get("button"),
                            self._heard,
                            self.s.ring.changes,
                        )
                        if (
                            self._last_click
                            and self._last_click[0] == key
                            and self.s.clock.now() - self._last_click[1] < REPEAT_S
                        ):
                            return {"ok": True, "done": done, "note": ALREADY_RAN}
                    else:
                        key = None
                    out = await self.s.live_act([resolved])
                    status = out[-1] if out else "no result"
                    done.append(status)
                    self.last_act_t = self.s.clock.now()
                    if act_failed(status):
                        if act_denied(status):
                            self.denials += 1
                        return {"ok": False, "done": done, "error": status}
                    if key is not None:
                        self._last_click = key, self.last_act_t
            self._last_batch = (batch, heard)
        return {"ok": True, "done": done}

    async def tool_draw(self, lines: list[str] | str = ()) -> dict:
        """Draw lines only (draw.py), through the same path as act: the brain's
        draw limits, the client's checks. @"target" becomes its centre."""
        if isinstance(lines, str):
            lines = [l for l in lines.splitlines() if l.strip()]
        if not lines:
            return {"ok": False, "error": "no lines"}
        # Refuse an oversized batch before any target is looked up or the
        # turn is taken: drawing only the first lines and reporting success
        # would tell the model it drew everything.
        if len(lines) > DRAW_LINE_LIMIT:
            return {"ok": False, "done": [], "error": f"draw accepts at most {DRAW_LINE_LIMIT} lines. No lines ran."}
        frame = self.s.ring.newest()
        ready: list[str] = []
        for line in lines:
            line = line.strip()
            while m := REF.search(line):
                desc = m.group(1) or m.group(2)
                f = await self.resolver.find(desc) if desc else await self._target(m.group(3))
                if f is None:
                    return {"ok": False, "error": f"could not find {desc or m.group(3)!r} on screen"}
                if desc:
                    self._ref(f, desc)
                line = line[: m.start()] + f"{f.x} {f.y}" + line[m.end() :]
            p = parse_line(line, width=frame.width if frame else None, height=frame.height if frame else None)
            if not isinstance(p, Command) or p.verb not in draw.ALL_DRAW_VERBS:
                reason = p.reason if isinstance(p, Rejected) else "not a draw line"
                return {"ok": False, "error": f"{line!r}: {reason}"}
            ready.append(p.raw)
        denials = self.denials
        async with self.act_lock:
            if self.denials != denials:
                return {"ok": False, "done": [], "error": QUEUED_AFTER_DENY}
            if self.closed:
                return {"ok": False, "done": [], "error": "stopped: Live is off"}
            out = await self.s.live_act(ready)
            if any(act_denied(o) for o in out):
                self.denials += 1
        failed = any(o.startswith("busy") or "denied" in o or "error" in o or "not drawn" in o for o in out)
        return {"ok": not failed, "done": out}

    async def tool_check(self, question: str = "") -> dict:
        if self.last_act_t is not None:
            # look at a frame taken after the last action
            await self.s.ring.wait_for(lambda f: f.t > self.last_act_t + 0.15, timeout=1.2)
        frame = self.s.ring.newest()
        if frame is None:
            return {"ok": False, "error": "no screen frame"}
        q = Question(name="check", kind="predicate", instructions=question or "Is the task done?")
        async with asyncio.timeout(8):
            answers = await self.decider.decide([q], images=[frame])
        self.metrics.decisions += 1
        p = answers[0].probability if answers else None
        if p is None:
            return {"ok": False, "error": "no answer"}
        return {"ok": True, "answer": "yes" if p >= 0.5 else "no", "probability": round(p, 2)}

    async def tool_say(self, text: str = "") -> dict:
        await self.s.emit("say", text=text[:300])
        return {"ok": True}

    async def tool_task(self, op: str = "status", text: str = "") -> dict:
        s = self.s
        if op == "delegate":
            if self.answers and self.answers.blocked:
                return {"ok": False, "error": "Wait for a new request. Do not retry."}
            if not await self._chrome_request_ready():
                return {"ok": False, "error": "Request incomplete. Wait for the user to finish."}
            if self._profile_handled == self._sentence or (
                self._profile_request() is not None and chrome_profiles.in_chrome(s)
            ):
                return await self.tool_act(["press " + "+".join(chrome_profiles.shortcut(s.platform))])
            if not text.strip():
                return {"ok": False, "error": "delegate needs text"}
            try:
                # The live model wrote this text: never a user task for memory.
                t = await s.start(text, user=False)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            watcher = asyncio.create_task(self._watch_delegate(t["task_id"], t.get("list")))
            self.tasks.add(watcher)
            watcher.add_done_callback(self.tasks.discard)
            return {
                "ok": True,
                "task_id": t["task_id"],
                "state": t["state"],
                **({"list": t["list"]} if t.get("list") else {}),  # a task list: every task id, in order
                "note": "the planner is working; you will get a note when it ends",
            }
        if op == "add":
            t = s.tasks.add(text)
            await s.publish_tasks()
            return {"ok": True, "task_id": t.id}
        if op == "stop":
            await s.stop()
            return {"ok": True}
        return {"ok": True, "tasks": [s.describe(t) for t in s.tasks.recent(8)]}

    async def _watch_delegate(self, task_id: int, listed: list[int] | None = None) -> None:
        """Wait for the delegated task, or the whole task list it started;
        cancelled (Live closed, its tools stopped), it stops them too."""
        s = self.s
        job = s.job
        if not listed:
            if job is not None:
                await asyncio.gather(job, return_exceptions=True)  # a cancel here cancels the job
            d = s.describe(s.tasks.get(task_id))
            note = (d.get("notes") or [""])[-1]
            await self.backend.send_text(
                f"[2PixelPilot note] Delegated task #{task_id} ended ({d['state']}): {note}"[:500]
            )
            return
        runner = s.list_job
        try:
            if runner is not None:
                await asyncio.shield(runner)
        except asyncio.CancelledError:
            # The list first (so no next task starts), then the task it runs:
            # every task of it ends stopped, as for a single delegated task.
            if runner is not None and not runner.done():
                runner.cancel()
            if s.list_job is runner and s.job is not None and not s.job.done():
                s.job.cancel()
            raise
        except Exception:
            pass  # the list reports its own failure
        parts = []
        for tid in listed:
            if (t := s.tasks.get(tid)) is None:
                continue
            d = s.describe(t)
            note = (d.get("notes") or [""])[-1]
            parts.append(f"#{tid} {d['state']}" + (f": {note}" if note else ""))
        await self.backend.send_text(("[2PixelPilot note] Delegated task list ended. " + "; ".join(parts))[:500])

    # ----------------------------------------------------------------- report
    def summary(self) -> dict[str, Any]:
        m = self.metrics
        mins = max(1e-6, (self.s.clock.now() - m.started_t) / 60)
        return {
            "provider": self.backend.name,
            "frames_sent": m.frames_sent,
            "frames_per_min": round(m.frames_sent / mins, 1),
            "crops_sent": m.crops_sent,
            "audio_s": round(m.audio_s, 1),
            "tool_calls": len(m.tool_calls),
            "usage": json.loads(json.dumps(m.usage.__dict__)),
            "cost_usd": round(m.usage.cost(self.backend.model) + mins * PER_MINUTE.get(self.backend.model, 0.0), 5),
            "resolver": dict(self.resolver.stats),
            "decisions": m.decisions,
            "interrupts": m.interrupts,
            "errors": m.errors[-5:],
        }
