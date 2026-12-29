"""Logins and payments always ask, also by the clipboard and in fields the Mac
lists as plain text: Cmd+V ran in a password or card field without a question,
and so did typing into "passwd" and "Pass code". Fake app, no model."""

import pytest

from drive_steps import CLICK, el, play

FIELDS = [
    el("AXSecureTextField"),
    el("AXTextField", "Card number"),
    el("AXTextField", "passwd"),
    el("AXTextField", label="Pass code"),
]


@pytest.mark.parametrize("field", FIELDS, ids=lambda f: f.get("title") or f.get("label") or "secure")
@pytest.mark.parametrize("line", ["press cmd+v", "press cmd+shift+v", 'type "hunter2"'])
def test_filling_a_secret_field_asks_in_drive(monkeypatch, field, line):
    r = play(monkeypatch, "Fill in the form for me", [CLICK, line], [field], auto=5, reply="silence")
    assert r.lines == [CLICK] and len(r.asks) == 1
    assert "always asks" in r.asks[0]["summary"] and "auto_s" not in r.asks[0]


@pytest.mark.parametrize("field", FIELDS, ids=lambda f: f.get("title") or f.get("label") or "secure")
def test_pasting_into_a_secret_field_asks_with_a_list(monkeypatch, field):
    r = play(monkeypatch, "Fill in the form for me", f"{CLICK}\npress cmd+v", table=[field], reply="no")
    assert r.lines == [CLICK] and len(r.asks) == 1 and "always asks" in r.asks[0]["summary"]


def test_an_ordinary_field_is_looked_up_once_and_asks_nothing(monkeypatch):
    turns = [CLICK, 'type "hello"', "press cmd+v", 'type "there"']
    r = play(monkeypatch, "Write hello in the box", turns, [el("AXTextArea", "Notes")])
    assert r.lines == turns and r.asks == [] and len(r.queries) == 1


def test_continue_under_a_charge_asks(monkeypatch):
    charge = "You will be charged $49.00 today."
    r = play(monkeypatch, "Finish this for me", CLICK, [el("AXButton", "Continue", dialog=charge)], reply="no")
    assert r.lines == [] and "payment" in r.asks[0]["summary"]
    # Private mode also reads the sentence beside the button.
    text = dict(role="AXStaticText", title=charge, x=5, y=5, w=100, h=12)
    r = play(monkeypatch, "Finish this for me", CLICK, table=[text, el("AXButton", "Continue")], reply="no")
    assert r.lines == [] and "payment" in r.asks[0]["summary"]
