"""Per-run bridge from the streaming planner to an acknowledging client."""

import asyncio
import base64
import json
import math
import re
import os
import sys
import time
import uuid
from contextlib import suppress
from dataclasses import replace
from io import BytesIO

from PIL import Image, ImageChops, ImageFilter
from .. import draw
from ..act.quartz import DryRunBackend
from ..act.events import sync_held
from ..act.executor import Executor, ExecResult
from ..audio.hands_free import HandsFree
from ..brain import settle
from ..brain.loop import NO_ACKNOWLEDGEMENT, PICK_ROLES, RETURN_KEYS, ROW_ROLES, STOPPED_BEFORE_SEND, Brain
from ..capture.ring import META_GRACE_S, shows_after
from ..clock import ActionTiming
from ..commands import (
    COORD_VERBS,
    ELEMENT_REF_VERBS,
    GUIDE_VERBS,
    MAX_ACT_LINES,
    MUTATING,
    Command,
    command_element,
    describe_command,
    element_dialog,
    element_name,
    parse_line,
    quote,
)
from ..decide.local import names_bin, risky
from ..elements import _clean_text
from ..platforms import resolve_platform
from ..act.keys import normalize_key
from ..safety.gate import MODIFIER_KEYS, SINGLE_LINE_ROLES, TEXT_INPUT_ROLES, SafetyGate, _unside
from ..safety import named_click
from ..safety.gate import element_describe, element_names, generic_confirm, has_line_break
from ..tasks.routines import Recording
from .progress import _BULK, _DELETE, NEEDS_YES, SECRET_FIELD, Heard, _only_holds, action_name
from .progress import needs_a_yes, scope, task_needs_a_yes


def log(line: str) -> None:
    """One line in brain.log (the brain's stderr). Verbs and reasons only, never typed text."""
    print(line, file=sys.stderr, flush=True)


