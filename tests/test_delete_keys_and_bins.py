"""Backspace is the Mac's delete key, and in British and Indian English the
Trash is the Bin: both deleted without the question Delete and Move to Trash
ask. Writing stays free of questions. Fake app, no model."""

import pytest

from drive_steps import CLICK, SAFARI, el, play
from pixelpilot.decide.local import empties_bin, risky

MAIL = [el("AXStaticText", value="Your order has been sent"), el("AXCell"), el("AXRow")]
KEYS = ["press backspace", "press forwarddelete"]


@pytest.mark.parametrize("key", KEYS)
def test_a_delete_key_on_a_selected_row_asks_once(monkeypatch, key):
    r = play(monkeypatch, "Tidy my inbox", [CLICK, key], MAIL, auto=5, reply="silence")
    # Trash can be undone: it still goes ahead by itself, whatever the mail is called.
    assert [(a["summary"], a.get("auto_s")) for a in r.asks] == [(f"{key} (the selected cell)", 5.0)]
    assert r.lines == [CLICK, key]
    row = el("AXRow", "Lunch on Friday")
    r = play(monkeypatch, "Tidy my inbox", f"{CLICK}\n{key}", table=[row], reply="no")
    assert r.lines == [CLICK] and [a["summary"] for a in r.asks] == [f"{key} (the selected row)"]


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("more", ["press cmd+a", "press down", "press shift+down"])
def test_the_selection_may_have_grown_since_the_click(monkeypatch, key, more):
    turns = [CLICK, more, key]
    r = play(monkeypatch, "Tidy my inbox", turns, MAIL, auto=5, reply="silence")
    assert [a["summary"] for a in r.asks] == [f"{key} (the selected cell)"] and r.lines == turns
    r = play(monkeypatch, "Tidy my inbox", "\n".join(turns), table=[el("AXRow", "Lunch on Friday")])
    assert [a["summary"] for a in r.asks] == [f"{key} (the selected row)"] and r.lines == turns


@pytest.mark.parametrize("key", KEYS)
def test_editing_text_asks_nothing(monkeypatch, key):
    for turns, at in (
        ([CLICK, 'type "helloo"', key], [el("AXTextArea", "Notes")]),
        ([CLICK, "press cmd+a", key], [el("AXTextField", "Title")]),
        ([CLICK, key], [el("AXGroup")]),  # a page's own editor nobody can name
        ([CLICK, 'type "helloo"', key], MAIL),  # the text went somewhere: it is being edited
        ([key], MAIL),
    ):
        r = play(monkeypatch, "Fix the typo in the note", turns, at)
        assert (r.asks, r.refused, r.lines) == ([], [], turns), (turns, at)


def test_clearing_a_spreadsheet_cell_asks_nothing(monkeypatch):
    numbers = {**SAFARI, "frontmost_app": "Numbers", "frontmost_bundle": "com.apple.iWork.Numbers"}
    r = play(monkeypatch, "Clear the second price", [CLICK, "press backspace"], [el("AXCell")], state=numbers)
    assert r.asks == [] and r.lines == [CLICK, "press backspace"]


@pytest.mark.parametrize("name", ["Move to Bin", "Move to Trash", "Delete"])
def test_move_to_bin_asks_once_and_may_answer_itself(monkeypatch, name):
    said = "Tidy up this window"
    for kw in ({"at": [el("AXButton", name)]}, {"table": [el("AXButton", name)]}):
        r = play(monkeypatch, said, CLICK, auto=5, reply="silence", **kw)
        assert [(a["summary"], a.get("auto_s")) for a in r.asks] == [(f'click 40 40 (button "{name}")', 5.0)], kw


@pytest.mark.parametrize("name", ["Empty Bin", "Empty Trash", "Empty Bin…", "Empty Recycle Bin"])
def test_emptying_a_bin_waits_for_a_yes(monkeypatch, name):
    for kw in ({"at": [el("AXButton", name)]}, {"table": [el("AXButton", name)]}):
        r = play(monkeypatch, "Tidy up this window", CLICK, auto=5, reply="silence", **kw)
        assert len(r.asks) == 1 and "auto_s" not in r.asks[0] and r.lines == [], kw


def test_finders_own_empty_button(monkeypatch):
    finder = {**SAFARI, "frontmost_app": "Finder", "frontmost_bundle": "com.apple.finder"}
    empty = el("AXButton", "Empty")
    r = play(monkeypatch, "Tidy up this window", CLICK, [empty], state=finder, auto=5, reply="silence")
    assert "empties" in r.asks[0]["summary"] and "auto_s" not in r.asks[0]
    # Elsewhere "Empty" is only a word.
    r = play(monkeypatch, "Tidy up this window", CLICK, [empty])
    assert r.asks == []


def test_the_words():
    for name in ("Move to Bin", "Move to Recycle Bin", "Mover a la papelera", "Placer dans la corbeille"):
        assert risky(name), name
    for name in ("Bin", "Trash can icon", "Binary", "Bin-packing", "Cabin"):
        assert not empties_bin(name), name


@pytest.mark.parametrize("place", ["Trash", "Bin"])
def test_moving_the_selected_mails_asks_once_and_answers_itself(monkeypatch, place):
    def under(x, y):
        if x < 56:
            return [el("AXCheckBox", "Select all")]
        return [el("AXButton", f"Move to {place}", x=60)]

    for said in ("Select all and delete those mails", f"Move the selected mails to the {place}"):
        for step in ("click 70 40", "press delete"):
            r = play(monkeypatch, said, [CLICK, step], under, auto=5, reply="silence")
            assert [a.get("auto_s") for a in r.asks] == [5.0] and r.lines == [CLICK, step], (said, step)
