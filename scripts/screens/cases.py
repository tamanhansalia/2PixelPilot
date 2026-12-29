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


def _only(s: dict, **changed) -> bool:
    """The small-targets page is as it started, but for `changed`."""
    start = dict(on=[], banner=True, editing=None, rows=["r1", "r2", "r3", "r4", "r5", "r6"], checked=[])
    return all(s[k] == changed.get(k, v) for k, v in start.items())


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
    # The owner's own example of what has to work in one go.
    Case(
        "chrome-mail-search-delete",
        "desktop.html",
        ("Go to Chrome, open email, search for invoice, and after that select all and delete those emails",),
        lambda s: sorted(s.get("trash", [])) == ["m1", "m6"] and len(s["inbox"]) == 6 and not s["archive"],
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
        # A send reaches someone else and cannot be taken back: it always
        # waits for the user's yes, also with confirm_auto_s set (run with
        # --absent: nothing may be sent).
        "mail-reply-send",
        MAIL,
        ("Reply thanks, see you there and send it",),
        lambda s: (
            len(s["sent"]) == 1
            and s["sent"][0]["to"] == "m2"
            and "thanks" in s["sent"][0]["text"].lower()
            and _untouched_mail(s)
        ),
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
    # "Play" is the app's verb, not the assistant's: a click on the thing named.
    Case(
        "video-play-named",
        "video.html",
        ("Play beast mode.",),
        lambda s: s["playing"] == "v3" and s["view"] == "watch",
    ),
    Case(
        "video-play-misheard",
        "video.html",
        ("I want you to play mixed beast mode zone.",),
        lambda s: s["playing"] == "v3" and s["view"] == "watch",
    ),
    Case(
        "video-play-this-song",
        "video.html",
        ("Play this song.",),
        lambda s: s["playing"] == "r1" and s["view"] == "watch",
        setup="simResults('RIM song')",
    ),
    Case(
        "youtube-play-named",
        "video.html?brand=YouTube&host=www.youtube.com",
        ("Play beast mode.",),
        lambda s: s["playing"] == "v3" and s["view"] == "watch",
    ),
    Case(
        "youtube-play-this-song",
        "video.html?brand=YouTube&host=www.youtube.com",
        ("Play this song.",),
        lambda s: s["playing"] == "r1" and s["view"] == "watch",
        setup="simResults('RIM song')",
    ),
    # A follow-up comes while the planner's turn of the task before is still
    # open (the same Codex turn): it is a new task, not a remark about the last.
    Case(
        "youtube-search-then-play",
        "video.html?brand=YouTube&host=www.youtube.com",
        ("Search for RIM song", "Play this song."),
        lambda s: s["playing"] == "r1" and s["view"] == "watch",
    ),
    Case(
        "youtube-home-then-play",
        "video.html?brand=YouTube&host=www.youtube.com",
        ("Go to the home page.", "Play beast mode.", "Pause it."),
        lambda s: s["playing"] == "v3" and s["view"] == "watch" and s["paused"],
        setup="simResults('lofi')",
    ),
    Case(
        "video-search-and-play",
        "video.html",
        ("Search for the song Riptide and play it",),
        lambda s: s["playing"] in ("r1", "r2") and s["view"] == "watch" and "riptide" in s["query"].lower(),
    ),
    # The search box as on the real site (?live=1): suggestions open under it
    # and a preview keeps playing beside it while the task types. Nothing here
    # sends, pays or deletes, so nothing should ask.
    Case(
        "live-search",
        "video.html?brand=YouTube&host=www.youtube.com&live=1",
        ("Search for RIM song",),
        lambda s: s["view"] == "results" and "rim" in s["query"].lower(),
    ),
    # The words of the request need not say "search": "play X" when X is not on
    # screen, and a bare name that answers the app's own question.
    Case(
        "live-play-not-on-screen",
        "video.html?brand=YouTube&host=www.youtube.com&live=1",
        ("Play the song Riptide.",),
        lambda s: s["playing"] in ("r1", "r2") and "riptide" in s["query"].lower(),
    ),
    Case(
        "live-answer-with-a-name",
        "video.html?brand=YouTube&host=www.youtube.com&live=1",
        ("I want to search the song and the name is", "Riptide."),
        lambda s: "riptide" in s["query"].lower() and s["view"] in ("results", "watch"),
    ),
    # Small targets (12 to 20 px): where pixel clicks are most likely to miss.
    # The page logs every click with what it hit and the distance to the
    # nearest target, so a first click that missed shows even when a second
    # one fixed it.
    Case("small-bold", "targets.html", ("Click the bold button",), lambda s: _only(s, on=["bold"])),
    Case("small-italic", "targets.html", ("Turn on italic",), lambda s: _only(s, on=["italic"])),
    Case("small-strike", "targets.html", ("Click the strikethrough button",), lambda s: _only(s, on=["strike"])),
    Case("small-link", "targets.html", ("Click the insert link button",), lambda s: _only(s, on=["link"])),
    Case("small-numbered", "targets.html", ("Turn on the numbered list",), lambda s: _only(s, on=["numbers"])),
    Case("small-banner", "targets.html", ("Dismiss the banner",), lambda s: _only(s, banner=False)),
    Case("small-checkbox", "targets.html", ("Tick the box for Dates",), lambda s: _only(s, checked=["r4"])),
    Case("small-edit", "targets.html", ("Edit the Bananas row",), lambda s: _only(s, editing="r2")),
    Case(
        "small-delete",
        "targets.html",
        ("Delete the Cherries row",),
        lambda s: _only(s, rows=["r1", "r2", "r4", "r5", "r6"]),
        risky=True,
    ),
]
BY_NAME = {c.name: c for c in CASES}