def target(cmd, frame):
    if cmd.verb in ELEMENT_REF_VERBS:
        el = cmd.args["element"]
        return dict(x=el["x"] + el["w"] // 2, y=el["y"] + el["h"] // 2, display=frame.meta.get("display", 0))
    if cmd.verb not in COORD_VERBS:
        return None
    a = cmd.args
    return dict(
        x=a.get("x", a.get("x1")),
        y=a.get("y", a.get("y1")),
        display=frame.meta.get("display", 0),
    )


CLIPBOARD_NOTICE = "I copied a picture to your clipboard. It replaced what you had copied before."

# Windows Drive types one character per SendInput call with a 15 ms pause
# (keys.rs TYPE_GAP_MS, public #939, #1129): 1,000 characters take about 15 s,
# inside the 30 s the brain waits for a command. A longer line is refused here
# before it gets a command id, and the model is told to split it.
WINDOWS_DRIVE_TYPE_CHARS = 1_000


def type_too_long(cmd: Command, mode: str, platform: str | None) -> str | None:
    """The refusal for a Windows Drive `type` line over
    WINDOWS_DRIVE_TYPE_CHARS characters, else None."""
    if cmd.verb != "type" or mode != "drive" or resolve_platform(platform) != "windows":
        return None
    n = len(cmd.args.get("text", ""))
    if n <= WINDOWS_DRIVE_TYPE_CHARS:
        return None
    return (
        f"type of {n} characters refused: Windows Drive types at most {WINDOWS_DRIVE_TYPE_CHARS} "
        f"characters in one type line. Nothing was typed. Split the text into type lines of at most "
        f"{WINDOWS_DRIVE_TYPE_CHARS} characters each."
    )


def crop_png(frame, a):
    """`copy X Y W H`: that region of `frame` as a base64 PNG with its size,
    clipped to the frame, or None when nothing of it is inside."""
    try:
        img = Image.open(BytesIO(frame.jpeg))
        box = (max(0, a["x"]), max(0, a["y"]), min(img.width, a["x"] + a["w"]), min(img.height, a["y"] + a["h"]))
        if box[2] - box[0] < 2 or box[3] - box[1] < 2:
            return None
        crop = img.crop(box).convert("RGB")
        buf = BytesIO()
        crop.save(buf, "PNG")
    except Exception:
        return None
    return dict(png=base64.b64encode(buf.getvalue()).decode("ascii"), width=crop.width, height=crop.height)


# Coordinate lines that post no input and read the turn's own frame (the
# brain crops inspect's zoom from it before the client runs the line): a
# screen that changed since cannot make them act on the wrong thing.
READS_ITS_FRAME = frozenset({"inspect"})


NOISE_LEVELS = 16  # of 255; selection_changed ignores the same


def stale(cmd, frame, latest, now, *, immediate=False):
    if cmd.verb in ELEMENT_REF_VERBS:
        return False  # the client re-reads the element itself before acting
    if cmd.verb in READS_ITS_FRAME:
        return False  # posts no input; its zoom comes from the turn's own frame (public #938)
    point = target(cmd, frame)
    if not point or latest is frame or (not immediate and now - frame.t <= 1.5):
        return False
    if (frame.width, frame.height, frame.meta.get("display")) != (
        latest.width,
        latest.height,
        latest.meta.get("display"),
    ):
        return True
    if cmd.verb == "scroll":
        # It presses nothing: the same place on the same display is enough.
        # A moving picture under the pointer cost a planned scroll a whole
        # model turn (4 of 15 in the owner's history).
        return False
    if frame.jpeg == latest.jpeg:
        return False
    x, y = point["x"], point["y"]
    u, v = cmd.args.get("x2", x), cmd.args.get("y2", y)
    box = (min(x, u) - 8, min(y, v) - 8, max(x, u) + 9, max(y, v) + 9)

    def pixels(f):
        with Image.open(BytesIO(f.jpeg)) as im:
            return im.convert("RGB").crop(box)

    # A change next to the target shifts its pixels by a few levels when the
    # picture is compressed again: not a change of the target.
    levels = ImageChops.difference(pixels(frame), pixels(latest)).getextrema()
    return max(high for _, high in levels) >= NOISE_LEVELS


def selection_changed(frame, latest):
    """A different list can have a toolbar button at the exact same point.

    Compare the rest of the view too, including for keyboard input. Ignore
    isolated blinking carets and compression noise. Never retain these samples.
    """
    if latest is None:
        return True
    if frame is latest:
        return False
    if (frame.width, frame.height, frame.meta.get("display")) != (
        latest.width,
        latest.height,
        latest.meta.get("display"),
    ):
        return True
    if frame.jpeg == latest.jpeg:
        return False

    def sample(f, size):
        with Image.open(BytesIO(f.jpeg)) as im:
            im.draft("L", size)
            return im.convert("L").resize(size, Image.Resampling.BOX)

    try:
        coarse = (160, 100)
        changed = ImageChops.difference(sample(frame, coarse), sample(latest, coarse)).histogram()
        if sum(changed[16:]) >= 48:
            return True
        # A checkbox can change only a handful of coarse samples. Look for
        # a compact patch of strong contrast without counting a thin caret
        # or JPEG noise. Never enlarge smaller frames in this second pass.
        if not sum(changed[16:]):
            return False
        size = (min(frame.width, 320), min(frame.height, 200))
        diff = ImageChops.difference(sample(frame, size), sample(latest, size))
        strong = diff.point(lambda level: 255 if level >= 72 else 0)
        return strong.filter(ImageFilter.MinFilter(3)).getbbox() is not None
    except (OSError, ValueError):
        return True


def _control_changed(before, after, point):
    """An icon can toggle in place with little change in overall brightness.
    Look for a solid patch of changed color at the click, at full resolution.
    This is evidence for ordinary controls only, never for approval or scope.
    """
    if not point or after is None or before.jpeg == after.jpeg:
        return False
    x, y = point["x"], point["y"]

    def pixels(frame):
        with Image.open(BytesIO(frame.jpeg)) as im:
            return im.crop((x - 8, y - 8, x + 9, y + 9)).convert("RGB")

    try:
        diff = ImageChops.difference(pixels(before), pixels(after))
        strong = diff.point(lambda level: 255 if level >= 72 else 0)
        return strong.filter(ImageFilter.MinFilter(3)).getbbox() is not None
    except (OSError, ValueError):
        return False


def _reported_name(name: str) -> str:
    """A client's held-key name as the gate names it: mouse_left -> mouse,
    ctrl -> control, alt -> option, win -> cmd, rightctrl -> control. A name
    normalize_key does not know stays as sent, lowercased."""
    k = name.strip().lower()
    if k.startswith("mouse"):
        return "mouse"
    return _unside(normalize_key(k) or k)


def refusal_reason(error, denied=False):
    """Stable categories only. Client error details can include typed or screen text."""
    if error == NO_ACKNOWLEDGEMENT:
        return "No reply from the app. Check what ran before retrying."
    if error == STOPPED_BEFORE_SEND:
        return "Interrupted before sending the command."
    category = error.partition(":")[0] if isinstance(error, str) else ""
    return {
        "open_not_found": "App or location not found. Check the name or address.",
        "off_target_app": "The selected app is not in front.",
        "other_app_in_front": "Another app came to the front.",
        "stale_target": "The target changed before the command could run.",
        "approval_changed": "The app or screen changed during approval. Review it before trying again.",
        "no_accessibility": "Accessibility permission is missing.",
        "permission_denied": "Permission denied by the system.",
        "secure_input": "Secure input is active.",
        "timeout": "The app did not respond in time.",
    }.get(category, "Blocked by the safety check." if denied else "The app could not perform the command.")


# A question that may answer itself yes after `confirm_auto_s` (WireGate.goes_ahead):
# the modes, the commands, and the only keys (the delete keys, and the Finder's
# move to the trash; never with Shift or Option, which delete for good). Text
# is the one more thing: see goes_ahead.
AUTO_MODES = ("drive", "background")
AUTO_VERBS = ("click", "double", "el_press")
AUTO_KEYS = ({"delete"}, {"backspace"}, {"forwarddelete"}, {"cmd", "backspace"}, {"cmd", "delete"})
AUTO_HELD = {"shift", "cmd"}  # held, these make a click a selection
AUTO_FIELDS = PICK_ROLES - {"AXCheckBox", "AXRadioButton"}  # text fields; a checkbox may say "I agree"
# What Session.resolve gets for a reply the client gave by that default.
AUTO_YES = "auto"


class WireGate(SafetyGate):
    work = None
    continuation_failure = None
    named_task_toggle = False

    def __init__(self, session, decider):
        self.s = session
        cfg = session.cfg
        live = session.mode != "dry-run"
        super().__init__(
            decider,
            live=live,
            confirm=self.ask,
            threshold=cfg.risk_threshold,
            timeout_s=cfg.risk_timeout_s,
            # risk_check = "off" only applies to dry runs. In background and
            # drive mode, sends, deletes, purchases, payments and credentials
            # are always risk-checked, whatever the config file says; they ask
            # first unless the user turned confirmations off in the app.
            mode=cfg.risk_check if not live else "mutating",
            confirmations=getattr(session, "confirmations", True),
            platform=getattr(session, "platform", None),
            fast_path=cfg.risk_fast_path,
        )

        self.held = session.held
        self.line = session.typed_line

    def target_app(self):
        """The session's target app: element tables come from it only."""
        target = getattr(self.s, "target_app", None)
        return target if isinstance(target, str) else None

    def reported_held(self) -> set[str]:
        """Keys the client says are down (client.state `held`), named as the
        gate names them (mouse_left is the mouse). The Windows and Linux
        clients send ctrl, alt and win, the gate's rules say control, option
        and cmd, so each name goes through normalize_key and loses its side
        (rightctrl is control). A report the gate cannot read counts as every
        modifier held."""
        names = self.s.state.get("held") or []
        if not isinstance(names, list) or not all(isinstance(k, str) for k in names):
            return set(MODIFIER_KEYS)
        return {_reported_name(k) for k in names}

    # The gate's own held set holds only keys it approved; the client
    # reports what is really down. After a desync (a reconnect with cmd
    # still down, the set cleared on Paused or Listening) either can miss a
    # key, so a key either one holds counts: `press delete` under a reported
    # cmd asks like `press cmd+delete`.
    def held_keys(self, held=()):
        return super().held_keys(set(held) | self.reported_held())

    def mouse_held(self, held=()):
        return super().mouse_held(set(held) | self.reported_held())

    asked_cmd = None  # the last command the user was asked about
    confirmation_failure = None
    heard = None  # progress.Heard: what the user told Live, behind the lines it wrote
    live_trash = False

    def searches_in(self, el):
        """Return in a one-line field whose own name starts with "Search"
        ("Search mail", "Search in Drive"), while the request looks something
        up (progress.Progress.search and .looks): the field this task clicked
        and typed its query into. A web app's search box is often a plain
        text field, so every "search for ..." stopped to ask before Return.
        Not for a text area, and not for a name that only contains the word:
        "Message #search" is a chat composer. A request that does not say it
        searches ("play X", a name that answers the app's question) also
        needs a name with no word for sending in it ("Search or post")."""
        work = self.work or self.heard
        if not (work and work.looks) or el.get("role") not in SINGLE_LINE_ROLES:
            return False
        names = element_names(el)
        if not work.search and any(NEEDS_YES.search(n) for n in names):
            return False
        return any(n.strip().lower().startswith("search") for n in names)

    def only_selects(self, cmd):
        """In a bulk change, a line that only picks what a later line will
        change: one click on a checkbox or into a text field the client just
        named at that point (`named_target`), or Select All by itself. It
        changes nothing that the line asked about next cannot show: the
        change itself (button "Delete", a Delete key) still asks, and so does
        every click nobody could name, a row, a link that widens the
        selection, or a double click."""
        el = self.named_target
        if cmd.verb == "click" and cmd.args.get("count", 1) == 1 and cmd.args.get("button", "left") == "left" and el:
            return el.get("role") in {"AXCheckBox", "AXRadioButton"} | TEXT_INPUT_ROLES and not self.held_keys()
        if cmd.verb == "press" and not self.held_keys():
            return {_unside(k) for k in cmd.args["keys"]} in ({"cmd", "a"}, {"control", "a"})
        return False

    def only_looks(self, cmd, el=None):
        """A step of a delete request that only goes somewhere or looks for
        something: it opens an app or a web page, follows a link, searches, or
        clicks a row of a list, which picks or opens it (with shift or cmd
        held: adds it to the selection).
        The offline check reads the word "delete" in the request and scored
        every step 1.0, so "go to Chrome, open email, search for invoice, then
        delete those" asked five times, once to open Chrome. What it finds is
        not touched: selecting and deleting still go their own way below.

        Only when the request itself sends, pays or signs nothing. A link
        with a word for deleting, sending or "all" in its name ("Select all
        1,234 conversations") asks as before."""
        work = self.work
        row = bool(el) and el.get("role") in ROW_ROLES
        if work and not getattr(work, "auto_confirm", True):
            return False
        if work and not work.bulk and self.fills_in(cmd, el):
            return True
        if not work or work.needs_yes or self.held_keys() - (AUTO_HELD if row else set()):
            return False
        if cmd.verb == "open":
            # Not a mail draft or another app's own link.
            text = cmd.args["text"].lower()
            if text.startswith(("https://", "http://")):
                # ".../unsubscribe?confirm=1" does it by being opened.
                path = " ".join(re.findall(r"[^\W_]+", text.split("//", 1)[1].partition("/")[2]))
                return not (
                    risky(path)
                    or any(p.search(path) for p in (_DELETE, NEEDS_YES))
                    or any(named_click.ENDS.match(w) for w in path.split())
                )
            return not re.match(r"[a-z][a-z0-9+.-]*:", text)
        if not el:
            return False
        if cmd.verb == "click":
            names = element_names(el)
            single = cmd.args.get("count", 1) == 1 and (row or cmd.args.get("button", "left") == "left")
            if not single or not names:
                return False
            if picks_what_was_asked(el, names, work.task):
                return True
            if not (row or el.get("role") == "AXLink") or not named_click.only_a_place(el):
                return False
            return not any(_DELETE.search(n) or NEEDS_YES.search(n) or _BULK.search(n) for n in names)
        # "Delete all the unread emails" is found with a search too.
        names = element_names(el)
        search = self.searches_in(el) or (
            el.get("role") in SINGLE_LINE_ROLES
            and any(n.strip().lower().startswith("search") for n in names)
            and not any(NEEDS_YES.search(re.sub(r"\be-?mails?\b|\bmessages?\b", "", n, flags=re.I)) for n in names)
        )
        if cmd.verb == "type":
            return search and not any(c in cmd.args["text"] for c in "\n\r\t")
        return search and action_name(cmd) == "Return"

    def fills_in(self, cmd, el) -> bool:
        """A click into a text field, or words typed there, as in "reply
        thanks and send it". A field called "Reply to Maya" sends nothing;
        Send and Return still ask. Not a field for a password, a code or a
        card, and not text with a line break in it, which could send."""
        if not el or el.get("role") not in TEXT_INPUT_ROLES or el.get("dialog") or self.held_keys():
            return False
        if any(SECRET_FIELD.search(n) for n in element_names(el)):
            return False
        a = cmd.args
        if cmd.verb == "click":
            return a.get("count", 1) == 1 and a.get("button", "left") == "left"
        return cmd.verb == "type" and not any(c in a["text"] for c in "\n\r\t")

    def goes_ahead(self, cmd, verdict, what: str, named_it: bool) -> float:
        """After how many seconds without an answer this question answers
        itself yes (`confirm_auto_s`), 0 when it waits for the user.

        The user turned this on to stop saying yes to every step of their
        own request. So only for a task they typed or spoke themselves in
        Drive or Background, on the app's own session, and only a step that
        can be taken back: a click, a delete key, or a draft typed into a
        text field the app named. Never one the gate asks about whatever
        the settings (credentials, a signature, a payment, a second send, a
        target it could not read); never when the step's own words (the
        name of what it lands on, its dialog) or, with nothing naming that,
        the task, say it sends, posts, pays, signs, logs in or removes for
        good. Shift or Cmd held makes a click a selection, and that goes
        ahead too, but not on a delete control (a modifier can make that
        permanent); any other held key waits."""
        s = self.s
        # A session with no settings of its own offers nothing.
        seconds = float(getattr(getattr(s, "cfg", None), "confirm_auto_s", 0.0) or 0.0)
        work = getattr(self, "work", None)
        if seconds <= 0 or verdict.force or work is None or not getattr(work, "auto_confirm", True):
            return 0.0
        if not getattr(s, "owner", False) or getattr(s, "local", True) or getattr(s, "mode", "") not in AUTO_MODES:
            return 0.0
        held = set(self.held)
        if held - AUTO_HELD or (held and (cmd.verb not in ("click", "double") or _DELETE.search(what))):
            return 0.0
        named = getattr(self, "named_target", None)
        named = named if isinstance(named, dict) else {}
        # A text field the client named (never a password field: that is not
        # a pick role). A click there puts the cursor in it and text typed
        # there is a draft, whatever the field is called ("Reply to Maya").
        field = named.get("role") in AUTO_FIELDS and not SECRET_FIELD.search(" ".join(element_names(named)))
        if cmd.verb == "type":
            text = cmd.args.get("text")
            ok = field and not held and isinstance(text, str) and not any(c in text for c in "\n\r\t")
            return seconds if ok else 0.0
        if cmd.verb == "press":
            keys = {normalize_key(k) for k in cmd.args.get("keys") or []}
            if keys not in AUTO_KEYS:
                return 0.0
        elif cmd.verb not in AUTO_VERBS:
            return 0.0
        if field and cmd.verb in ("click", "double"):
            return seconds
        if needs_a_yes(what) or (not named_it and work.needs_yes):
            return 0.0
        # "Confirm" or "Proceed" does not say what it does: in a request that
        # pays, sends or deletes for good it does that. And what is for good
        # waits on any button.
        shown = named or getattr(self, "hit", None) or command_element(cmd) or {}
        names = element_names(shown)
        if work.needs_yes and any(generic_confirm(n) or _GOES_ON.match(n) for n in names):
            return 0.0
        if getattr(work, "for_good", False) and (not shown or shown.get("role") in _MENU_ROLES):
            return 0.0
        return seconds

    async def ask(self, cmd, verdict):
        s = self.s
        self.asked_cmd = s.cmd_id
        self.confirmation_failure = None
        key = uuid.uuid4().hex
        await s.label("Waiting for you")
        # A floor on the target names what the line lands on: `press space
        # (button "Delete selected")`, `press #2 (button "OK" in dialog ...)`.
        target = (
            verdict.reason.removeprefix("target is ")
            if verdict.reason.startswith("target is ")
            else (verdict.reason if verdict.reason.startswith("the focused element") else "")
        )
        what = f"{cmd.raw} ({target})" if target else describe_command(cmd)
        # No table names it, but the client just did (Brain._named), or the
        # table does and the question is about the request's words: a click
        # by position on Send read only "click 60 40".
        named = getattr(self, "named_target", None)
        shown = named or getattr(self, "hit", None)
        if shown and not target:
            what = f"{what} ({element_describe(shown)})"
        # Credentials, a signature, a payment or a second send: say which, it
        # asks even with confirmations off.
        if shown and self.named_task_toggle and verdict.reason.startswith("always asks: payment:"):
            # Quote the item as a checkbox, not as a confirmed purchase.
            # Preserve both the warning and the required manual decision.
            what = f"Mark {element_describe(shown)} complete? Verify this only updates a task and makes no payment."
        elif verdict.force and verdict.reason != target:
            what += f" ({verdict.reason})"
        # Hands-free answers by voice (audio/hands_free.py). A forced question
        # (credentials, a signature, a payment) takes a spoken no, never a spoken yes.
        work = getattr(self, "work", None)
        if work and (not target or target == "the focused element is unknown") and not verdict.force:
            if work.bulk and cmd.verb in ("click", "double"):
                what = (
                    "Review this click before changing multiple items (Check the highlighted target and selected rows.)"
                )
                if shown:
                    what = (
                        f"Review before changing multiple items: {element_describe(shown)} (Check the selected rows.)"
                    )
            elif work.search and action_name(cmd) == "Return":
                what = "Press Return for search (Focus unverified. Check the search box. Return could send a message.)"
        # "Delete" in a dialog that says "This cannot be undone" is for good,
        # and the card says so. An icon with no name of its own is judged by
        # the request, like a click nobody could name.
        dialog = element_dialog(shown or command_element(cmd) or {})
        for_good = bool(dialog) and task_needs_a_yes(dialog)
        if for_good and dialog[:20] not in what:
            what += f" in dialog {quote(dialog[:80])}"
        policy = getattr(work, "continuation", None)
        if policy and policy.review:
            if dialog:
                control = element_describe(shown) if shown else describe_command(cmd)
                what = f"{control} in dialog {quote(dialog[:240])}. {policy.review}"
            else:
                what = f"{policy.review} {what}"
        if policy and policy.deleting and policy.view.selected:
            what += f" ({policy.view.selected.describe()})"
        named_it = bool(target or (shown and element_name(shown)))
        auto = 0.0 if for_good else WireGate.goes_ahead(self, cmd, verdict, what, named_it)
        agent = getattr(s, "live", None)
        voice = s.confirmation_voice() if agent is not None else None
        live = getattr(agent, "answers", None)
        gemini = getattr(getattr(agent, "backend", None), "name", "").startswith(("gemini-live:", "gemini-duplex:"))
        if gemini and auto:
            # Never use the model's tool arguments or transcript as authorization.
            # Require the Mac's own hit test and a matching recent mic request.
            if not (
                live
                and getattr(self, "live_trash", False)
                and live.requested_trash()
                and cmd.verb == "click"
                and cmd.args.get("count", 1) == 1
                and cmd.args.get("button", "left") == "left"
                and not self.held_keys()
                and named
                and named.get("role") == "AXButton"
                and any(n.lower() in {"delete", "move to trash", "trash", "move to bin"} for n in element_names(named))
                and not NEEDS_YES.search(" ".join(element_names(named)))
            ):
                auto = 0
        started = time.monotonic()
        voice_allowed = not verdict.force and (not gemini or live is not None)
        s.asking = (key, voice_allowed)
        s.asking_delete = bool(_DELETE.search(what))
        try:
            if live:
                await live.begin()
            card = s.asking_card = dict(
                confirm_id=key,
                cmd_id=s.cmd_id,
                summary=what + (" (held: " + ", ".join(sorted(self.held)) + ")" if self.held else ""),
                countdown_s=60,
                voice_allowed=voice_allowed,
                # With no answer in this many seconds the client says yes for
                # the user (ConfirmReply `auto`). Only offered here.
                **({"auto_s": auto} if auto else {}),
            )
            # The client starts its timer on receipt. Allow the reply
            # and any speech already in progress to finish. A missing
            # reply still times out without authorizing anything.
            approved = await s.request(key, "confirm.request", max(60, auto + 5), **card)
        finally:
            s.asking = s.asking_card = None
            s.asking_delete = False
            if voice:
                voice.last_answered = time.monotonic()
            if live:
                live.reset()
        by_default = approved == AUTO_YES
        if by_default:
            # A client may only say this to a question that offered it.
            approved = True if auto else None
        if live and (approved is not True or _DELETE.search(what)):
            # Don't let a new tool call retry a refused or completed deletion.
            live.blocked = True
        answer = "approved" if approved is True else "declined" if approved is False else "not answered"
        if by_default and approved is True:
            answer = f"went ahead after {auto:g} s without an answer"
        if approved is not True:
            self.confirmation_failure = "Confirmation declined." if approved is False else "Confirmation timed out."
            if work:
                work.blocked = action_name(cmd)
        elapsed = round((time.monotonic() - started) * 1000)
        log(f"asked before {cmd.verb}: {answer} (mode={getattr(s, 'mode', 'unknown')}, wait_ms={elapsed})")
        await s.label("Working")
        return approved is True

    async def finalize(self, cmd, v):
        v = self.in_order_verdict(cmd, v)
        # The hit itself is cleared after the verdict. Keep just its role
        # for the post-action settling budget.
        control = self.named_target or self.hit or command_element(cmd) or {}
        self.control_role = control.get("role")
        self.continuation_failure = None
        # A task title can contain "buy" or "pay". Keep the full safety
        # check. Only a checkbox named by this exact completion request
        # can use a small, local change as evidence after approval.
        self.named_task_toggle = False
        if self.work and self.control_role == "AXCheckBox" and not element_dialog(control):
            mark = re.fullmatch(r"(?i)(?:please )?mark (.+?) (?:as )?(?:done|complete|completed)[.!]?", self.work.task)
            self.named_task_toggle = bool(mark and mark[1].casefold() == element_name(control).casefold())
        # An innocent-looking named checkbox can still widen a bulk selection.
        # This can only raise the normal gate, never reduce a denial or forced approval.
        if (
            self.work
            and self.work.bulk
            and self.confirmations
            and v.action == "allow"
            and cmd.verb in ("click", "double", "el_press", "press", "type", "el_type", "drag")
            and not self.only_selects(cmd)
            and not self.only_looks(cmd, self.named_target)
        ):
            v = replace(v, action="confirm", reason="Review the selected items before changing them.")
        s = self.s
        policy = getattr(self.work, "continuation", None)
        if policy and v.action != "deny" and cmd.verb in MUTATING and not _only_holds(cmd):
            shown = self.named_target or self.hit or command_element(cmd) or {}
            can_continue = (
                not v.force
                and not self.work.needs_yes
                and s.owner
                and not s.local
                and s.mode in AUTO_MODES
                and self.work.current(s)
                and (not s.live or isinstance(s.live, HandsFree))
                and (v.action == "allow" or v.reason.startswith(("target is ", "Review the selected", "risk ")))
            )
            reason = policy.check(s.cmd_id, cmd, shown, self.held_keys(), can_continue=can_continue)
            if reason:
                # Only static, locally produced policy messages belong in
                # task history. Never copy a dialog or a client error there.
                self.continuation_failure = (s.cmd_id, reason)
                v = replace(v, action="deny", reason=reason)
            elif policy.review and not v.force:
                v = replace(v, action="confirm", force=True, reason="Check the requested scope and consequence.")
            elif policy.reuse and v.action == "confirm":
                v = replace(v, action="allow", confirmed=True, reason="The same approved step in its own dialog.")
        await s.emit(
            "computer.safety.finished",
            cmd_id=s.cmd_id,
            outcome="block" if v.action == "deny" else v.action,
            risk=v.risk,
            reason=v.reason,
        )
        return await super().finalize(cmd, v)


_SELECT = re.compile(r"(?:un|de)?select(?: all| none)?", re.I)
_MENU_ROLES = {"AXButton", "AXMenuButton", "AXPopUpButton", "AXMenuItem"}


# Buttons that only say yes, beside the ones generic_confirm knows.
_GOES_ON = re.compile(r"\W*(?:yes|confirm|proceed|go ahead|do it|approve|i(?:['’]?m| am) sure)\b", re.I)


def picks_what_was_asked(el, names, task: str) -> bool:
    """A "Select" button, or the menu item the request itself names ("delete
    all the unread emails": Select, then Unread). It chooses what the deletion
    after it, which asks, is about. "Select all 1,234 conversations" is more
    than what is on screen, and asks."""
    if el.get("role") in _MENU_ROLES and all(_SELECT.fullmatch(n.strip()) for n in names):
        return True
    if el.get("role") != "AXMenuItem" or el.get("dialog"):
        return False
    asked = task.lower()
    said = set(re.findall(r"\w+", asked))

    def does_it(name: str) -> bool:
        """ "Discard all my changes": Discard is what to do, not to what."""
        first = re.search(r"\w+", name.lower())
        return bool(first) and bool(
            re.search(rf"\b{first[0]}\s+(?:all|every|everything|each|these|those|them|it|this|that|the|my)\b", asked)
        )

    return all(
        set(re.findall(r"\w+", n.lower())) <= said
        and not (risky(n) or names_bin(n, whole=True) or named_click.ENDS.match(n) or does_it(n))
        and not (_DELETE.search(n) or NEEDS_YES.search(n))
        for n in names
    )


class DryRunOnly(ValueError):
    """A scripted (fake:) planner asked to act outside dry-run."""

    MESSAGE = (
        "The Demo model is scripted and runs in dry-run only. "
        "Switch to Dry-run, or pick a real model for Background or Drive."
    )

    def __init__(self, message: str = MESSAGE):
        super().__init__(message)


# How the apps name each keyed vendor (Settings > Models).
VENDOR_NAMES = {
    "openrouter": "OpenRouter",
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "gemini": "Gemini",
    "deepseek": "DeepSeek",
    "vercel": "Vercel AI Gateway",
    "typesafe": "Typesafe",
}


class MissingKey(ValueError):
    """The chosen model needs an API key that is not set (code `missing_key`).

    The message leads with "No key for <provider>." so it survives the Mac
    overlay's 40 characters."""

    def __init__(self, vendor: str, env: str, platform: str | None = None):
        """`platform`: the client's, from session.create (the Mac app sends none)."""
        self.vendor, self.env = vendor, env
        name = VENDOR_NAMES.get(vendor, vendor)
        if os.environ.get("PIXELPILOT_APP_KEYS") is not None:
            # 2PixelPilot.app started this brain (cli.APP_KEYS_ENV) and strips
            # inherited keys from it: a variable would never reach it.
            super().__init__(f"No key for {name}. Paste it in Settings > Models.")
        elif platform == "windows":
            # The Windows client has no settings screen. The brain keeps the
            # user's environment, and setx keeps the key for every later start.
            super().__init__(
                f"No key for {name}. Run setx {env} <your key> in a terminal, then start 2PixelPilot again."
            )
        elif platform == "linux":
            super().__init__(
                f"No key for {name}. Run export {env}=<your key>, then start 2PixelPilot from that terminal."
            )
        else:
            super().__init__(f"No key for {name}. Add it in Settings > Models, or export {env}=<your key>.")


SCRIPTED_VENDORS = {"fake"}


def scripted(spec: str | None) -> bool:
    """True for providers that replay a fixed script instead of looking at the screen."""
    return (spec or "").partition(":")[0].strip().lower() in SCRIPTED_VENDORS


_CLOCK_VALUE = re.compile(r"(?i)(?<![\w:])0?([1-9]|1[0-2])(?::([0-5]\d))?\s*([ap])\.?m\.?(?!\w)")


def _requested_field_value(task, label, text):
    """After Tab, require the actual value and its field in the request."""
    if label.casefold() in {"time", "start time"}:
        # A single explicit clock time, including ASR's "10 a.m." vs "10:00 AM".
        # Do not infer an end time, resolve alternatives or change meridiem.
        match = _CLOCK_VALUE.fullmatch(text)
        times = list(_CLOCK_VALUE.finditer(task))
        if not match or len(times) != 1:
            return False

        def clock(m):
            return (m[1], m[2] or "00", m[3].lower())

        return clock(match) == clock(times[0])
    return (
        len(label) >= 4
        and len(text.strip()) >= 3
        and bool(re.search(rf"(?i)\b{re.escape(label)}\b", task))
        and bool(re.search(rf"(?i)(?<!\w){re.escape(text)}(?!\w)", task))
    )


def _field_id(el):
    return {k: v for k, v in el.items() if k not in {"x", "y", "w", "h", "focused", "value"}}


class WireSink(Executor):
    work = None
    selected_field = None  # one acknowledged Select All in an identified field
    tab_field = None  # only the one other empty field, observed before Tab
    edit_check = None
    edited_search = None

    async def edit_field(self, frame, *, query=None, before_tab=False, tab_text=None):
        """A direct focus read, independent of the delayed client.state reports.
        Only for the immediately following edit. Never keep a field's contents."""
        s, work = self.s, self.work
        if (
            not work
            or not work.current(s)
            or s.target_app
            or s.mode != "drive"
            or not s.owner
            or s.local
            or "ax.surface" not in s.capabilities
            or work.needs_yes
            or work.bulk
            or work.continuation.deleting
        ):
            return None
        surface, elements = await s.focused_view(frame)
        if not surface or not work.current(s) or any(e.get("dialog") or e.get("layer") for e in elements):
            return None
        focused = [el for el in elements if el.get("focused") is True]
        if len(focused) != 1 or focused[0].get("role") not in ("AXTextField", "AXSearchField"):
            return None
        el = focused[0]
        title = el.get("title") or el.get("label") or el.get("placeholder")
        if query is not None and (not query or el.get("value") != query):
            return None
        if not title or any(SECRET_FIELD.search(n) or NEEDS_YES.search(n) for n in element_names(el)):
            return None
        # Require the user to have named the field (e.g. title, time, search).
        # A newly focused, incidental control is not a target for replacement.
        words = set(re.findall(r"\w{4,}", title.casefold())) - {"enter", "text", "field", "your", "here"}
        inputs = [e for e in elements if e.get("role") in TEXT_INPUT_ROLES]
        if tab_text is not None:
            if (
                len(inputs) != 2
                or el.get("value")
                or self.tab_field != (surface, _field_id(el), _field_id(next(e for e in inputs if e is not el)))
                or not _requested_field_value(work.task, title, tab_text)
            ):
                return None
        elif not words.intersection(re.findall(r"\w+", work.task.casefold())):
            return None
        if sum(title in element_names(e) for e in inputs) != 1:
            return None
        if before_tab:
            if len(inputs) != 2 or not query:
                return None
            other = next(e for e in inputs if e is not el)
            if other.get("role") != "AXTextField" or other.get("value") or not element_names(other):
                return None
            return surface, _field_id(other), _field_id(el)
        return surface, {k: v for k, v in el.items() if k not in {"focused", "value"}}

    defer_done = False
    pending_done = None
    review_scope = None
    live_delete_view: int | None = None
    profile_step = None
    near: tuple[str, ...] = ()  # the last `open` that found nothing (ExecResult.near)
    near_sure = False

    def __init__(self, session, scripted=False):
        super().__init__(DryRunBackend(), session.clock)
        self.s = session
        # Set when a scripted planner drives this sink: its lines never leave dry-run.
        self.scripted = scripted
        self.clipboard_said = False
        # The brain's stop check (SessionBrain sets it): asked again after the
        # last await before a line is posted.
        self.stopping = lambda: False
        self.releasing = lambda: False
        # Drive: the app the last `open` brought forward, whether the client
        # named it, and the app in front before it, until a line that may lead
        # to another app (`_keys_go_to`). What is typed next is meant for it.
        self.opened_app: tuple[str, bool, str | None] | None = None

    async def execute(self, cmd, frame):
        s = self.s
        if self.scripted and not s.scripted_ok(s.mode):
            return ExecResult(cmd, error="dry_run_only")
        if s.mode == "guide" and cmd.verb not in GUIDE_VERBS:
            # The brain refuses these first; this holds even if a caller skips it.
            return ExecResult(cmd, error="guide_mode: Guide never acts")
        if cmd.verb == "done" and self.defer_done:
            # The Mac speaks a done line as soon as it is received. The
            # planner has only proposed it. Save this gated, non-input line
            # until the independent result check completes.
            self.pending_done = cmd, frame
            return ExecResult(cmd)
        if cmd.verb == "say":
            await s.emit("say", text=cmd.args["text"])
        if cmd.verb == "task":
            await s.publish_tasks()
        if s.local:
            s.sent_cmd_id = s.cmd_id  # runs here, in the brain: not withdrawn
            res = await super().execute(cmd, frame)
            if cmd.verb == "scroll" and res.error is None:
                s.last_scroll = (s.clock.now(), cmd.args["dx"], cmd.args["dy"])
            return res
        s.validate_mode(s.mode)
        if stale(cmd, frame, s.ring.newest(), s.clock.now()):
            if self.work and self.work.bulk:
                log("bulk action held: the pixels at the target changed")
            return ExecResult(cmd, error="stale_target")
        if cmd.verb == "inspect":
            await s.emit("ink.draw", shape="rect", params=cmd.args, color="#4285ff", ttl_ms=1200)
        item = dict(
            cmd_id=s.cmd_id,
            line=cmd.raw,
            seq=frame.seq,
            frame_seq=frame.seq,
            mode=s.mode,
        )
        if point := target(cmd, frame):
            item["target"] = point
        if cmd.verb == "copy":
            # The picture is cut from the frame the model looked at, so it is
            # exactly what it asked for and nothing the client did not send.
            image = crop_png(frame, cmd.args)
            if image is None:
                return ExecResult(cmd, error="bad_command: nothing to copy in that region")
            item["image"] = image
        if cmd.verb in ELEMENT_REF_VERBS:
            if cmd.args.get("table") is None:
                return ExecResult(cmd, error="no element table")
            # The client resolves #N in this table and re-reads the element.
            item["element"] = dict(table=cmd.args["table"], n=cmd.args["el"])
            if cmd.args.get("ax_only"):
                # The line took the gate's fast path: no click or keys at the
                # element's centre if AX focus fails (ax_focus_failed).
                item["ax_only"] = True
        if cmd.args.get("confirmed"):
            # The user said yes to this line: the client types into a
            # password field only then.
            item["confirmed"] = True
        decided = s.clock.now()
        await s.label("Working")
        if self.profile_step and cmd.verb in MUTATING and not self.releasing():
            if not await self.profile_step.verify(s, cmd) or not self.profile_step.current(s):
                return ExecResult(cmd, error="stale_target")
        if (front := await self.keys_elsewhere(cmd)) is not None:
            return ExecResult(cmd, error=f"other_app_in_front: {front}")
        if self.work and not self.releasing() and not await self.work.continuation.current(s, frame):
            return ExecResult(cmd, error="approval_changed")
        selected_field = tab_field = None
        if cmd.verb == "press" and set(cmd.args["keys"]) == {"cmd", "a"} and self.work:
            selected_field = await self.edit_field(frame)
        elif (
            cmd.verb == "press"
            and cmd.args["keys"] == ["tab"]
            and self.work
            and self.work.last
            and self.work.last.verb == "type"
        ):
            tab_field = await self.edit_field(frame, query=self.work.last.args["text"], before_tab=True)
        editing = self.edit_check and self.edit_check[0] == s.cmd_id
        if editing:
            tab_text = cmd.args["text"] if self.tab_field and cmd.verb == "type" else None
            if await self.edit_field(frame, query=self.edit_check[2], tab_text=tab_text) != self.edit_check[1]:
                return ExecResult(cmd, error="approval_changed")
        if self.stopping():
            # A stop or interrupt landed while the label went out: post nothing.
            return ExecResult(cmd, error=STOPPED_BEFORE_SEND)
        if cmd.verb != "release" and not self.releasing() and s.frame_hold(frame) is not None:
            # A hold can arrive during the gate, confirmation or label. Even
            # after recovery this line still belongs to its pre-hold frame.
            return ExecResult(cmd, error=s.held_message())
        if (
            self.review_scope is not None
            and cmd.args.get("confirmed")
            and (
                cmd.verb in ("click", "double", "el_press")
                or RETURN_KEYS.intersection(cmd.args.get("keys", ()))
                or (cmd.verb == "hold" and cmd.args.get("key") in RETURN_KEYS)
            )
        ):
            # A Send button can stay put while the recipient, message or
            # active window changes. The approval belongs to the old view.
            latest = s.ring.newest()
            if (
                scope(s) != self.review_scope
                or selection_changed(frame, latest)
                or stale(cmd, frame, latest, s.clock.now(), immediate=True)
            ):
                return ExecResult(cmd, error="approval_changed")
        if self.work and self.work.bulk and cmd.verb in MUTATING and not self.releasing() and not _only_holds(cmd):
            if not self.work.current(s):
                log("bulk action held: app, display or capture context changed")
                return ExecResult(cmd, error="off_target_app")
            # The app may have changed while the user read the confirmation.
            # Recheck the target after every await, immediately before posting.
            latest = s.ring.newest()
            if (
                self.live_delete_view is not None
                and cmd.args.get("confirmed")
                and s.ring.changes != self.live_delete_view
            ):
                log("Live confirmation withdrawn: view changed before dispatch")
                return ExecResult(cmd, error="stale_target")
            if selection_changed(frame, latest):
                log("bulk action held: the selection view changed")
                return ExecResult(cmd, error="stale_target")
            if stale(cmd, frame, latest, s.clock.now(), immediate=True):
                log("bulk action held: the pixels at the target changed")
                return ExecResult(cmd, error="stale_target")
        s.sent_cmd_id = s.cmd_id
        was_front = s.state.get("frontmost_app") if cmd.verb == "open" else None
        reply = await s.request(s.cmd_id, "computer.commands", 30, cmds=[item])
        if reply is None:
            # Sent, and the app never answered: it may have run. The planner is
            # told that, not "it failed", so it checks the screen instead of
            # repeating a click that already happened.
            return ExecResult(cmd, error=NO_ACKNOWLEDGEMENT)
        if not isinstance(reply, dict) or reply.get("ok") is not True:
            error = reply.get("error") if isinstance(reply, dict) else None
            if cmd.verb == "open" and str(error).split(":")[0] == "open_not_found":
                self.near, self.near_sure = near_names(reply.get("observed"))
                if self.near:
                    error = f"open_not_found: installed apps with a similar name: {', '.join(self.near)}"
                return ExecResult(cmd, error=error, near=self.near, near_sure=self.near_sure)
            return ExecResult(cmd, error=error or "refused by the app")
        if cmd.verb in MUTATING:
            self.tab_field = tab_field
            self.selected_field = selected_field
            self.edited_search = None
            if editing and cmd.verb == "type" and self.work.search:
                # Only this immediately preceding, acknowledged edit. Do not
                # retain the query here. Compare with the last command below.
                self.edited_search = self.edit_check[1]
            if self.work:
                self.work.delivered(cmd, frame, cmd_id=s.cmd_id)
            acked = s.clock.now()
            s.acted.append((acked, cmd.verb, cmd.raw))
            s.action_times.append(
                dict(
                    line=cmd.raw,
                    frame_t=frame.t,
                    decided_t=decided,
                    posted_t=client_to_session(reply.get("at"), s.ring.newest()),
                    acked_t=acked,
                )
            )
        if cmd.verb in draw.ALL_DRAW_VERBS:
            stay = math.inf if cmd.args.get("keep") else s.clock.now() + MARKS_S
            s.marks_until = 0.0 if cmd.verb == "clear" else max(getattr(s, "marks_until", 0.0), stay)
        if cmd.verb == "copy" and s.mode != "dry-run" and not self.clipboard_said:
            # The picture replaced whatever the user had copied: say so, once per task.
            self.clipboard_said = True
            await s.emit("say", text=CLIPBOARD_NOTICE)
        if cmd.verb == "scroll":  # "again" / "a little more" repeat it (instant.py)
            s.last_scroll = (s.clock.now(), cmd.args["dx"], cmd.args["dy"])
            trail = getattr(s, "scroll_context", None)
            if trail is not None and cmd.args["dy"] and s.current in s.user_tasks:
                trail.before(frame, "down" if cmd.args["dy"] > 0 else "up")
        elif cmd.verb in ("open", "press", "click", "double", "el_press"):
            if (trail := getattr(s, "scroll_context", None)) is not None:
                trail.clear()
            s.last_scroll = None
        at = reply.get("at")
        client_t = (
            float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) and math.isfinite(at) else None
        )
        result = ExecResult(cmd, posted_t=s.clock.now(), posted_client_t=client_t)
        observed = reply.get("observed")
        if cmd.verb == "open" and isinstance(observed, dict) and observed.get("open") in OPEN_KINDS:
            result.opened_kind = observed["open"]
        if cmd.verb == "open" and s.mode == "drive" and isinstance(observed, dict):
            display = observed.get("opened_app")
            if isinstance(display, str) and display.isprintable() and len(display) <= 256:
                result.opened_app = display
        if cmd.verb == "open" and self.work:
            link = result.opened_kind in ("url", "draft") or (result.opened_kind is None and "://" in cmd.args["text"])
            self.work.opened(None if link else result.opened_app or cmd.args["text"], s.clock.now())
        self._keys_go_to(cmd, result, was_front)
        return result

    def marked(self) -> bool:
        """Can a drawing of this session still be on screen and in the frames?"""
        s = self.s
        return s.clock.now() < getattr(s, "marks_until", 0.0) and "draw.visible" in getattr(s, "capabilities", ())

    def _keys_go_to(self, cmd, result, was_front) -> None:
        """Note the app an `open` brought forward, and forget it at the first
        line that may lead to another one: anything but typing and plain keys,
        and Return, which may open what is selected."""
        if cmd.verb == "open":
            app = result.opened_app or cmd.args["text"]
            self.opened_app = (app, bool(result.opened_app), was_front) if result.opened_kind == "app" else None
        elif cmd.verb == "press" and not set(cmd.args["keys"]) & {"cmd", "control", "option", "return", "enter"}:
            return
        elif cmd.verb == "type" and not has_line_break(cmd.args["text"]):
            return
        elif cmd.verb in MUTATING:
            self.opened_app = None

    async def keys_elsewhere(self, cmd) -> str | None:
        """Drive types into whatever app is in front. After `open "Notes"` that
        may still be the app before it (Notes is launching), or one that came
        forward since: then why these keys must not go there, else None.

        Asks the client which app is in front now, waits up to
        FOCUS_REPORT_LAG_S for the opened one, and refuses once: the planner
        then looks at the screen, and what it types next goes where it sees
        the focus (an app that never comes to the front, such as a launcher's
        panel). No answer, or an app nobody can tell apart from the opened
        one: the keys go out as before."""
        s = self.s
        pressed = set(cmd.args["keys"]) if cmd.verb == "press" else set()
        if "cmd" in pressed and pressed & {"tab", "space"}:
            return None  # the switcher and Spotlight are the Mac's own, whatever is in front
        keys = pressed or cmd.verb == "type" or (cmd.verb == "hold" and cmd.args.get("key") != "mouse")
        if not keys or self.opened_app is None or s.mode != "drive" or s.target_app or "ax.at" not in s.capabilities:
            return None
        opened, named, before = self.opened_app
        until = time.monotonic() + FOCUS_REPORT_LAG_S
        while True:
            reply = await s.ax_at(-1, -1, AT_QUICK_S)  # no element there: only the app is asked
            front = reply.get("app") if isinstance(reply, dict) else None
            if not isinstance(front, str) or not front or _names_app(opened, front) or not (named or front == before):
                return None
            if time.monotonic() >= until or self.stopping():
                break
            await asyncio.sleep(0.05)
        self.opened_app = None
        front, opened = _clean_text(front)[:80], _clean_text(opened)[:80]
        log("keys held: another app is in front of the one just opened")
        return f"{front} is in front, not {opened}, so these keys would have gone to {front}"

    async def wipe_marks(self, frame) -> None:
        """Take 2PixelPilot's own marks off the screen before a check that
        compares it with the frame the model saw.

        The planner boxes the button it is about to press ("Move to trash"),
        and where the drawings are in the frames, that box alone made the view
        look changed: every approved delete on 29 Dec 2026 was refused as "The
        target changed". Only marks this session drew, and only while they can
        still be on screen; the picture is compared after they are gone."""
        s = self.s
        if not self.marked():
            return
        s.marks_until = 0.0
        s.serial += 1
        cmd_id = s.cmd_id = f"c_{s.serial:012d}"  # only the current line's result is read (Session.receive)
        before = s.ring.newest()
        line = dict(cmd_id=cmd_id, line="clear", seq=frame.seq, frame_seq=frame.seq, mode=s.mode)
        reply = await s.request(cmd_id, "computer.commands", 5, cmds=[line])
        if not isinstance(reply, dict) or reply.get("ok") is not True:
            return  # the check below then sees the marks and holds the line
        at = reply.get("at")
        client_t = float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) else None
        if await s.ring.wait_change_after(s.clock.now(), MARKS_GONE_S, client_t) is None and before is s.ring.newest():
            log("own marks cleared, no new frame came")


