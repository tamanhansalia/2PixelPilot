"""The app answers a step with its own "Are you sure?". 30 Dec 2026: 129 mails
were selected and "delete it" agreed to, Gmail put up "This will affect all 129
conversations" [OK], and that was one more question. Nobody answered it: the
popup stayed open and nothing was deleted. In another run the model said it was
done with the popup still open. A fake app and planner only."""

from types import SimpleNamespace

import pytest

from drive_steps import CLICK, el, play
from pixelpilot.commands import parse_line
from pixelpilot.config import Config
from pixelpilot.server.progress import Progress
from pixelpilot.server.session import Session

SURE = "Confirm bulk action. This action will affect all 129 conversations. Are you sure you want to continue?"
GONE = "Empty Trash? The items will be permanently erased."
OK = "click 90 60"
TRASH = el("AXButton", "Delete")
DELETE_ALL = "Select all and delete it"


def popup(name="OK", dialog=SURE, first=TRASH, **kw):
    """`first` is under CLICK, the popup's button under OK."""
    second = {**el("AXButton", name, **kw), "x": 80, "y": 50, "dialog": dialog}
    return lambda x, y: [second] if x >= 80 else [first]


def ask(monkeypatch, at, said="Delete the mail from Maya", turns=(CLICK, OK), **kw):
    return play(monkeypatch, said, list(turns), at, auto=5, **{"reply": "silence", **kw})


@pytest.mark.parametrize("said", ["Delete the mail from Maya", DELETE_ALL])
@pytest.mark.parametrize("name", ["OK", "Continue", "Delete", "Move to Trash", "Yes, continue"])
@pytest.mark.parametrize("reply", ["yes", "silence"])
def test_one_yes_covers_the_apps_own_popup(monkeypatch, said, name, reply):
    r = ask(monkeypatch, popup(name), said, reply=reply)
    assert r.lines == [CLICK, OK] and len(r.asks) == 1 and r.state == "done"
    # The client gets it as a line that was agreed to, like the first.
    assert r.posted[1][1] is True


def test_the_key_that_deletes_counts_as_a_delete(monkeypatch):
    r = ask(monkeypatch, popup("Move to Trash"), turns=("press backspace", OK))
    assert r.lines == ["press backspace", OK] and len(r.asks) == 1


@pytest.mark.parametrize(
    "name,dialog",
    [
        ("Send", "Send a note to the 129 senders?"),
        ("OK", "This sends a reply to everyone. Continue?"),
        ("Delete", "They are deleted for everyone and cannot be recovered."),
        ("OK", GONE),
        ("Pay now", SURE),
        ("Unsubscribe", SURE),
        ("Archive", SURE),  # not what was agreed to
        ("OK", ""),  # no dialog the app can name
    ],
)
def test_a_popup_that_says_more_is_a_question_of_its_own(monkeypatch, name, dialog):
    r = ask(monkeypatch, popup(name, dialog), reply="yes")
    assert len(r.asks) == 2


@pytest.mark.parametrize("line", ["click 90 60 right", "double 90 60"])
def test_only_a_plain_click_on_its_button(monkeypatch, line):
    assert len(ask(monkeypatch, popup(), turns=(CLICK, line), reply="yes").asks) == 2


def test_only_the_next_step_and_one_popup(monkeypatch):
    # Something else was done in between: the yes is used up.
    between = ask(monkeypatch, popup(), turns=(CLICK, "scroll 0 200", "click 40 40", OK), reply="yes")
    assert between.lines[-1] == OK and len(between.asks) == 2
    # A popup after the popup asks again.
    again = ask(monkeypatch, popup("Delete"), turns=(CLICK, OK, "click 92 62"), reply="yes")
    assert again.lines == [CLICK, OK, "click 92 62"] and len(again.asks) == 2
    # A step nobody was asked about gives no yes to its popup.
    row = ask(monkeypatch, popup("Delete", first=el("AXLink", "Maya")), reply="yes")
    assert row.lines == [CLICK, OK] and len(row.asks) == 1


def test_for_good_needs_a_real_yes_to_just_that(monkeypatch):
    empty = el("AXButton", "Empty Trash")
    r = ask(monkeypatch, popup("Empty Trash", GONE, empty), "Empty the trash", reply="yes")
    assert r.lines == [CLICK, OK] and len(r.asks) == 1
    # Nobody answered: nothing runs, and nothing is agreed to.
    r = ask(monkeypatch, popup("Empty Trash", GONE, empty), "Empty the trash")
    assert r.lines == [] and "auto_s" not in r.asks[0]
    # A yes to a plain delete is no yes to one that nobody can take back.
    r = ask(monkeypatch, popup("Delete", GONE), reply="yes")
    assert len(r.asks) == 2 and "auto_s" not in r.asks[1]


def test_a_no_ends_it(monkeypatch):
    assert ask(monkeypatch, popup(), reply="no").lines == []


def test_not_done_while_the_popup_waits(monkeypatch):
    waiting = lambda x, y: popup()(x, y)  # noqa: E731
    said = "Delete the mail from Maya"
    turns = [f'{CLICK}\ndone "Deleted"', OK]
    r = play(monkeypatch, said, turns, waiting, auto=5, reply="silence", dialog=el("AXButton", "OK", dialog=SURE))
    assert r.lines == [CLICK, OK] and r.state == "done" and len(r.asks) == 1
    # No popup, or a client that lists none: done is done, at once.
    r = play(monkeypatch, said, turns, waiting, auto=5, reply="silence", dialog=el("AXButton", "Reply"))
    assert r.lines == [CLICK] and r.state == "done"
    r = play(monkeypatch, said, turns, waiting, auto=5, reply="silence", dialog="no answer")
    assert r.lines == [CLICK] and r.state == "done"


def test_a_dialog_that_was_no_answer_costs_one_look(monkeypatch):
    """A compose window is a dialog too. Told once, the planner says done again."""
    turns = [f'{CLICK}\ndone "Deleted"', 'done "Deleted"']
    box = el("AXButton", "Send", dialog="New Message")
    r = play(monkeypatch, "Delete the mail from Maya", turns, [TRASH], auto=5, reply="silence", dialog=box)
    assert r.lines == [CLICK] and r.state == "done"


def test_giving_up_on_a_step_that_only_waited_is_sent_back_once():
    """30 Dec 2026: the page moved, and "The delete was blocked because the screen changed" ended the request."""
    s = Session(Config(provider="fake", decider="fake"), ws=object())
    work, frame = Progress(s, DELETE_ALL), SimpleNamespace(jpeg=b"1")
    gives_up, asks = (parse_line(f'say "{t}"', width=64, height=40) for t in ("It was blocked.", "Which ones?"))
    assert work.before(gives_up, frame) is None
    work.held = 1
    assert work.before(asks, frame) is None
    assert "nobody refused" in work.before(gives_up, frame)
    assert work.before(gives_up, frame) is None  # a real problem is still said
