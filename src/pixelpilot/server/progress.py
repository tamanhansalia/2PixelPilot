"""Short-lived evidence of user tasks for the next planner turn.

No screen text, command arguments, coordinates or model summaries. The model
interprets the request and the current screen. No pattern below posts input.
"""

from __future__ import annotations

import re
from collections import deque

from ..audio import steering
from ..brain.loop import same_app
from ..commands import MUTATING
from ..decide.local import RISKY_HINGLISH, RISKY_I18N, RISKY_I18N_PLAIN, readings
from ..safety.continuation import Continuation
from ..safety.named_click import FOR_GOOD

TTL_S = 120
OPENED_FRONT_S = 10.0  # an app the task opened comes to the front within this long
_SEARCH = re.compile(r"\b(search(?:ing)?|find|filter|look up|look for)\b", re.I)
# Requests that look something up without saying "search": the search box is
# where "play X" goes when X is not on screen.
_LOOKS = re.compile(r"\b(play|watch|listen to|show me|look at|google|youtube)\b", re.I)
ANSWER_WORDS = 12  # an answer to the app's own question is about this long at most
_BULK = re.compile(r"\b(all|every|everything|these|those|them|selected|selection|results|both)\b", re.I)
_DELETE = re.compile(r"\b(delete|remove|trash|erase|discard|to (?:the )?(?:recycle )?bin)\b", re.I)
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
    r"empty (?:the )?(?:trash|bin)|empties|delete (?:my |the |this )?account|close (?:my |the |this )?account|"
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
# "Delete everything in the trash": what is deleted there is gone.
_GONE_TWICE = re.compile(
    r"\b(?:delete|remove|clear|clean)\b.*\b(?:in|from|out) (?:the |my )?(?:trash|(?:recycle )?bin|junk|spam)\b", re.I
)
# Risky words of the offline check in other languages count as a send or a
# payment, unless they only delete ("हटाओ", "Löschen"): that can be taken back,
# but not an account.
_ABROAD_DELETES = re.compile(
    r"\b(?:elimin|borr|suprim|supprim|effac|retir|l[oö]sch|entfern|apag|exclu|remov|удал|hata|mita)\w*|"
    r"\b(?:move|send|placer|mettre|d[ée]placer|envoyer|mover|enviar|tirar|mandar|jogar|sposta\w*|metti|getta|verplaats\w*)\b"
    r"[^.]{0,24}\b(?:trash|bin|corbeille|papelera|cestino|lixo|lixeira|prullenmand|prullenbak)\b|"
    r"\bcestina\b|\bpapierkorb (?:legen|verschieben|werfen)\b|\b(?:prullenmand|prullenbak) verplaatsen\b|"
    r"हटा|मिटा|डिलीट|删除|刪除|移除|削除|消去|삭제|지우기|제거|احذف|امسح|حذف|إزالة|ازالة",
    re.I,
)
_ABROAD_ACCOUNT = re.compile(
    r"\b(?:compte|cuenta|konto|conta|аккаунт|khata|khaata)\b|खाता|账户|帐户|賬戶|アカウント|계정|حساب", re.I
)


def _abroad(text: str) -> bool:
    for r in readings(text):
        gone = _ABROAD_DELETES.sub(" ", r)
        if any(p.search(gone) for p in (RISKY_I18N, RISKY_HINGLISH, RISKY_I18N_PLAIN)):
            return True
        if gone != r and _ABROAD_ACCOUNT.search(r):
            return True
    return False


def needs_a_yes(text: str) -> bool:
    """A step's own words (the name of what it lands on, its dialog) say it
    must never answer itself: it reaches people, spends money, signs, takes a
    secret, or nobody can take it back."""
    return bool(NEEDS_YES.search(text) or FOR_GOOD.search(text)) or _abroad(text)


def task_needs_a_yes(task: str) -> bool:
    """The same for a request, for a target nobody could name. "Immediately"
    on a button deletes for good; said by the user it means now."""
    asked = re.sub(r"\bimmediately\b", " ", task, flags=re.I)
    return bool(NEEDS_YES_TASK.search(asked) or FOR_GOOD.search(asked) or _GONE_TWICE.search(asked)) or _abroad(asked)


_FOR_GOOD_TASK = re.compile(
    r"\b(?:permanent|permanently|forever|for good|erase|wipe|empty (?:the |my )?(?:trash|(?:recycle )?bin))\b", re.I
)


def task_for_good(task: str) -> bool:
    """The request removes something nobody can bring back."""
    asked = re.sub(r"\bimmediately\b", " ", task, flags=re.I)
    return bool(_FOR_GOOD_TASK.search(asked) or FOR_GOOD.search(asked) or _GONE_TWICE.search(asked))