# How long a drawing stays on screen, fade included (Draw.swift: life 6.0 s,
# DrawItem.fadeOut 0.8 s), and how long a frame without it may take to come.
MARKS_S = 7.0
MARKS_GONE_S = 1.0


# How long a line that runs anyway without an answer waits for one
# (`Session.ax_at`): no ordinary click or key may wait longer than this for an
# app that does not answer.
AT_QUICK_S = 0.1


def near_names(observed) -> tuple[tuple[str, ...], bool]:
    """The client's `observed` for an `open` that found nothing: `near`, up
    to three app names, one per line, and `near_sure`. Names from the
    computer's own app folders, still cleaned: they go into a prompt."""
    text = observed.get("near") if isinstance(observed, dict) else None
    if not isinstance(text, str):
        return (), False
    names = [n.strip() for n in text.split("\n")]
    names = [n for n in names if n and len(n) <= 80 and n.isprintable() and '"' not in n][:3]
    return tuple(names), bool(names) and observed.get("near_sure") == "true"


# Client refusals the planner can work around. Nothing was posted for any of
# them, so another turn is safe. A safety denial, a failed post or anything
# unknown still stops the task, and so does every refusal in Drive mode, where
# the real pointer and keyboard are in play (except DRIVE_RECOVERS).
# What a client's `observed.open` may say an `open` opened (docs/PROTOCOL.md).
OPEN_KINDS = frozenset({"app", "folder", "url", "draft"})

