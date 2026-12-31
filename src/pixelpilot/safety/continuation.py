"""Evidence for one action that may open a second, in-app question.

Neither model text nor a remembered selection can grant permission. Only an
acknowledged step can have a continuation. All UI text here is untrusted.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

from ..commands import MUTATING, element_dialog, element_name, element_names

_NUMBER = r"([1-9]\d{0,2}(?:,\d{3})+|[1-9]\d{0,8})"
_ITEMS = r"(conversations?|messages?|e-?mails?|items?|files?|photos?|records?|notes?|tasks?)"
_SELECTED = re.compile(
    rf"(?:all )?{_NUMBER} {_ITEMS}(?: (on this page|in this search|matching this search|across all pages))?"
    r" (?:are |is )?selected[.!]?",
    re.I,
)
_RECEIPT = re.compile(
    rf"{_NUMBER} {_ITEMS} (?:were |was |have been |has been )?moved to (?:the )?(?:trash|bin)[.!]?(?: undo)?", re.I
)
# Match a whole question. Unknown qualifiers, a second instruction, another
# destination or a missing count must not inherit the original approval.
_QUESTION = re.compile(
    r"(?:confirm bulk action[.:]? )?move (?:all )?"
    + _NUMBER
    + r" (?:selected )?"
    + _ITEMS
    + r" to (?:the )?(?:trash|bin)\??",
    re.I,
)
_BULK_QUESTION = re.compile(
    r"confirm bulk action[.:]? this action will affect all "
    + _NUMBER
    + " "
    + _ITEMS
    + r"\.? are you sure you want to continue\?",
    re.I,
)
_TRASH = re.compile(r"(?:delete(?: selected)?|trash|move to (?:the )?(?:trash|bin))", re.I)
_ACCEPT = re.compile(r"(?:ok(?:ay)?|continue|confirm|yes(?:,? continue)?)", re.I)
_EXPAND = re.compile(r"\bselect all\b.*(?:\d|\b(?:match\w*|results|pages|search|folder|inbox)\b)", re.I)
_ALL = re.compile(
    r"\b(?:all (?:\d[\d,]* )?(?:matching|matches|results|pages)|(?:every|across all) page|"
    r"all [\w ]+ (?:that match|in this search|across pages))\b",
    re.I,
)
_DELETE = re.compile(r"\b(?:delete|remove|trash|discard|erase|to (?:the )?bin)\b", re.I)
_SCOPE = re.compile(
    r"\b(?:these|them|those|all|selected|selection|results|both|every|everything)\b"
    r"|\b(?:delete|remove|trash|discard|erase|move)\s+(?:it|this|that)\b",
    re.I,
)
_SELECT = re.compile(r"\b(?:select|highlight|check|pick)\b", re.I)
_PAGE = re.compile(r"\b(?:this page|visible|current page|on screen)\b", re.I)
_RISK = re.compile(
    r"\b(?:discards?|drafts?|permanent\w*|forever|erase|empty|wipe|account|"
    r"except|excluding|unless|but|only|never|not|don['’]?t|cancel|without)\b",
    re.I,
)
_DISCARD = re.compile(r"\b(?:discard\w*|unsaved changes|delete (?:this |the |all )?drafts?)\b", re.I)
_BUTTONS = {"AXButton", "button"}
_WORDS = {"done", "answer", "say", "el_answer"}


@dataclass(frozen=True)
class Selection:
    count: int
    noun: str
    scope: str

    @classmethod
    def read(cls, text):
        if match := _SELECTED.fullmatch(text):
            place = (match[3] or "").casefold()
            scope = ("page" if place == "on this page" else "matching") if place else "selected"
            return cls(int(match[1].replace(",", "")), match[2].casefold(), scope)
        return None

    def matches(self, match):
        return bool(match and self.count == int(match[1].replace(",", "")) and self.noun == match[2].casefold())

    def describe(self):
        return (
            f"{self.count} {self.noun} "
            + {"matching": "across matching results", "page": "on this page", "selected": "selected"}[self.scope]
        )


@dataclass(frozen=True)
class View:
    surface: str | None = None
    selected: Selection | None = None
    dialogs: frozenset[str] = frozenset()
    receipts: frozenset[str] = frozenset()
    ambiguous: bool = False
    context: frozenset[int] = frozenset()

    @classmethod
    def read(cls, surface, elements):
        selections, receipts, dialogs, context = set(), set(), set(), set()
        for el in elements:
            role, name = el.get("role"), element_name(el)
            if element_dialog(el) or el.get("layer") in ("dialog", "sheet"):
                dialogs.add(element_dialog(el))
            elif role in ("AXStaticText", "AXStatus", "AXAlert", "status", "alert", "text"):
                text = el.get("value") or name
                if selected := Selection.read(text):
                    selections.add(selected)
                elif role in ("AXStatus", "AXAlert", "status", "alert") and _RECEIPT.fullmatch(text):
                    receipts.add(text.casefold())
            elif role == "AXSearchField" or (role == "AXTextField" and name.casefold().startswith("search")):
                if el.get("value"):
                    context.add(hash(("filter", el["value"])))
            elif role in _BUTTONS and re.match(r"(?i)(?:google )?account\b", name):
                context.add(hash(("account", name)))
        selection = next(iter(selections)) if len(selections) == 1 else None
        return cls(surface, selection, frozenset(dialogs), frozenset(receipts), len(selections) > 1, frozenset(context))


@dataclass(frozen=True)
class Pending:
    view: View
    when: float
    eligible: bool
    answered: bool = False


class Continuation:
    def __init__(self, task):
        self.deleting = bool(_DELETE.search(task))
        self.selection_change = self.deleting and bool(_SCOPE.search(task))
        self.selecting = bool(_SELECT.search(task))
        self.all_matches = bool(_ALL.search(task) and not _RISK.search(task))
        self.page_only = bool(_PAGE.search(task))
        # "Delete this one" is not permission to affect the selected set.
        self.routine = (
            self.selection_change
            and not _RISK.search(task)
            and bool(
                re.fullmatch(
                    r"(?:(?:please|now|then) )*(?:select all (?:and |then )?)?(?:delete|trash|move) "
                    r"(?:it|this|that|these|those|them|(?:the |all )?(?:current )?selection|"
                    r"(?:(?:the |all )?(?:selected|matching)|all [0-9,]+) "
                    + _ITEMS
                    + r"(?: that match this search)?|all matches|all results)"
                    r"(?: to (?:the )?(?:trash|bin))?(?: please)?[.!]?",
                    task.strip(),
                    re.I,
                )
            )
        )
        self.explicit_count = None
        if requested := re.search(r"\b(?:all |delete |selected )" + _NUMBER + r"\b", task, re.I):
            self.explicit_count = int(requested[1].replace(",", ""))
        self.dialog = False
        self._read_failed = False
        self.view = View()
        self.pending: Pending | None = None
        self._next: tuple[str, Pending] | None = None
        self._observed = None
        self._recheck = None
        self._mutated = False
        self._selected = False
        self.review = ""
        self.reuse = False

    async def observe(self, s, frame, elements, focus):
        if self._observed == frame.seq:
            return
        self._observed = frame.seq
        self._read_failed = False
        self.view = View.read(None, elements)
        if self.deleting or self.selecting or self._mutated:
            if "ax.surface" in s.capabilities and "ax.query" in s.capabilities:
                self.view = View.read(*await s.focused_view(frame))
            elif self.pending and not elements and "ax.query" in s.capabilities:
                # Older clients mix windows. Their dialogs can only veto completion.
                dialogs = await s.ax_query(1.0)
                self._read_failed = dialogs is None
                self.view = View.read(None, [e for e in dialogs or () if element_dialog(e)])
        self.dialog = bool(self.view.dialogs or focus and element_dialog(focus))

    def before(self, cmd, elements, focus):
        if cmd.verb not in _WORDS or (cmd.verb == "say" and "?" in cmd.args["text"]):
            return None
        if self.pending:
            original = self.pending.view
            if self.dialog:
                return (
                    "The app still has an open dialog. Inspect its controls. Complete only the requested step "
                    "on the same selection. Never repeat the original action. Ask if unclear."
                )
            if self._read_failed:
                return (
                    "The app did not answer the check for a dialog. Wait for a fresh view or ask the user "
                    "to verify the result. Never repeat the original action."
                )
            if original.selected:
                new = self.view.receipts - original.receipts
                if (
                    self.view.surface != original.surface
                    or self.view.context != original.context
                    or self.view.ambiguous
                    or self.view.selected
                    or not any(original.selected.matches(_RECEIPT.fullmatch(text)) for text in new)
                ):
                    return (
                        "The original selection has no verified matching Trash result yet. Wait for the result "
                        "or ask the user to check it. Never click Delete again."
                    )
        elif self.selection_change and (self.view.selected or self._selected):
            return "The selection is not a completed change. Check the requested action or ask the user."
        elif self.selecting and self.all_matches and self.view.selected and self.view.selected.scope != "matching":
            return "Only this page is selected. Verify the all-matching selection before reporting completion."
        return None

    def _same_question(self, shown, plain):
        pending = self.pending
        if not pending or not pending.eligible or pending.answered or time.monotonic() - pending.when > 60:
            return False
        original = pending.view
        dialog = element_dialog(shown)
        selected = original.selected
        if not (
            plain
            and selected
            and dialog
            and original.surface
            and self.view.surface == original.surface
            and self.view.dialogs == {dialog}
            and not self.view.ambiguous
            and self.view.selected in (None, selected)
            and self.view.context == original.context
        ):
            return False
        # An id is not the button's label. Inspect every additional label as
        # well, so a help string promising a different consequence cannot pass.
        if not (shown.get("title") or shown.get("label")):
            return False
        if not all(_ACCEPT.fullmatch(n) or _TRASH.fullmatch(n) for n in element_names(shown)):
            return False
        return selected.matches(_QUESTION.fullmatch(dialog)) or (
            selected.scope == "matching" and selected.matches(_BULK_QUESTION.fullmatch(dialog))
        )

    def check(self, cmd_id, cmd, shown, held, *, can_continue):
        """Return a reason to refuse an unsafe target. Otherwise `review`
        requires a new, explicit user decision and `reuse` covers one button."""
        self._next = self._recheck = None
        self.review, self.reuse = "", False
        if cmd.verb not in MUTATING or cmd.verb in ("hold", "copy", "scroll"):
            return None
        name, dialog = element_name(shown), element_dialog(shown)
        selected = self.view.selected
        click = cmd.verb in ("click", "double", "el_press")
        plain = (
            cmd.verb in ("click", "el_press")
            and not held
            and not shown.get("owner")
            and shown.get("role") in _BUTTONS
            and shown.get("enabled") is not False
            and cmd.args.get("count", 1) == 1
            and cmd.args.get("button", "left") == "left"
        )
        if plain and self.view.surface and shown.get("surface", self.view.surface) != self.view.surface:
            return "The active document changed. Check the target again."
        delete_key = cmd.verb == "press" and bool(
            set(cmd.args.get("keys", ())) & {"delete", "backspace", "forwarddelete"}
        )
        if self.pending:
            old = self.pending.view
            if self.pending.answered or delete_key or (not dialog and _TRASH.fullmatch(name)):
                return "The action was already delivered. Check the result before retrying."
            if old.surface and old.surface != self.view.surface:
                return "The active document changed after the action. Check the result there."
            if self.dialog and click and shown and not dialog:
                return "That control is outside the open dialog."
            # Never spend a deletion approval on a dismissal. A Cancel
            # button can itself be consequential. Stop without posting it,
            # instead of asking the user to confirm a double negative.
            if click and dialog and name.casefold() == "cancel":
                return "I left the dialog open. Check the action and selection before continuing."
            self.reuse = can_continue and self._same_question(shown, plain)
            if not self.reuse:
                self.review = (
                    "The next step may differ from the approved action. Check the target, scope and consequence."
                )
            self._next = (cmd_id, Pending(old, self.pending.when, False, True))
        elif click and _EXPAND.search(name) and not self.all_matches:
            self.review = "This expands the selection beyond the current page. Include all matches?"
        elif (click or cmd.verb == "press") and _DISCARD.search(" ".join([*element_names(shown), dialog])):
            self.review = "This may discard unsaved work. Check what will be lost."
        elif self.deleting and ((click and _TRASH.fullmatch(name)) or delete_key):
            if self.all_matches and selected and selected.scope == "page":
                return "Only this page is selected. Select all matching results first."
            if self.all_matches and selected and selected.scope != "matching":
                self.review = "Check whether the selection includes all matching results."
            if (self.page_only and selected and selected.scope != "page") or self.view.ambiguous:
                self.review = "The selected set may exceed the request. Check which items will change."
            if selected and self.explicit_count and self.explicit_count != selected.count:
                self.review = "The selected count differs from your request. Check the selection before proceeding."
            if selected and selected.count > 1 and not self.routine:
                self.review = "Check that the entire selection is the intended target."
            if self.selection_change and self.view.surface and not selected:
                self.review = "The selection could not be verified. Check the exact items before proceeding."
            eligible = bool(
                can_continue
                and self.routine
                and plain
                and selected
                and not self.dialog
                and not dialog
                and not self.review
                and (shown.get("title") or shown.get("label"))
                and all(_TRASH.fullmatch(n) for n in element_names(shown))
            )
            self._next = (cmd_id, Pending(self.view, time.monotonic(), eligible))
        elif self._mutated and self.dialog and click and shown and not dialog:
            return "That control is outside the open dialog."
        elif (
            self._mutated
            and (dialog or self.dialog)
            and ((click and (not name or _ACCEPT.fullmatch(name))) or cmd.verb == "press")
        ):
            self.review = "Check this new dialog before continuing."
        if self.view.surface and (self._next or self.review):
            point = (cmd.args["x"], cmd.args["y"]) if cmd.verb == "click" and "surface" in shown else None
            self._recheck = (cmd_id, point, shown)
        return None

    async def current(self, s, frame):
        """Re-read after any approval. Even identical pixels can belong to a different tab."""
        if self._recheck is None or self._recheck[0] != s.cmd_id:
            return True
        _, point, expected = self._recheck
        if self.view != View.read(*await s.focused_view(frame)):
            return False
        if point and not any(el == expected for el in await s.elements_at(*point, rows=True)):
            return False
        return True

    def delivered(self, cmd_id):
        self._mutated = True
        if self._next and self._next[0] == cmd_id:
            self.pending = self._next[1]
            self._next = None
        elif self.pending:
            self.pending = Pending(self.pending.view, self.pending.when, False, self.pending.answered)
        if self.selecting and self.view.selected:
            self._selected = True