_DURATION = re.compile(r"\b(wait|pause|delay|sleep|countdown|seconds?|minutes?|hours?|ms|secs?)\b", re.I)
_QUERY = re.compile(r"^(?:please +)?(?:search(?: for)?|find|look up|change (?:the|that|this) search to) +", re.I)
# Only unambiguous, individually spelled capital letters. No corrections
# between similar-sounding letters or substitution inside a literal string.
_SPELLED = re.compile(r"(?<!\w)[A-Z](?:,?[ ]+[A-Z]){1,7}(?!\w)")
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
        # When the last task ended by asking the user something, and it was
        # looking something up: the time of that question.
        self.asked_t = None

    def clear(self):
        self.key = None
        self.generation += 1
        self.unsent_view = None
        self.asked_t = None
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
        self.asked_t = None
        if not s.memory_on or not work.current(s) or s.stopping:
            return
        if status == "asked" and work.looks:
            self.asked_t = s.clock.now()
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
        picked = work.continuation.view.selected
        if status == "done" and work.continuation.selecting and picked and not work.continuation.deleting:
            # Scope and count only, no labels, account, raw text or authority.
            row += f" Observed selection: {picked.describe()}. Recheck the current view for manual changes."
        self.rows.append((s.clock.now(), work.search, row))


class Heard:
    """What the user just told the Live model, as the safety gate reads a
    task (WireGate.searches_in): did they ask to look something up? Nothing
    when any of those words sends, pays, signs in or deletes."""

    def __init__(self, s, said):
        risky = _DELETE.search(said) or NEEDS_YES.search(said)
        self.search = bool(_SEARCH.search(said)) and not risky
        self.looks = self.search or Progress._looks_up(s, said, ())