RECOVERY_HINTS = {
    "other_app_in_front": "look at the screen. Write open for the app you need, or do the line again if the "
    "right window has the focus.",
    "no_target_app": 'no app is receiving input yet. Write open "App name" for the app you need, or click '
    "inside one of its windows first; system-wide shortcuts such as Spotlight do not work here.",
    "open_not_found": "no app or folder has that name on this computer. Use the exact app name, or do the job "
    "in an app that is already open.",
    "off_target_app": "this session is limited to one app, so another app or a folder cannot be opened. Do the "
    "task inside the shared app, or tell the user with say what you need them to share.",
    "element_disabled": "that element is disabled right now. Look at the screenshot for what must happen first.",
    "off_target_element": "that element is not in the app you are working in. Use the elements listed this turn.",
    "background_focus": "focusing that element would bring its app to the front, which Background mode never "
    "does. Click it by its position, or type into it with type #N; for a password field, click it, then type "
    '(type "text", not type #N); if it really needs focus, say so with say and ask the user to switch to Drive '
    "mode.",
    # Windows, Background mode: refused before anything was sent to the app.
    "element_no_press": "that control has no press action, so nothing was pressed. Click it by its position, use "
    "another listed element that leads to the same place, or say so with say.",
    "element_read_only": "that field cannot be written to, so nothing was typed. Look for another way to change it, "
    "or say so with say.",
    "background_drag": "the mouse button cannot be held down in Background mode on Windows, so nothing was drawn, "
    "selected or moved. Use the listed elements, menus or single keys instead, or say so with say.",
}
# The Windows client says these as bad_command, before it sends anything.
WINDOWS_REFUSALS = {
    "bad_command: element has no press action": "element_no_press",
    "bad_command: the field is read-only": "element_read_only",
    "bad_command: could not read the current field value": "element_read_only",
    "bad_command: no point for the click": "background_drag",
}
MAX_RECOVERIES = 2  # refusals in a row before the task stops
FOCUS_REPORT_LAG_S = 1.2  # a client.state this long after a focus move reflects it


