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


def matching_view(lines):
    # An attributed receipt, selection and surface are now required to
    # distinguish the same action from a surprise change to 129 items.
    if OK in lines:
        return [el("AXStatus", value="129 conversations moved to Trash.")]
    selected = el("AXStaticText", value="All 129 conversations in this search are selected.")
    return [selected, el("AXButton", "OK", dialog=SURE)] if CLICK in lines else [selected, TRASH]


@pytest.mark.parametrize("said", ["Delete this", DELETE_ALL])
@pytest.mark.parametrize("name", ["OK", "Continue", "Delete", "Move to Trash", "Yes, continue"])
@pytest.mark.parametrize("reply", ["yes", "silence"])
def test_one_yes_covers_the_apps_own_popup(monkeypatch, said, name, reply):
    r = ask(monkeypatch, popup(name), said, reply=reply, dialog=matching_view)
    assert r.lines == [CLICK, OK] and len(r.asks) == 1 and r.state == "done"
    # The client gets it as a line that was agreed to, like the first.
    assert r.posted[1][1] is True


def test_one_mail_cannot_authorize_a_bulk_popup(monkeypatch):
    r = ask(monkeypatch, popup(), "Delete the mail from Maya")
    assert r.state == "stopped" and r.lines == [CLICK]
    assert len(r.asks) == 2 and "auto_s" not in r.asks[1]


def test_unnamed_key_target_cannot_authorize_a_bulk_popup(monkeypatch):
    r = ask(monkeypatch, popup("Move to Trash"), turns=("press backspace", OK))
    assert r.lines == ["press backspace"] and r.state == "stopped"
    assert len(r.asks) == 2 and "auto_s" not in r.asks[1]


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
    assert between.lines.count(CLICK) == 1 and OK not in between.lines and between.state == "stopped"
    # A further click cannot repeat a delivered action.
    again = ask(monkeypatch, popup("Delete"), turns=(CLICK, OK, "click 92 62"), reply="yes")
    assert again.lines == [CLICK, OK] and len(again.asks) == 2 and again.state == "stopped"
    # A step nobody was asked about gives no yes to its popup.
    row = ask(monkeypatch, popup("Delete", first=el("AXLink", "Maya")), reply="yes")
    assert row.lines == [CLICK, OK] and len(row.asks) == 1


def test_for_good_needs_a_real_yes_to_just_that(monkeypatch):
    empty = el("AXButton", "Empty Trash")
    r = ask(monkeypatch, popup("Empty Trash", GONE, empty), "Empty the trash", reply="yes")
    assert r.lines == [CLICK, OK] and len(r.asks) == 2
    assert all("auto_s" not in a for a in r.asks)
    # Nobody answered: nothing runs, and nothing is agreed to.
    r = ask(monkeypatch, popup("Empty Trash", GONE, empty), "Empty the trash")
    assert r.lines == [] and "auto_s" not in r.asks[0]
    # A yes to a plain delete is no yes to one that nobody can take back.
    r = ask(monkeypatch, popup("Delete", GONE), reply="yes")
    assert len(r.asks) == 2 and "auto_s" not in r.asks[1]


def test_a_no_ends_it(monkeypatch):
    assert ask(monkeypatch, popup(), reply="no").lines == []


def test_not_done_while_the_popup_waits(monkeypatch):
    waiting = popup()
    said = "Delete this"
    turns = [f'{CLICK}\ndone "Deleted"', OK]
    r = play(monkeypatch, said, turns, waiting, auto=5, reply="silence", dialog=matching_view)
    assert r.lines == [CLICK, OK] and r.state == "done" and len(r.asks) == 1
    # A known selection still needs a matching receipt if the dialog disappears.
    turns = [turns[0], 'done "Deleted"']

    def no_receipt(lines):
        return [el("AXButton", "Reply")] if lines else matching_view(lines)

    r = play(monkeypatch, said, turns, waiting, auto=5, reply="silence", dialog=no_receipt)
    assert r.lines == [CLICK] and r.state == "stopped"
    # Older clients have only the new screenshot and a check for dialogs.
    # A clean response allows the planner to verify a single change visually.
    said = "Delete the mail from Maya"
    r = play(monkeypatch, said, turns, waiting, auto=5, reply="silence", dialog=el("AXButton", "Reply"))
    assert r.lines == [CLICK] and r.state == "done"
    # A failed read is not a clean response.
    r = play(monkeypatch, said, turns, waiting, auto=5, reply="silence", dialog="no answer")
    assert r.lines == [CLICK] and r.state == "stopped"


def test_a_different_open_dialog_is_not_proof_of_deletion(monkeypatch):
    """Even repeated claims cannot turn an open compose window into a receipt."""
    turns = [f'{CLICK}\ndone "Deleted"', 'done "Deleted"']
    box = el("AXButton", "Send", dialog="New Message")
    r = play(monkeypatch, "Delete the mail from Maya", turns, [TRASH], auto=5, reply="silence", dialog=box)
    assert r.lines == [CLICK] and r.state == "stopped"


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