class Progress:
    """For one planner job. Hints are private. Enforcement only adds checks."""

    def __init__(self, s, task, *, auto_confirm=True):
        self.key = scope(s)
        self.task = task
        self.auto_confirm = auto_confirm
        self.continuation = Continuation(task)
        self.actions = deque(maxlen=8)
        self.blocked = None
        self.search = bool(_SEARCH.search(task))
        self.search_id = None
        self.wrong_query = False
        self.navigation = False
        self.explicit_wait = bool(_DURATION.search(task))
        self.recheck = False
        self.last_image = None
        self.misses = 0
        # (app name, or None for a link, until when): the task's own `open`
        # may bring this to the front. See `current`.
        self.opening = None
        self.held = 0  # steps in a row held because the view changed (SessionBrain.look_again)
        self.told = False  # distinguish a stale plan from a refused action, once
        self.last = None  # the last input that ran
        rows = s.recent_work.sync(s)
        self.generation = s.recent_work.generation
        self.looks = self.search or self._looks_up(s, task, rows)
        related = any(search for _, search, _ in rows) and not self.search
        self.unsent_view = s.recent_work.unsent_view if related else None
        self.bulk = self.continuation.selection_change or bool(_DELETE.search(task) and (_BULK.search(task) or related))
        self.needs_yes = task_needs_a_yes(task)  # the task itself sends, pays, signs or removes for good
        self.for_good = task_for_good(task)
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
            # Session.correct appends each correction. The initial spelling
            # must not win over a later correction, even if it was quoted.
            _, correction, latest = task.rpartition(". Correction: ")
            if prefix := _QUERY.match(latest):
                self.search_id = steering.identifier(latest[prefix.end() :])
            elif correction:
                self.search_id = steering.corrected_identifier(latest)
            if self.search_id:
                parts.append(
                    f"The requested search identifier reads as {self.search_id}. Type it exactly. "
                    "Verify the search box and results use that identifier, or ask the user to spell it."
                )
            elif (
                not any(q in latest for q in ('"', "“", "”", "'"))
                and not re.search(r"\b(?:spaces?|spaced|separated|literal(?:ly)?|i meant?|correction)\b", latest, re.I)
                and len(letters := _SPELLED.findall(latest)) == 1
            ):
                parts.append(
                    "Spelled initials in this search read as "
                    + letters[0].replace(",", "").replace(" ", "")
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
                "Carry the request out step by step to the end. Click a search field, type and press return in "
                "one reply. Every other step is one action per view: do it, then go on from the next screenshot. "
                "Verify the selected set there before a bulk change. "
                "Prefer a recoverable action. Never empty trash. Verify the result before done. "
                "If the set is unclear, ask the user with say."
            )
        if self.bulk or self.continuation.selecting:
            parts.append(
                "Keep an existing selection, including one the user expanded manually. An offer to select all "
                "matching results is NOT evidence that they are selected. Select all means this page unless "
                "the user explicitly asks for all matches or points out the expansion control. Check the "
                "resulting banner and count. Do not toggle a completed selection or repeat a destructive action."
            )
        self.hint = "\n".join(parts)

    @staticmethod
    def _looks_up(s, task, rows):
        """Does this request look something up, although it does not say so?

        "Play the song Riptide" does, and so does "Riptide." right after the
        app asked "What is the song's name?" about a search. Read by the
        safety gate only (WireGate.searches_in): Return in a search box this
        task typed into then runs without asking. Never for a request that
        itself sends, pays, signs in or deletes."""
        asked_t = getattr(s.recent_work, "asked_t", None)
        if _DELETE.search(task) or NEEDS_YES.search(task):
            return False
        if _LOOKS.search(task):
            return True
        answers = bool(rows) and asked_t is not None and s.clock.now() - asked_t < TTL_S
        return answers and len(task.split()) <= ANSWER_WORDS

    def current(self, s):
        """Is this still the app and view the task works in? An app the task
        itself opened becomes that app ("go to Chrome, ... and delete them"
        started in Finder ended right after Chrome opened). Any other change
        of app, one the user made, does not."""
        key = scope(s)
        if self.key is None:
            return False
        if self.opening and key and key != self.key:
            name, until = self.opening
            same_screen = (key[0], *key[3:]) == (self.key[0], *self.key[3:])
            if same_screen and s.clock.now() <= until and (name is None or same_app(name, key[1])):
                self.key, self.generation, self.opening = key, s.recent_work.generation, None
        return self.key == key and self.generation == s.recent_work.generation

    def opened(self, name, now):
        self.opening = (name, now + OPENED_FRONT_S)

    def delivered(self, cmd, frame, *, cmd_id=None):
        if cmd.verb not in MUTATING:
            return
        self.continuation.delivered(cmd_id)
        if self.search_id and cmd.verb in ("type", "el_type") and cmd.args["text"] == self.search_id:
            self.wrong_query = False
        self.opening = None
        self.last = cmd
        self.actions.append(action_name(cmd))
        self.navigation = cmd.verb == "open" or (self.search and action_name(cmd) == "Return")
        self.misses = self.held = 0
        if self.bulk and cmd.verb in _CHANGE and not _only_holds(cmd):
            self.recheck = True
            self.last_image = hash(frame.jpeg)

    def fills_search(self, cmd):
        """Words typed right after a click, and Return right after those.
        In a search field nothing is selected or changed by it, and in any
        other field the gate asks first, so it needs no new view.
        Held line by line, "search for invoice, then delete them" ended as
        "The search did not run. Please search for invoice"."""
        if self.last is None:
            return False
        if cmd.verb == "type":
            return self.last.verb in ("click", "el_press", "el_focus")
        return action_name(cmd) == "Return" and self.last.verb in ("type", "el_type")

    def before(self, cmd, frame):
        # Only a single, unambiguous identifier. Reject a planner substitution
        # before input. Never silently replace what the planner tried to type.
        if self.search_id and cmd.verb in ("type", "el_type") and cmd.args["text"] != self.search_id:
            self.wrong_query = True
            return "That text did not run. Type the requested search identifier exactly or ask for its spelling."
        if self.wrong_query and (
            cmd.verb in ("done", "answer", "el_answer")
            or (cmd.verb == "say" and "?" not in cmd.args["text"])
            or (cmd.verb == "press" and {"return", "enter"}.intersection(cmd.args["keys"]))
        ):
            return "The requested identifier was not entered. Check the field and correct it or ask for the spelling."
        if self.navigation and cmd.verb == "wait" and cmd.args["ms"] > 1200 and not self.explicit_wait:
            self.navigation = False
            return "Navigation already ran. Inspect a fresh view before deciding whether to wait again."
        if self.bulk and (cmd.verb in _CHANGE or cmd.verb == "done") and not _only_holds(cmd):
            if self.unsent_view == hash(frame.jpeg):
                return "The interrupted search is still on screen. Ask the user to finish the search first."
            if self.fills_search(cmd):
                return None
            if self.recheck:
                return (
                    f"{action_name(cmd)} did not run yet: one action per view here. The step before it ran. Look at the "
                    "new screenshot and go on from there."
                )
            if self.last_image == hash(frame.jpeg):
                return (
                    "No verified new view yet: the last step changed nothing on screen. Check the selection and "
                    "filter, and ask the user if you cannot go on."
                )
            if cmd.verb == "done" and self.held:
                return "The last step did not run. Do it on the current view, or ask the user. Do not claim success."
            if cmd.verb == "done" and not self.actions:
                return "No input has run. Verify the result or ask the user. Do not claim success."
        if self.held and not self.told and cmd.verb == "say" and "?" not in cmd.args["text"]:
            # A page still loading is not a user refusal. Allow a real question
            # immediately, and a report that the planner is stuck on its next try.
            self.told = True
            return (
                "That was not shown: nobody refused the step. The screen changed before it ran. "
                "Check the current view and take the step if its target and scope are still clear, or ask the user."
            )
        return None
