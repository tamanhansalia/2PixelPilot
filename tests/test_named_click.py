"""Drive on the whole screen: a click whose request says nothing risky is
looked up on the Mac just before it goes out. A button that sends, pays,
deletes for good or allows asks once, by its name; everyday clicks run as they
did, and never wait long for an app that does not answer. Fake app, no model."""

import pytest

from drive_steps import ASKED, AT, CLICK, ORDINARY, el, play
from pixelpilot.safety.named_click import check

TASK = "Task: help me with this page"


def verdict(role, name, wrote=False, **kw):
    return check([el(role, name, **kw)], TASK, wrote)


@pytest.mark.parametrize(
    "name",
    "Send|Send now|Send message|Send anyway|Send & archive|Send to Priya|Submit|Submit order|Post|Post comment|"
    "Publish|Pay now|Pay ₹499|Pay $20.00|Place order|Place your order|Buy now|Checkout|Confirm order|Confirm and pay|"
    "Transfer money|Delete|Delete immediately|Delete Immediately…|Delete forever|Delete account|Yes, delete database|"
    "I understand the consequences, delete this repository|Delete for everyone|Remove|Empty Trash|Move to Trash|"
    "Allow|Always Allow|Allow Once|Authorize|Grant access|Sign in|Sign document|Cancel subscription|"
    "Erase all content and settings|Factory reset|Close account|Deactivate account|Withdraw|Senden|भेजें|Bhejo".split("|"),
)
def test_a_button_that_does_what_nobody_can_take_back_asks(name):
    v = verdict("AXButton", name)
    assert v is not None and v.action == "confirm" and name[:20] in v.reason


@pytest.mark.parametrize(
    "role,names",
    [
        (
            "AXButton",
            "Play|Play Send My Love|Pause|Next|Like|Search|Back|Forward|Close Tab|Compose|New message|New post|Reply|"
            "Reply all|Share|Comment|Save|Cancel|Close|OK|Done|Continue|Skip|Accept all cookies|Allow all|Got it|"
            "View order|Order history|Add to cart|Remove filter|Remove from queue|Remove formatting|Clear search|Format|"
            "Send to back|Undo|Copy|Paste|Select all|New Folder|Rename|Download|Print|More send options|Archive|"
            "Mark as unread|Payment history|Payment methods|Passwords|Signature settings|Restart|Pull requests|Issues|"
            "Priya, please send me the final file when done, 10:42|You: can you delete the old one? 3:14 PM|Sender|Design|"
            "Assign|Playlist|Postpone|Recently deleted|Remove highlight|Join|Answer|Call Priya|Apply filter|Yes|Accept call",
        ),
        (
            "AXLink",
            "How to delete a repository - GitHub Docs|Sent|Trash|Buy iPhone 17|Delete - Wikipedia|Payments|Post Malone|"
            "Sign in|Your Orders|Posts|Reply|Share|42 comments|Transfer news|Pay it Forward|Forgot password?",
        ),
        ("AXTab", "Delete"),
        ("AXRow", "Payment due: pay now"),
        ("AXTextField", "Send a message"),
        ("AXCheckBox", "Delete"),
        ("AXStaticText", "Send"),
    ],
)
def test_everyday_controls_do_not_ask(role, names):
    assert [n for n in names.split("|") if verdict(role, n)] == []


def test_reply_and_share_ask_only_after_something_was_written():
    for name in ("Reply", "Share", "Comment", "Forward"):
        assert verdict("AXButton", name) is None
        assert verdict("AXButton", name, wrote=True) is not None


def test_ok_is_read_with_its_dialog():
    assert verdict("AXButton", "OK", dialog="Export finished") is None
    gone = "Delete Report 12? This cannot be undone."
    assert "Delete Report 12" in verdict("AXButton", "OK", dialog=gone).reason
    assert verdict("AXButton", "Cancel", dialog=gone) is None


def test_send_asks_once_by_name_though_the_request_says_nothing_risky(monkeypatch):
    """29 Dec 2026: "tell Priya I'm late" pressed Send with no question."""
    turns = [CLICK, 'type "I am late"', "click 60 60"]

    def at(x, y):
        name = ("AXTextArea", "Note") if (x, y) == AT else ("AXButton", "Send")
        return [el(*name, x=x - 5, y=y - 5)]

    r = play(monkeypatch, "Tell Priya I am late", turns, at)
    assert [a["summary"] for a in r.asks] == ['click 60 60 (button "Send")']
    assert r.posted[-1] == ("click 60 60", True)
    assert not r.asks[0].get("auto_s")


def test_a_no_keeps_the_button_unpressed(monkeypatch):
    r = play(monkeypatch, "Finish this page for me", CLICK, [el("AXButton", "Pay now")], reply="no")
    assert len(r.asks) == 1 and r.asks[0]["voice_allowed"] is False
    assert r.posted == []


def test_a_group_around_the_words_does_not_hide_the_button(monkeypatch):
    chain = [el("AXStaticText", value="Place order"), el("AXGroup"), el("AXButton")]
    r = play(monkeypatch, "Finish this page for me", CLICK, chain, reply="no")
    assert len(r.asks) == 1 and "Place order" in r.asks[0]["summary"]


def test_ordinary_steps_ask_nothing(monkeypatch):
    """Everyday steps whose words are not risky: no question, no refusal."""
    for said, turns, at in ORDINARY:
        r = play(monkeypatch, said, turns, at)
        assert (r.asks, r.refused, r.state) == ([], [], "done"), said


def test_an_app_that_does_not_answer_costs_a_tenth_of_a_second(monkeypatch):
    r = play(monkeypatch, "Finish this page for me", [CLICK, "click 60 60"], (), delay=None)
    assert r.lines == [CLICK, "click 60 60"] and r.asks == []
    assert max(r.waits) < 0.25


def test_only_a_plain_click_is_looked_up(monkeypatch):
    lines = ["scroll 40 40 0 300", "press down", 'type "hello"', "click 40 40 right", "move 50 50"]
    r = play(monkeypatch, "Look around on this page", lines, [el("AXButton", "Send")])
    assert r.lines == lines and r.queries == [] and r.asks == []


def test_steps_that_asked_before_ask_once(monkeypatch):
    for said, turns, at in ASKED:
        r = play(monkeypatch, said, turns, at)
        assert (len(r.asks), len(r.queries), r.refused) == (1, 1, []), said
