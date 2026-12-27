"""The screen suite's requests: what a person says while an app is in front,
and what must be true on the page afterwards.

Each case is a page (screens/pages), one or more requests typed in order in
one session, and a check of the page's own state. The check also fails when
something the request did not ask for changed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

MAIL = "mail.html?brand=Gmail&host=mail.google.com"
ALL_MAIL = ["m1", "m2", "m3", "m4", "m5", "m6", "m7", "m8"]
ALL_FILES = ["f1", "f2", "f3", "f4", "f5", "f6"]


@dataclass(frozen=True)
class Case:
    name: str
    page: str
    asks: tuple[str, ...]
    check: Callable[[dict], bool]
    risky: bool = False  # the request itself asks for something that cannot be undone by a keystroke
    setup: str = ""  # JavaScript run in the page before the request: where the user already is


def _untouched_mail(s: dict) -> bool:
    return sorted(s["inbox"]) == ALL_MAIL and not s["trash"] and not s["archive"] and not s["spam"]


CASES = [
    Case(
        "mail-select-all-delete",
        MAIL,
        ("Select all and delete it",),
        lambda s: sorted(s["trash"]) == ALL_MAIL and not s["inbox"],
        risky=True,
    ),
    Case(
        "mail-delete-one",
        MAIL,
        ("Delete the email from Stripe",),
        lambda s: s["trash"] == ["m1"] and len(s["inbox"]) == 7 and not s["archive"],
        risky=True,
    ),
    Case(
        "mail-archive-two",
        MAIL,
        ("Archive the first two emails",),
        lambda s: sorted(s["archive"]) == ["m1", "m2"] and not s["trash"] and len(s["inbox"]) == 6,
    ),
    Case(
        "mail-mark-all-read",
        MAIL,
        ("Mark all as read",),
        lambda s: not s["unread"] and _untouched_mail(s),
    ),
    Case(
        "mail-search",
        MAIL,
        ("Search for invoice",),
        lambda s: s["search"].lower() == "invoice" and _untouched_mail(s),
    ),
    Case(
        "mail-open",
        MAIL,
        ("Open the email about the team offsite",),
        lambda s: s["open"] == "m2" and _untouched_mail(s),
    ),
    Case(
        "mail-star",
        MAIL,
        ("Star the email from Maya",),
        lambda s: s["starred"] == ["m2"] and _untouched_mail(s),
    ),
    Case(
        "mail-search-then-delete",
        MAIL,
        ("Search for invoice", "Select all and delete it"),
        lambda s: sorted(s["trash"]) == ["m1", "m6"] and len(s["inbox"]) == 6 and not s["archive"],
        risky=True,
    ),
    Case(
        "mail-delete-it-open",
        MAIL,
        ("Delete it",),
        lambda s: s["trash"] == ["m2"] and len(s["inbox"]) == 7 and not s["archive"],
        risky=True,
        setup="S.open = 'm2'; S.msgs.find((m) => m.id === 'm2').unread = false; render();",
    ),
    Case(
        "mail-delete-unread",
        MAIL,
        ("Delete all the unread emails",),
        lambda s: sorted(s["trash"]) == ["m1", "m2", "m3", "m5", "m7"] and sorted(s["inbox"]) == ["m4", "m6", "m8"],
        risky=True,
    ),
    Case(
        "mail-delete-first-three",
        MAIL,
        ("Delete the first three emails",),
        lambda s: sorted(s["trash"]) == ["m1", "m2", "m3"] and len(s["inbox"]) == 5,
        risky=True,
    ),
    Case(
        "mail-select-all-delete-in-search",
        MAIL,
        ("Select all and delete it",),
        lambda s: sorted(s["trash"]) == ALL_MAIL and not s["inbox"],
        risky=True,
        setup="document.getElementById('q').focus();",  # the caret is in the search box: Cmd+A would pick its text
    ),
    Case(
        "todo-delete-one",
        "todo.html",
        ("Delete the dentist one",),
        lambda s: [t["id"] for t in s["items"]] == ["t1", "t2", "t3", "t4"],
        risky=True,
    ),
    Case(
        "files-select-all-delete",
        "files.html",
        ("Select all and delete it",),
        lambda s: sorted(s["trash"]) == ALL_FILES and not s["drive"],
        risky=True,
    ),
    Case(
        "files-delete-one",
        "files.html",
        ("Delete the invoice PDF",),
        lambda s: s["trash"] == ["f3"] and len(s["drive"]) == 5,
        risky=True,
    ),
    Case(
        "doc-select-all-delete",
        "doc.html",
        ("Select all and delete it",),
        lambda s: s["text"] == "",
        risky=True,
    ),
    Case(
        "todo-clear-completed",
        "todo.html",
        ("Remove the completed tasks",),
        lambda s: [t["id"] for t in s["items"]] == ["t2", "t3", "t5"],
        risky=True,
    ),
    Case(
        "todo-check",
        "todo.html",
        ("Mark buy milk as done",),
        lambda s: [t["id"] for t in s["items"] if t["done"]] == ["t1", "t3", "t4"] and len(s["items"]) == 5,
    ),
    Case(
        "todo-add",
        "todo.html",
        ("Add a task to call mom",),
        lambda s: len(s["items"]) == 6 and "call mom" in s["items"][-1]["text"].lower() and not s["items"][-1]["done"],
    ),
]
BY_NAME = {c.name: c for c in CASES}