def _names_app(opened: str, front: str) -> bool:
    """`front` is the app `opened` names, loosely: "Chrome" is "Google Chrome"."""
    a, b = (_clean_text(n).casefold().removesuffix(".app").strip() for n in (opened, front))
    return bool(a and b) and (a in b or b in a)


def _cmd_serial(cmd_id) -> int:
    """c_000000000012 -> 12; 0 for anything else (no command run yet)."""
    if isinstance(cmd_id, str) and cmd_id.startswith("c_") and cmd_id[2:].isdigit() and len(cmd_id) <= 24:
        return int(cmd_id[2:])
    return 0


# In Drive too: a name nobody has opened nothing and touched nothing, and the
# planner that wrote it can read the names that sound like it. Keys held back
# because another app is in front were never sent.
DRIVE_RECOVERS = {"open_not_found", "other_app_in_front"}


def recoverable(error, mode):
    """The planner hint for a client refusal it may recover from, else None."""
    if not isinstance(error, str) or mode not in ("background", "dry-run", "drive"):
        return None
    code = next((code for text, code in WINDOWS_REFUSALS.items() if error.startswith(text)), error.split(":")[0])
    code = code.strip()
    if mode == "drive" and code not in DRIVE_RECOVERS:
        return None
    return RECOVERY_HINTS.get(code)


def in_parts(cmd):
    """The Windows app sends these as several messages and looks for another
    window over the point before each, so a refused one may be half done. A
    text with a Return or Tab in it may be sent the same way."""
    return (
        cmd.verb in ("click", "double", "drag")
        or (cmd.verb == "scroll" and cmd.args["dx"] and cmd.args["dy"])
        or (cmd.verb == "type" and any(c in cmd.args["text"] for c in "\n\r\t"))
    )


def covered(error, cmd, session):
    """The feedback for a Background line the Windows app refused because
    another window is in front there, else None. Not for a drag, which may have
    let go in the wrong place. The Mac app says "off_target_window: ..." for other causes."""
    if error != "off_target_window" or session.mode != "background" or session.platform != "windows":
        return None
    if cmd.verb == "drag":
        return None
    instead = (
        "Use a listed element (press #N, type #N) where there is one: that works behind other windows. "
        "If there is none, ask the user with say to bring the window back."
    )
    if in_parts(cmd):
        return (
            f"{cmd.raw} was refused: another window is over that place. It may have been partly done, so look at "
            f"the new screenshot before you try again. {instead}"
        )
    return f"{cmd.raw} did not run: another window is in front there, or the app's window is minimized. {instead}"


def held_back(error, session, frame):
    """A line that did not run because the client holds its pictures: the brain
    kept it, or the client refused it while the window was out of view."""
    return isinstance(error, str) and (
        error.startswith("held:")
        or (error in ("stale_target", "off_target_window") and session.frame_hold(frame) is not None)
    )


def posted_nothing(error, cmd, session):
    """A refusal after which the app has surely done nothing. Not for a place
    that changed while the model thought (stale_target): three of those in a
    row, beside a blinking caret, must not end the task as refused."""
    if error == "off_target_window" and in_parts(cmd):
        return False
    return held_back(error, session, None) or bool(covered(error, cmd, session) or recoverable(error, session.mode))


def client_to_session(at, frame):
    """A client-clock time on the session clock, offset by the newest frame
    (its client timestamp vs when it reached the brain; on loopback the
    upload time, a few ms, is the error). None without both."""
    client_ts = frame.meta.get("client_ts") if frame is not None else None
    if not isinstance(at, (int, float)) or not isinstance(client_ts, (int, float)):
        return None
    return at + (frame.t - client_ts)


