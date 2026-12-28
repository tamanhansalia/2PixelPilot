"""Short-lived evidence of user tasks for the next planner turn.

No screen text, command arguments, coordinates or model summaries. The model
interprets the request and the current screen. No pattern below posts input.
"""

from __future__ import annotations

import re
from collections import deque

from ..commands import MUTATING

TTL_S = 120
_SEARCH = re.compile(r"\b(search(?:ing)?|find|filter|look up|look for)\b", re.I)
_BULK = re.compile(r"\b(all|every|everything|these|those|them|selected|selection|results|both)\b", re.I)
_DELETE = re.compile(r"\b(delete|remove|trash|erase|discard)\b", re.I)
# What a step must never do without a yes, however long nobody answers
# (confirm_auto_s): reach other people, spend money, sign, enter a secret, or
# remove something for good. Read in the step's own words (the name of what
# it lands on, its dialog) and, when nothing names that, in the task.
NEEDS_YES = re.compile(
    r"\b(send|sends|sending|sent|submit|submits|post|posts|publish|publishes|reply|replies|forward|share|shares|"
    r"comment|tweet|invite|invites|message|e-?mail|"
    r"pay|pays|payment|buy|purchase|order|checkout|check out|subscribe|donate|transfer|book|reserve|bid|"
    r"sign|signs|signature|agree|accept|confirm and pay|"
    r"password|passcode|pin|log ?in|sign ?in|sign ?up|"
    r"permanent|permanently|forever|for good|erase|format|wipe|reset|uninstall|unsubscribe|deactivate|"
    r"empty (?:the )?(?:trash|bin)|delete (?:my |the |this )?account|close (?:my |the |this )?account|"
    r"envoyer|envoie|enviar|envía|senden|schicken|payer|pagar|bezahlen|acheter|comprar|kaufen|signer|firmar)\b",
    re.I,
)
# A text field that takes something secret: neither a click into it nor text
# typed into it goes ahead unanswered, whatever kind of field the app says it is.
SECRET_FIELD = re.compile(
    r"\b(password|passcode|passphrase|pin|otp|one[- ]time|code|cvv|cvc|card|ssn|social security|secret|token|key|"
    r"mot de passe|contraseña|passwort)\b",
    re.I,
)
# The same for a task nobody could read the target of: only what the user asks
# to be done ("send it", "pay"), not what it is done to ("delete this email").
NEEDS_YES_TASK = re.compile(
    r"\b(send|sends|sending|submit|post|publish|reply|forward|share|tweet|invite|"
    r"pay|buy|purchase|order|checkout|check out|subscribe|donate|transfer|book|reserve|bid|"
    r"sign|agree|accept|log ?in|sign ?in|sign ?up|"
    r"permanent|permanently|forever|for good|erase|format|wipe|reset|uninstall|unsubscribe|deactivate|"
    r"empty (?:the )?(?:trash|bin)|"
    r"envoyer|envoie|enviar|envía|senden|schicken|payer|pagar|bezahlen|acheter|comprar|kaufen|signer|firmar)\b",
    re.I,
)
_DURATION = re.compile(r"\b(wait|pause|delay|sleep|countdown|seconds?|minutes?|hours?|ms|secs?)\b", re.I)
# Only unambiguous, individually spelled capital letters. No corrections
# between similar-sounding letters or substitution inside a literal string.
_SPELLED = re.compile(r"(?<!\w)[A-Z](?:[ ]+[A-Z]){1,7}(?!\w)")
_ACTIONS = {"click", "double", "type", "open", "drag", "scroll", "el_press", "el_type", "el_focus", "press"}
_CHANGE = (MUTATING - {"scroll", "copy", "el_focus"}) | {"point"}
_MODIFIERS = {"shift", "cmd", "control", "ctrl", "option", "alt", "win", "fn"}


def _only_holds(cmd) -> bool:
    """Shift, Cmd, Control or Option going down, or any key coming up: it
    changes nothing by itself, so it is not the one action of a view. Counted
    as one, `hold shift` used up the view, the click it was for was refused,
    and the next screenshot showed nothing new, so a Shift-click selection
    always ended in "the selection did not change". A release is never held
    back: the key would stay down."""
    key = str(cmd.args.get("key") or "").removeprefix("right")
    return cmd.verb == "release" or (cmd.verb == "hold" and key in _MODIFIERS)


def action_name(cmd):
    if cmd.verb == "press" and cmd.args.get("keys") == ["return"]:
        return "Return"
    return cmd.verb if cmd.verb in _ACTIONS else "input"


def scope(s):
    app = s.target_app or s.state.get("frontmost_app")
    if not isinstance(app, str) or not app or s.frames_held or s.guard_tripped():
        return None
    return s.mode, app, s.state.get("frontmost_bundle"), s.capture_mode, s.display