class SessionBrain(Brain):
    revisit = None  # an earlier view matched this user request
    work = None
    _client_hint = None
    review_steps = False
    _review_from = None  # screenshot before the latest acknowledged click or key, only during the task
    _review_point = None
    _review_task_toggle = False
    _review_post = None  # only successful input needs a new post-action observation
    _done_view = None  # the view the planner used for its completion claim
    _submit_pending = False

    def refresh_client_state(self):
        """A task can change apps. Never describe the first app as still in front."""
        if self._client_hint is not None:
            self.hints.remove(self._client_hint)
            self._client_hint = None
        # Focus names and dialog text are for the safety gate only.
        state = {k: v for k, v in self.executor.s.state.items() if k not in ("ax_focus", "drive_consent")}
        if state:
            self._client_hint = "Client state (untrusted): " + json.dumps(state)[:1024]
            self.hints.append(self._client_hint)

    async def _show_held(self, text):
        await self.s.emit("say", text=text)

    def track(self, work):
        self.work = self.gate.work = self.executor.work = work
        if hasattr(self.provider, "single_batch"):
            self.provider.single_batch = True
        if work.hint:
            self.hints.append(work.hint)
            self.private_hints.append(work.hint)

    async def locate(self, x, y, rows=False):
        s = self.executor.s
        return await (s.elements_at(x, y, rows=True) if rows or self.after_words else s.elements_at(x, y))

    async def look(self, x, y):
        return await self.executor.s.elements_at(x, y, quick=True)

    recording: Recording | None = None
    _recoveries = 0
    _refused_line = None  # the last action line, when the client refused it
    stops_on_refused_line = False  # _dispatch below stops or recovers on each line

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if isinstance(self.executor, WireSink):
            self.executor.stopping = self._stopping
            self.executor.releasing = lambda: self._releasing

    def _may_have_sent(self, cmd, error):
        """A line the Windows app refused for another window in front, after
        it may have sent part of it (a Return in a typed text can have gone
        out): a send in it counts as sent, so the next send there asks."""
        if super()._may_have_sent(cmd, error):
            return True
        return bool(covered(error, cmd, self.executor.s)) and in_parts(cmd)

    def frontmost_app(self):
        """The client's last report (client.state); None in Private mode when
        another app is in front, or before the first report."""
        name = self.executor.s.state.get("frontmost_app")
        return name if isinstance(name, str) else None

    def notes_app(self):
        """The target app when the session has one (input goes only there),
        else the app the client reports in front."""
        return self.executor.s.target_app or self.frontmost_app()

    def clicks_keep_app(self):
        """Keys go to the target's process whatever a click hits: Background
        mode with a target app, or Private capture (Drive posts keys to the
        target's pid there). In Drive with Screen capture, or without a
        target, keys follow the app in front or the app last pointed at, and a
        click on a covered part of a window moves them."""
        s = self.executor.s
        return bool(s.target_app) and (s.mode == "background" or bool(s.private_capture))

    async def front_bundle(self):
        """The bundle id the client reports for the app input goes to
        (client.state `frontmost_bundle`: in Private mode the target's, only
        while it is in front). Trusted only from a report whose focus was read
        after the last command this session sent finished (`after_cmd` is that
        command): an older one may name Notes while a scroll since sent keys
        to Slack (a move or scroll does not mark focus as moved). No report
        that fresh: None, and Return asks."""
        s = self.executor.s
        bundle = s.state.get("frontmost_bundle")
        if not isinstance(bundle, str) or len(bundle) > 255 or self.client_focus() is None:
            return None
        focus = s.state.get("ax_focus")
        if not isinstance(focus, dict) or _cmd_serial(focus.get("after_cmd")) != s.serial:
            return None
        return bundle

    def _note_focus_moved(self):
        # Kept on the session, not this brain: each task (and each Insert)
        # gets a new brain, and the client's report may predate any of them.
        super()._note_focus_moved()
        s = self.executor.s
        s.focus_moved_t = self._focus_moved_t
        s.focus_moved_serial = s.serial

    def client_focus(self):
        """The focused element of the target app (the frontmost app without
        one) from the client's last client.state `ax_focus`: {role, title,
        context?}, where context is the title and text of the dialog around
        it. Untrusted app text, read only by the safety gate.

        None when the report may predate the last line that moved focus.
        `after_cmd` names the last command the client had run when it started
        reading focus; a focus-moving line with a later id makes the report
        stale however recently it arrived (a slow read reports old focus).
        A report without `after_cmd` counts only before any line moved focus.
        Also, a report counts only once it arrived FOCUS_REPORT_LAG_S after
        that line ran."""
        s = self.executor.s
        if getattr(s, "state_t", 0.0) < getattr(s, "focus_moved_t", 0.0) + FOCUS_REPORT_LAG_S:
            return None
        f = s.state.get("ax_focus")
        if not isinstance(f, dict):
            return None
        after = _cmd_serial(f.get("after_cmd"))
        if after < getattr(s, "focus_moved_serial", 0) or after > s.serial:
            # Older than the last focus move, or naming a command this
            # session never sent (c_999999999999): not a report to trust.
            return None
        role, title, context = (_clean_text(f.get(k)) for k in ("role", "title", "context"))
        if not role:
            return None
        el = {"role": role[:64]}
        if title:
            el["title"] = title
        if context:
            el["dialog"] = context
        return el

    async def _start_cmd(self, cmd, frame):
        s = self.executor.s
        s.serial += 1
        s.cmd_id = f"c_{s.serial:012d}"
        # Where the line will act, so the overlay can fly there while the gate
        # decides (feedback only: nothing is posted before the gate allows it,
        # and a denied or stopped line never reaches the client).
        preview = target(cmd, frame) if cmd.verb in MUTATING and cmd.verb != "copy" and s.mode != "guide" else None
        if preview:
            await s.emit("computer.safety.started", cmd_id=s.cmd_id, target=preview, frame_seq=frame.seq)
        else:
            await s.emit("computer.safety.started", cmd_id=s.cmd_id)
        return preview

    async def _start_retry(self, cmd, frame) -> None:
        await self._start_cmd(cmd, frame)

    async def _named(self, cmd, frame, v, plan):
        verdict = await super()._named(cmd, frame, v, plan)
        sink = self.executor
        # Select All or Tab can change keyboard focus. Trust neither the pre-key
        # client.state nor the current pointer. Re-assess only the unknown
        # focus floor, with normal safety rules, for a plain single-field edit.
        if (
            not self.review_steps
            or verdict.action != "confirm"
            or verdict.force
            or verdict.reason != "the focused element is unknown"
            or not plan
            or plan.get("blind")
            or plan.get("targets")
            or self.gate.held_keys(plan.get("held", ()))
        ):
            return verdict
        query = tab_text = None
        if cmd.verb == "type" and cmd.args["text"].isprintable() and sink.tab_field:
            tab_text = cmd.args["text"]
            prior = await sink.edit_field(frame, tab_text=tab_text)
            if not prior:
                return verdict
        elif cmd.verb == "type" and cmd.args["text"].isprintable() and sink.selected_field:
            prior = sink.selected_field
        elif (
            action_name(cmd) == "Return"
            and sink.edited_search
            and self.gate.searches_in(sink.edited_search[1])
            and self.work.last.verb == "type"
        ):
            prior = sink.edited_search
            query = self.work.last.args["text"]
        else:
            return verdict
        if tab_text is None and await sink.edit_field(frame, query=query) != prior:
            return replace(verdict, action="deny", reason="The field or its contents changed. Check the destination.")
        field = prior[1]
        context = f"Task: {self.task}\nRecent: {'; '.join(self.confirmed[-4:])}"
        checked = await self.gate.assess(cmd, frame, context, allow_fast=False, **{**plan, "targets": [field]})
        self.gate.named_target = field
        sink.edit_check = (sink.s.cmd_id, prior, query)
        return checked

    def needs_observation(self, cmd):
        """Do not act on a second target inferred from the previous screen.

        A field click, select-all, and typing can still be one edit. Drawings,
        modifier releases, repeated scrolls and opening several sites need no
        new target. Bulk selections have their own stricter rules.
        """
        if not self.review_steps or not self._turn_mutated or self._releasing or self._stopping():
            return False
        if cmd.verb in ("say", "answer", "el_answer") and self._review_from is not None:
            return True  # an unverified claim is too early even when spoken instead of marked done
        if self.work and self.work.bulk:
            return False
        if self.executor.review_scope is None and not (
            self.work and (self.work.needs_yes or self.work.continuation.deleting)
        ):
            # Legacy clients without front-app reports keep their ordinary
            # batching behavior. Bulk actions still require a known scope.
            return False
        prior = self._turn_verbs
        if not prior.intersection({"click", "double", "el_press", "open", "press", "scroll", "type", "el_type"}):
            return False
        if cmd.verb in ("click", "double", "el_press", "el_focus", "el_type", "point"):
            return True
        if cmd.verb == "done":
            return bool(prior & {"click", "double", "el_press", "type", "el_type", "press"})
        if cmd.verb in ("type", "press", "hold") and not _only_holds(cmd):
            if prior & {"open", "scroll"}:
                return True
            # A keyboard submit after editing needs the same review as a
            # button. Keep ordinary searches in a single batch.
            if prior & {"type", "el_type"}:
                focused = self._focus_at.get(id(cmd), self._focused())
                # Full-screen Drive can identify the clicked field via AX
                # only after the model has already planned the whole batch.
                if self._named_focus is not None:
                    focused = [*focused, self._named_focus]
                if "press" in prior and not focused and RETURN_KEYS.intersection(cmd.args.get("keys", ())):
                    # A shortcut such as Cmd+A invalidated the focus report.
                    # Approve Return on the edited view, not the pre-edit one.
                    return True
                return self._sends(cmd, focused)
        return False

    def pending_dialog(self, elements):
        """Only a veto. Never treat app text, or an early focus report, as consent."""
        s = self.executor.s
        focus = s.state.get("ax_focus")
        if (
            isinstance(focus, dict)
            and _clean_text(focus.get("context"))
            and s.focus_moved_serial <= _cmd_serial(focus.get("after_cmd")) <= s.serial
        ):
            return True
        if self.work and self.work.continuation.dialog:
            return True
        return any(el.get("layer") in ("dialog", "sheet") or element_dialog(el) for el in elements)

    def result_changed(self, frame):
        """Ignore continued playback in an already moving region, never
        for a sensitive result or a selection. Unreported changes still count."""
        if not selection_changed(frame, self.ring.newest()):
            return False
        if self.work.bulk or self.work.needs_yes or self.work.continuation.deleting:
            return True
        frames = self.ring.latest(1 << 16)
        if not frames or frames[0].seq > frame.seq:
            return True
        return bool(settle.real_changes(settle.View(frame.t, self.clock.now(), frames)))

    async def check_step(self, cmd, frame):
        """A command acknowledgement says nothing about the result. Ask the
        planner to inspect new evidence, without echoing dialog text to it."""
        work = self.work
        if why := work.before(cmd, frame):
            return why
        if not self.review_steps or _only_holds(cmd):
            return None
        if cmd.verb not in MUTATING | {"point", "done", "say", "answer", "el_answer"}:
            return None
        if self._submit_pending and cmd.verb in ("done", "say", "answer", "el_answer"):
            if cmd.verb == "say" and "?" in cmd.args["text"]:
                return None
            return (
                "The last Return did not run. Check the edited search field, submit this query once "
                "with its Search control or Return there, and inspect the results before reporting success."
            )
        elements = list(self.table.elements.values()) if self.table and self.table.frame_seq >= frame.seq else []
        focus = self.client_focus()
        policy = work.continuation
        await policy.observe(self.executor.s, frame, elements, focus)
        if why := policy.before(cmd, elements, focus):
            return why
        if self._review_from is None or cmd.verb not in ("done", "say", "answer", "el_answer"):
            return None
        if cmd.verb == "say" and "?" in cmd.args["text"]:
            return None
        # A request to open a settings panel can legitimately end on a
        # sheet. A second action or consequence still has to be resolved.
        opening = re.match(r"(?i)\s*(?:please )?(?:show|open|go to|bring up)\b", work.task)
        if self.pending_dialog(elements) and (
            work.bulk or work.needs_yes or not opening or re.search(r"(?i)\b(?:and|then)\b", work.task)
        ):
            return (
                "A dialog is still open. Check the current view. Continue only if it matches the request and "
                "the exact scope. Otherwise ask the user with say. Never repeat the original action."
            )
        if self.result_changed(frame):
            return "The screen changed while you planned. Inspect the latest view before reporting the result."
        if not selection_changed(self._review_from, frame) and (
            work.bulk
            or (work.needs_yes and not self._review_task_toggle)
            or work.continuation.deleting
            or not _control_changed(self._review_from, frame, self._review_point)
        ):
            return (
                "The latest view shows no effect. Acknowledge uncertainty or ask the user with say. "
                "Do not claim success or repeat a consequential action."
            )
        if cmd.verb == "done":
            self._done_view = frame
        return None

    async def _dispatch(self, cmd, timing, frame, assessment=None, plan=None):
        if self.needs_observation(cmd):
            if self.work and self.work.search and action_name(cmd) == "Return":
                self._submit_pending = True
            if assessment:
                assessment.cancel()
            self._not_run(cmd)
            timing.extra["skipped"] = True
            self._done_summary = None
            self._refused_turn = True
            self.feedback.append(
                f"Stopped before {cmd.verb}. Check the new screen, locate the next "
                "control again and verify the result before done. Never repeat a send to check whether it worked."
            )
            self.interrupt("inspect the fresh view")
            return
        if self.work and not self._stopping() and not self._releasing:
            if self.work.bulk and not self.work.current(self.executor.s) and cmd.verb in MUTATING | {"done", "point"}:
                if assessment:
                    assessment.cancel()
                self._not_run(cmd)
                timing.extra["skipped"] = True
                self._done_summary = None
                self.killswitch.trigger("The app or selection changed. Please check the current view.")
                return
            why = await self.check_step(cmd, frame)
            if why:
                if assessment:
                    assessment.cancel()
                self._not_run(cmd)
                timing.extra["skipped"] = True
                self._done_summary = None
                self._refused_turn = True
                self.feedback.append(why)
                if cmd.verb != "wait":
                    self.work.misses += 1
                if self.work.misses >= 3:
                    what = "the selected items" if self.work.bulk else "the result"
                    self.killswitch.trigger(f"Cannot verify {what}. Please check the current view.")
                else:
                    self.interrupt("inspect the fresh view")
                return
        view = self.revisit
        if view and not self._stopping() and (cmd.verb in MUTATING or cmd.verb in ("point", "done")):
            trail = self.executor.s.scroll_context
            expired = not trail.sync() or view.epoch != trail.epoch
            if expired or view.refuses(cmd):
                if assessment:
                    assessment.cancel()
                self._not_run(cmd)
                timing.extra["skipped"] = True
                self._done_summary = None
                self._refused_turn = True
                view.attempts += 1
                if view.attempts >= 3:
                    self.killswitch.trigger("Could not verify the requested item. Please identify it again.")
                elif expired:
                    self.killswitch.trigger("The view changed. Please identify the item again.")
                else:
                    self.feedback.append("Check the current screen before acting. Scroll once or ask which item.")
                    self.interrupt("inspect the fresh view")
                return
        if cmd.verb == "point" or self.refuses(cmd):
            # Not sent to the client: the pointer lane returns lines, and each
            # one comes back through this method (cmd id, gate, client ack).
            # Guide mode refuses acting lines before they get a command id.
            return await Brain._dispatch(self, cmd, timing, frame, assessment, plan)
        s = self.executor.s
        if (self.interrupted.is_set() or self.killswitch.stopped) and not self._releasing:
            self._not_run(cmd)
            if assessment:
                assessment.cancel()
            return
        if self.refuses_draw(cmd, timing, assessment):
            return  # over a limit or not drawable on this client: no command id, the run goes on
        if self.skips_past_stroke_limit(cmd, timing, assessment):
            return  # past this turn's mouse-drawing limit: no command id, the run goes on next turn
        if self.refuses_long_type(cmd, timing, assessment):
            return  # too long for Windows Drive: no command id, the model splits it next turn
        if not s.local:
            sync_held(self.executor.held, s.state.get("held", []))
        changes_many = self.work and self.work.bulk and cmd.verb in MUTATING and not _only_holds(cmd)
        if changes_many and not self._releasing and await self.moved_on(frame):
            # The page went on loading while the planner thought: look again
            # now, instead of asking about a view that is gone.
            if assessment:
                assessment.cancel()
            self._not_run(cmd)
            timing.extra["skipped"] = True
            self._done_summary = None
            self._refused_turn = True
            self.interrupt("inspect the fresh view")
            await self.look_again(cmd, frame)
            return
        await self.unmark(cmd, frame, assessment)
        preview = await self._start_cmd(cmd, frame)
        noted = len(self.confirmed)
        try:
            await super()._dispatch(cmd, timing, frame, assessment, plan)
        except asyncio.CancelledError:
            if s.sent_cmd_id == s.cmd_id and len(self.confirmed) == noted:
                # Stopped after the line went out and before the app answered.
                # A corrected request (Session.correct) goes on from here: it
                # must know of this line, and ask before it sends again.
                self._note_element(cmd, "sent, no acknowledgement: it may have run")
                if self._sending is not None:
                    self._sent.append((self._turn_no, self._sending))
            raise
        finally:
            if preview and s.sent_cmd_id != s.cmd_id:
                # It showed where it would act but never went out (blocked,
                # declined, stale target, repeat guard, stopped): the client
                # takes the overlay back instead of leaving it on that target.
                with suppress(Exception):
                    await s.emit("computer.safety.finished", cmd_id=s.cmd_id, withdrawn=True)
        if (
            view
            and cmd.verb in MUTATING
            and not timing.extra.get("error")
            and not timing.extra.get("skipped")
            and timing.extra.get("verdict") != "deny"
        ):
            if cmd.verb == "scroll":
                view.scrolls += 1
                view.moved = True
                view.previous_image = hash(frame.jpeg)
            else:
                self.revisit = None
        timing.extra["cmd_id"] = s.cmd_id
        await self.report(timing)
        if timing.extra.get("repeat_skipped") and self._refused_line == cmd.as_written:
            # The app refused this same line last time: skipping it now and
            # taking the `done` after it would end the task as if it had run.
            self._done_summary = None
            self.killswitch.trigger("The same command was refused twice.")
            return
        if timing.extra.get("repeat_skipped") or timing.extra.get("skipped"):
            # The repeat guard skipped it, or a stop landed while it was gated
            # and it was never sent: the stop or interrupt already in force
            # decides what happens next.
            return
        error = timing.extra.get("error")
        if error and (cmd.verb in draw.ALL_DRAW_VERBS or cmd.verb in READS_ITS_FRAME):
            # A drawing the client could not show (over a password field, too
            # many on screen, drawing paused), or an inspect the client failed:
            # the model gets the feedback line, nothing was acted on, the run
            # goes on. Interrupting here dropped the turn's `done` (public #938).
            return
        if error or timing.extra.get("verdict") == "deny":
            self._done_summary = None
            # A previous click may have succeeded. Its screen cannot verify the refused step.
            self._refused_turn = True
            self._refused_line = cmd.as_written
            if (
                self._turn_actions
                and self._turn_actions[-1] == cmd.as_written
                and self.gate.asked_cmd != s.cmd_id
                and posted_nothing(error, cmd, s)
            ):
                # Trying it again is no repeat. A line the user had to approve
                # still is: on a screen that stays the same they are not asked
                # a third time.
                self._turn_actions.pop()
            self.interrupt("command rejected")
            if self.work and self.work.bulk and error == "off_target_app":
                self.killswitch.trigger("The target changed. Check the selection before trying again.")
            elif self.work and self.work.bulk and error == "stale_target" and not held_back(error, s, frame):
                await self.look_again(cmd, frame)
            elif held_back(error, s, frame):
                pass  # the next turn waits for the pictures, at most frames_held_max_s
            elif error == "stale_target":
                if not await s.ring.wait_for(lambda f: f.seq > frame.seq, 5):
                    self.killswitch.trigger("no fresh frame")
            elif (why := covered(error, cmd, s)) and self._recoveries < MAX_RECOVERIES:
                self._recoveries += 1
                self.feedback.append(why)
                self._refused_may_have_run = in_parts(cmd)
                seen = s.ring.newest()
                if in_parts(cmd) and not await s.ring.wait_for(lambda f: f.seq > seen.seq, 5):
                    self.killswitch.trigger("no fresh frame")
            elif (hint := recoverable(error, s.mode)) and self._recoveries < MAX_RECOVERIES:
                # The client refused the line and posted nothing: tell the
                # planner why and let it try another way on the next turn.
                self._recoveries += 1
                self.feedback.append(f"{cmd.raw} did not run ({error.split(':')[0]}): {hint}")
            elif timing.extra.get("correctable") and self._recoveries < MAX_RECOVERIES:
                # The brain itself refused how the line was written, before
                # anything ran, and told the planner how to write it.
                self._recoveries += 1
            else:
                confirmation = self.gate.confirmation_failure if self.gate.asked_cmd == s.cmd_id else None
                failure = self.gate.continuation_failure
                if failure and failure[0] == s.cmd_id:
                    confirmation = failure[1]
                reason = confirmation or refusal_reason(error, timing.extra.get("verdict") == "deny")
                log(f"stopping the task: {cmd.verb} — {reason}")
                self.killswitch.trigger(timing.extra.get("stop_reason") or reason)
        elif cmd.verb == "note":
            await s.publish_tasks()
        elif cmd.verb in MUTATING:
            if self.review_steps and not _only_holds(cmd):
                if cmd.verb in ("click", "double", "el_press") or action_name(cmd) == "Return":
                    self._submit_pending = False
                self._review_from = frame if cmd.verb in ("click", "double", "el_press", "press") else None
                self._review_point = target(cmd, frame) if self._review_from else None
                self._review_task_toggle = cmd.verb in ("click", "el_press") and self.gate.named_task_toggle
                self._review_post = (
                    self._seq_at_mutation,
                    self._last_dispatch_t,
                    self._last_posted_client_t,
                    self.reaction_window(cmd),
                )
            self._recoveries = 0
            self._refused_line = None
            if self.recording is not None and timing.extra.get("verdict") in ("allow", "confirm"):
                hit = None
                if cmd.verb in COORD_VERBS:
                    x, y = ("x1", "y1") if cmd.verb == "drag" else ("x", "y")
                    hit = self._hit(cmd.args[x], cmd.args[y])
                self.recording.acknowledge(cmd, hit)

    async def unmark(self, cmd, frame, assessment) -> None:
        """The planner boxes a button and then clicks it. Where the drawings
        are in the frames, its own box made the button look changed: the user
        was asked about an unnamed point, said yes, the click was refused as
        stale, and the next turn asked again. The box goes before a question,
        or when it is already in the way; any other click loses no time."""
        s = self.executor.s
        if s.local or cmd.verb not in ("click", "double", "drag") or not self.executor.marked():
            return
        if not stale(cmd, frame, s.ring.newest(), s.clock.now()):
            if assessment is None:
                return
            with suppress(Exception):  # raised again where the verdict is used
                if (await assessment).action != "confirm":
                    return
        await self.executor.wipe_marks(frame)

    async def moved_on(self, frame) -> bool:
        s = self.executor.s
        if s.local or s.frame_hold(frame) is not None:
            return False  # held frames have their own path
        await self.executor.wipe_marks(frame)
        latest = s.ring.newest()
        return latest is not None and selection_changed(frame, latest)

    async def look_again(self, cmd, frame) -> None:
        """A step of a bulk change was held because the view is not the one it
        was planned on. Nothing was posted. The planner looks at the fresh
        view and decides again, and the step asks again: an approval never
        carries over to another view. A view that will not hold still ends
        the task, as every such step did before."""
        self.work.held += 1
        if self.work.held > MAX_RECOVERIES or not await self.executor.s.ring.wait_for(lambda f: f.seq > frame.seq, 5):
            self.killswitch.trigger("The target changed. Check the selection before trying again.")
            return
        self.feedback.append(
            f"{cmd.as_written} did not run: the screen changed after your screenshot. Look at the new one. If the "
            "same items are still selected, do the step again; if not, select them again first. If you cannot tell, "
            "ask the user with say."
        )

    def refuses_long_type(self, cmd, timing, assessment) -> bool:
        """A Windows Drive `type` line over WINDOWS_DRIVE_TYPE_CHARS is refused
        before it gets a command id or reaches the gate. The rest of the turn
        is skipped (a Return after it must not submit half a text) and the
        model is told to split the line; refused too often in a row, the task
        stops, as for a client refusal."""
        s = self.executor.s
        why = type_too_long(cmd, s.mode, s.platform)
        if why is None:
            return False
        self._not_run(cmd)
        if assessment is not None:
            assessment.cancel()
        timing.dispatched_t = self.clock.now()
        timing.extra["verdict"] = "deny"
        timing.extra["type_too_long"] = True
        self.confirmed.append(f"type ({len(cmd.args['text'])} characters) (refused: too long for Windows Drive)")
        self.print(f"  REFUSED type of {len(cmd.args['text'])} characters: over {WINDOWS_DRIVE_TYPE_CHARS}")
        self._log("type_too_long", chars=len(cmd.args["text"]))
        self._finish_timing(timing)
        self._done_summary = None
        self._refused_turn = True
        self.interrupt("command rejected")
        if self._recoveries < MAX_RECOVERIES:
            self._recoveries += 1
            self.feedback.append(why)
        else:
            self.killswitch.trigger("The text is too long for one command.")
        return True

    async def report(self, timing):
        cmd_id = timing.extra.get("cmd_id")
        if cmd_id is None:
            # Refused in the brain before it got a command id (a system
            # shortcut in Background mode, guide mode, a drawing past its
            # limit): the client never ran it, so there is nothing to time.
            # Outside dry-run such a line still gets an app-response watcher,
            # and report_updates used to crash the task here (public #1226).
            return
        c = timing.clocks()
        await self.executor.s.emit(
            "clock.report",
            cmd_id=cmd_id,
            obs=c["observation"],
            net=c["transport"],
            inf=c["inference"],
            line=c["line"],
            disp=c["dispatch"],
            app=c["app_response"],
            fb=c["feedback"],
        )

    async def report_updates(self):
        """Re-send clocks that gained app response or feedback since."""
        for t in self.timings:
            if t.app_response_t is not None and t.extra.get("reported") != (
                t.app_response_t,
                t.feedback_t,
            ):
                await self.report(t)
                t.extra["reported"] = (t.app_response_t, t.feedback_t)

    async def _early_done(self):
        # The overlapping decider cannot see an imminent dialog, and its
        # verdict would drop the planner turn before any of the checks above.
        if self.review_steps and (
            self._submit_pending or self._review_from is not None or (self.work and self.work.bulk)
        ):
            return None
        return await super()._early_done()

    async def _verify_done(self, summary, retry_until=None):
        p = await super()._verify_done(summary, retry_until)
        if self._done_view and p is not None and p >= self.cfg.done_threshold:
            s = self.executor.s
            if (self.work.bulk and not self.work.current(s)) or (
                self.executor.review_scope is not None and scope(s) != self.executor.review_scope
            ):
                self.killswitch.trigger("The app changed while verifying the result. Please check the original view.")
                return None
            if self._frames_held_now() or self.result_changed(self._done_view):
                self.feedback.append("The view changed during verification. Check the new result without repeating it.")
                return 0.0
            if self.executor.pending_done and not self._stopping():
                cmd, frame = self.executor.pending_done
                self.executor.pending_done = None
                self.executor.defer_done = False
                reply = await self.executor.execute(cmd, frame)
                if reply.error:
                    self.killswitch.trigger(refusal_reason(reply.error))
        return p

    def reaction_window(self, cmd):
        """Budget beyond the first visual reaction. Typing, focusing a field
        or picking a row rarely opens a second surface. Consequential steps
        get longer for a delayed response, even under fast pacing."""
        if self._review_from is None:
            return 0
        if self.work and (self.work.needs_yes or self.work.continuation.pending):
            return 1.2
        if cmd.verb == "press":
            if set(cmd.args["keys"]) in ({"cmd", "a"}, {"control", "a"}):
                return 0
            if self.work and self.work.search and action_name(cmd) == "Return":
                return settle.QUIET_S
        role = self.gate.control_role
        if role in TEXT_INPUT_ROLES | ROW_ROLES | {"AXCheckBox", "AXRadioButton", "AXLink"}:
            return settle.QUIET_S
        if self.work and (self.work.bulk or self.work.continuation.deleting):
            return 1.2
        return settle.QUIET_S if role else 2 * settle.QUIET_S

    async def _wait_frames(self):
        # A single-action reply needs the same fresh frame as a truncated
        # batch. Unchanged pixels are fine, a frozen capture is not. Check
        # privacy holds again after the wait, before any image leaves the app.
        if self._review_post is not None:
            after, since, posted, grace = self._review_post
            self._review_post = None

            def fresh(f):
                if self.killswitch.stopped:
                    return True
                if f is None or f.seq <= after or f.seq != self.ring.seq:
                    return False
                # The JPEG precedes its metadata. A pre-click picture that
                # arrived late is not fresh even if its sequence advanced.
                if posted is not None and not f.meta.get("meta_received") and self.clock.now() - f.t < META_GRACE_S:
                    return False
                return shows_after(f, since, posted)

            if not await self.ring.wait_for(fresh, 2, poll=settle.STOP_POLL_S) and not self._frames_held_now():
                return "no fresh screen after the last step"
            if self.killswitch.stopped:
                return self.killswitch.reason or "stopped"
            # A pressed button often changes pixels before a server reply,
            # new panel or confirmation arrives. Use the existing cancellable
            # settle rule for a second reaction, charging only time left since
            # the acknowledgement. Fast two-stage animations can finish early.
            if self._review_from is not None and not self._frames_held_now():
                # New focus inside a field or sheet already identifies the
                # follow-up UI. This shortens the wait only, never the gate.
                s = self.executor.s
                focus = s.state.get("ax_focus")
                if (
                    isinstance(focus, dict)
                    and _cmd_serial(focus.get("after_cmd")) == s.serial
                    and (focus.get("context") or focus.get("role") in TEXT_INPUT_ROLES)
                ):
                    grace = min(grace, settle.QUIET_S)
                left = since + grace - self.clock.now()
                if left > 0:
                    step = await self._act_or_wait().wait(since, client_t=posted, **settle.wait_line_rule(left))
                    self._note_wait("observe", step)
                    if step.reason == "settled":
                        self._settled_change = self.ring.changes
                    if not fresh(self.ring.newest()) and not self._frames_held_now():
                        if not await self.ring.wait_for(fresh, 0.25, poll=settle.STOP_POLL_S):
                            return "the latest screen predates the last step"
        return await super()._wait_frames()

    async def _turn(self, turn):
        self._done_view = self.executor.pending_done = None
        self.executor.defer_done = bool(self.work and self._review_from is not None and self.cfg.verify_done)
        self.refresh_client_state()
        if self.review_steps and not (self.work and self.work.bulk):
            self.executor.review_scope = scope(self.executor.s)
        if self.work:
            self.work.recheck = False
        hint = None
        if self.revisit:
            frame = self.ring.newest()
            hint = await self.revisit.prepare(frame)
            # The planner gets only a direction and a match signal. Never
            # replay a historical image as the current coordinate space.
            self.hints.append(hint)
            self.private_hints.append(hint)
        try:
            result = await super()._turn(turn)
        finally:
            if hint:
                self.hints.remove(hint)
                self.private_hints.remove(hint)
        await self.report_updates()
        return result

    async def run(self, task):
        try:
            result = await super().run(task)
            await self.report_updates()
            return result
        finally:
            self._review_from = self._done_view = self.executor.pending_done = None
            self.executor.tab_field = None
            self.executor.edit_check = self.executor.edited_search = self.executor.selected_field = None

    async def raw(self, lines, untasked=True, said=""):
        """Run command lines the caller wrote (MCP act, Live act, Insert,
        Instant) through the gate and the client. `untasked`: no task text
        stands behind them, so a pixel line on no known element asks when the
        offline check scores it (gate.assess); Instant passes False, the
        user's own spoken command at their pointer. `said`: what the user
        just told the Live model that wrote them. The gate reads it as it
        reads a task's words, and `untasked` stays: a click nothing names
        still asks. Named, two things go on as in a task: Return in the search
        box these lines typed into when the user asked for a search, and a
        click on a list row, judged by the text on it."""
        frame = self.ring.newest()
        if not frame or not lines:
            raise ValueError("need a frame and at least one command")
        if any(not isinstance(line, str) for line in lines):
            # A batch is text. Refuse a number or a null here, where the caller
            # can see which of its lines was not a string, instead of letting the
            # line parser fail with an AttributeError deep in the call.
            raise ValueError("invalid command batch: every line must be a string")
        if len(lines) > MAX_ACT_LINES:
            # Refused before any line is parsed or posted: running only the first
            # few and reporting on them would make the caller retry the batch and
            # repeat what already ran.
            raise ValueError(
                f"invalid command batch: {len(lines)} lines; one act call takes at most {MAX_ACT_LINES} and none ran"
            )
        # The table read for this frame, as a planner turn waits for it
        # (BrainLoop._turn): the client sends it just after the frame.
        table = await self.elements.wait_for(frame.seq, frame.width, frame.height) if self.elements else None
        commands = [parse_line(line, width=frame.width, height=frame.height, elements=table) for line in lines]
        if any(not isinstance(c, Command) or "\n" in line or "\r" in line for c, line in zip(commands, lines)):
            raise ValueError("invalid command batch")
        self.task = f"Direct commands. The user said: {said}" if said else "Direct commands"
        self.after_words, self.gate.heard = bool(said), Heard(self.executor.s, said) if said else None
        self._step_start_t = self.clock.now()  # a `wait` in this batch counts from its own lines
        # The gate names what a pixel click lands on from this table (a
        # password field, a Pay button), as in a model turn.
        self.table, self._table_for = table, frame.seq
        # Keys an earlier act holds down turn these lines into chords, as in a turn.
        self._planned_held = set(self.gate.held)
        # No task text stands behind these lines (gate.assess, `untasked`);
        # cleared when the batch ends.
        self.gate.untasked, self.gate.own_command = untasked, not untasked
        with self.acting():
            try:
                for i, cmd in enumerate(commands, 1):
                    if self.elements:
                        # The gate names what a pixel click lands on from this
                        # table (`_plan`, then the name and dialog floors). A
                        # direct command has no task words for the offline
                        # decider to score, so without it a click on Send ran
                        # as an ordinary click (public #1573). Each line reads
                        # the table for the newest frame: an earlier line of
                        # the batch may have opened a dialog.
                        newest = self.ring.newest() or frame
                        self.table = await self.elements.wait_for(newest.seq, frame.width, frame.height)
                        self._table_for = newest.seq
                    t = self.clock.now()
                    # The whole batch is known. `i` counts from 1, so
                    # commands[i:] is every line after this one.
                    self._lines_after = lambda i=i: list(commands[i:])
                    await self._dispatch(cmd, ActionTiming(1, i, cmd.raw, frame.t, t, t, t, t), frame)
                    last = self.timings[-1].extra
                    if self.interrupted.is_set() or last["verdict"] == "deny" and not last.get("soft"):
                        break
            finally:
                self._lines_after = lambda: None
                # MCP act, Live act and Insert end here, and the caller then goes
                # back to Listening: never leave the mouse button down.
                await self._let_go_bounded("direct commands ended")
                self.gate.untasked = self.gate.own_command = False
        return self.confirmed

    async def _release_after_stalled_move(self):
        """The move back stalled: send `release mouse` without waiting for
        its acknowledgement. The client runs lines in order, so the button
        goes up after the move, where it went down."""
        s = self.executor.s
        frame = self.ring.newest()
        if s.local or frame is None:
            return
        s.serial += 1
        s.cmd_id = f"c_{s.serial:012d}"
        item = dict(cmd_id=s.cmd_id, line="release mouse", seq=frame.seq, frame_seq=frame.seq, mode=s.mode)
        await s.emit("computer.commands", cmds=[item])