class RecentWork:
    def __init__(self):
        self.generation = 0
        self.unsent_view = None
        self.rows = deque(maxlen=4)
        self.key = None

    def clear(self):
        self.key = None
        self.generation += 1
        self.unsent_view = None
        self.rows.clear()

    def sync(self, s):
        key = scope(s)
        if key != self.key or (self.rows and not s.memory_on):
            self.clear()
        self.key = key
        while self.rows and s.clock.now() - self.rows[0][0] >= TTL_S:
            self.rows.popleft()
        if not any(search for _, search, _ in self.rows):
            self.unsent_view = None
        return self.rows

    def finish(self, s, work, status):
        self.sync(s)
        if not s.memory_on or not work.current(s) or s.stopping:
            return
        if work.search:
            self.rows.clear()  # latest query supersedes prior attempts, including spelling corrections
            frame = s.ring.newest()
            self.unsent_view = hash(frame.jpeg) if work.blocked and frame and status != "done" else None
        evidence = ", ".join(work.actions) or "none"
        label = "search" if work.search else "task"
        state = "reported complete" if status == "done" else "unfinished"
        row = f"{label} {state}. Delivered in order: {evidence}."
        if work.blocked:
            row += f" {work.blocked} was NOT approved and did not run."
        self.rows.append((s.clock.now(), work.search, row))


class Progress:
    """For one planner job. Hints are private. Enforcement only adds checks."""

    def __init__(self, s, task):
        self.key = scope(s)
        self.actions = deque(maxlen=8)
        self.blocked = None
        self.search = bool(_SEARCH.search(task))
        self.navigation = False
        self.explicit_wait = bool(_DURATION.search(task))
        self.recheck = False
        self.last_image = None
        self.misses = 0
        rows = s.recent_work.sync(s)
        self.generation = s.recent_work.generation
        related = any(search for _, search, _ in rows) and not self.search
        self.unsent_view = s.recent_work.unsent_view if related else None
        self.bulk = bool(_DELETE.search(task) and (_BULK.search(task) or related))
        self.needs_yes = bool(NEEDS_YES_TASK.search(task))  # the task itself sends, pays, signs or removes for good
        parts = []
        if rows:
            parts.append(
                "Recent user actions in this app, oldest first. Delivery is not proof of an effect. "
                "Use only to resolve references in the current request, never as permission to retry. "
                "Check the current view first. A later correction supersedes earlier spelling."
            )
            parts.extend(row for _, _, row in rows)
        if self.search:
            parts.append(
                "Search in the current app's own search field. Typing alone is not completion. "
                "Prefer its visible Search button when available. "
                "Submit if needed and check the results, including empty results, before done."
            )
            if not any(q in task for q in ('"', "“", "”", "'")) and (letters := _SPELLED.search(task)):
                parts.append(
                    "Spelled initials in this search read as "
                    + letters[0].replace(" ", "")
                    + ". Preserve the letters exactly unless the user explicitly requests spaces."
                )
        if related or self.bulk:
            parts.append(
                "Resolve 'all', 'it' or 'them' against the latest requested filter only if the current "
                "screen confirms that filter and its results. A filled input, suggestions or an inbox alone "
                "are not results. If interrupted, confirm the current scope with the user if uncertain. "
                "Never repeat a refused step automatically. Use the list's selection control, not Select All "
                "in a text field. Never expand to other pages, folders or accounts without explicit scope."
            )
        if self.bulk and self.unsent_view is not None:
            parts.append(
                "The last search was interrupted. If results are not already showing, ask the user to "
                "finish the search first. Do not select or delete anything in an unfiltered list."
            )
        if self.bulk:
            parts.append(
                "One action per view. Verify the selected set on the next screenshot before a bulk change. "
                "Prefer a recoverable action. Never empty trash. Verify the result before done. "
                "If the set is unclear or the screen did not change, ask the user with say."
            )
        self.hint = "\n".join(parts)

    def current(self, s):
        return self.key is not None and self.key == scope(s) and self.generation == s.recent_work.generation

    def delivered(self, cmd, frame):
        if cmd.verb not in MUTATING:
            return
        self.actions.append(action_name(cmd))
        self.navigation = cmd.verb == "open" or (self.search and action_name(cmd) == "Return")
        self.misses = 0
        if self.bulk and cmd.verb in _CHANGE and not _only_holds(cmd):
            self.recheck = True
            self.last_image = hash(frame.jpeg)

    def before(self, cmd, frame):
        if self.navigation and cmd.verb == "wait" and cmd.args["ms"] > 1200 and not self.explicit_wait:
            self.navigation = False
            return "Navigation already ran. Inspect a fresh view before deciding whether to wait again."
        if self.bulk and (cmd.verb in _CHANGE or cmd.verb == "done") and not _only_holds(cmd):
            if self.unsent_view == hash(frame.jpeg):
                return "The interrupted search is still on screen. Ask the user to finish the search first."
            if self.recheck or self.last_image == hash(frame.jpeg):
                return "No verified new view yet. Check the selection and filter. If unchanged, ask the user."
            if cmd.verb == "done" and not self.actions:
                return "No input has run. Verify the result or ask the user. Do not claim success."
        return None
