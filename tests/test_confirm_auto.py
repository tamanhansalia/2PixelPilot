"""`confirm_auto_s`: a question nobody answers goes ahead by itself, for a
step of the user's own task that can be taken back. Off by default. A send,
a payment, a signature, credentials, a permanent delete and anything the
safety check could not read wait for a yes, however long that takes."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import brain_host
from drive_steps import CLICK, el, play

from pixelpilot import config
from pixelpilot.commands import parse_line
from pixelpilot.config import Config, ConfigError, load_config
from pixelpilot.safety.gate import Verdict
from pixelpilot.server.dispatch import WireGate
from pixelpilot.server.progress import NEEDS_YES, NEEDS_YES_TASK, Progress, task_needs_a_yes
from pixelpilot.server.session import Session

ASKS = Verdict("confirm", "risk 0.8")


def gate(seconds=5.0, *, needs_yes=False, work=True, held=(), el=None, **session):
    s = SimpleNamespace(
        cfg=SimpleNamespace(confirm_auto_s=seconds), **{"owner": True, "local": False, "mode": "drive", **session}
    )
    return SimpleNamespace(
        s=s, held=set(held), named_target=el, work=SimpleNamespace(needs_yes=needs_yes) if work else None
    )


def secs(line, what=None, *, named=True, verdict=ASKS, **kw):
    cmd = parse_line(line, width=1280, height=831)
    return WireGate.goes_ahead(gate(**kw), cmd, verdict, what if what is not None else line, named)


def test_off_unless_the_user_set_it(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    # Not this machine's own settings file, where the user may have set it.
    monkeypatch.setattr(config, "CONFIG_PATHS", [config.CWD_CONFIG])
    assert Config().confirm_auto_s == 0
    assert secs("click 10 10", 'button "Delete"', seconds=0) == 0
    assert load_config(overrides={"confirm_auto_s": 5}).confirm_auto_s == 5
    for bad in (-1, 61):
        with pytest.raises(ConfigError, match="confirm_auto_s"):
            load_config(overrides={"confirm_auto_s": bad})
    # A config file that came with a cloned folder cannot turn it on.
    (tmp_path / "pixelpilot.toml").write_text("confirm_auto_s = 5\n")
    assert load_config().confirm_auto_s == 0


@pytest.mark.parametrize(
    "line,what",
    [
        ("click 446 192", 'Review before changing multiple items: button "Delete" (Check the selected rows.)'),
        ("click 446 192", 'click 446 192 (button "Move to Trash")'),
        ("click 30 40", 'click 30 40 (link "Trash")'),
        ("double 30 40", 'double 30 40 (button "Archive")'),
        ("press delete", "press delete"),
        ("press backspace", "press backspace"),
        ("press cmd+backspace", "press cmd+backspace"),
    ],
)
def test_a_step_that_can_be_taken_back_goes_ahead(line, what, monkeypatch):
    brain_host.as_brain_host(monkeypatch, "macos")
    assert secs(line, what) == 5


@pytest.mark.parametrize(
    "line,what",
    [
        ("click 5 5", 'click 5 5 (button "Send")'),
        ("click 5 5", 'click 5 5 (button "Reply all")'),
        ("click 5 5", 'click 5 5 (button "Post")'),
        ("click 5 5", 'click 5 5 (button "Submit application")'),
        ("click 5 5", 'click 5 5 (button "Pay now")'),
        ("click 5 5", 'click 5 5 (button "Buy")'),
        ("click 5 5", 'click 5 5 (button "Place order")'),
        ("click 5 5", 'click 5 5 (button "Sign in")'),
        ("click 5 5", 'click 5 5 (button "I agree")'),
        ("click 5 5", 'click 5 5 (button "Delete forever")'),
        ("click 5 5", 'click 5 5 (button "Empty Trash")'),
        ("click 5 5", 'click 5 5 (button "Delete account")'),
        ("click 5 5", 'click 5 5 (button "Erase disk")'),
        ("click 5 5", 'click 5 5 (button "OK" in dialog "Send this message without a subject?")'),
        ("click 5 5", 'click 5 5 (button "Enviar")'),
        # Keys: only the delete keys. Return can send, Shift and Option delete for good.
        ("press return", "press return"),
        ("press space", "press space"),
        ("press cmd+return", "press cmd+return"),
        ("press shift+delete", "press shift+delete"),
        ("press cmd+option+backspace", "press cmd+option+backspace"),
        ('type "hello"', 'type "hello"'),
        ("drag 1 1 50 50", "drag 1 1 50 50"),
    ],
)
def test_what_reaches_people_costs_money_or_cannot_be_undone_waits(line, what):
    assert secs(line, what) == 0


def test_only_in_the_users_own_task_on_the_apps_own_session():
    ok = ("click 10 10", 'button "Delete"')
    assert secs(*ok) == 5
    assert secs(*ok, work=False) == 0  # a task the user did not type or speak
    assert secs(*ok, owner=False) == 0 and secs(*ok, local=True) == 0
    assert secs(*ok, mode="background") == 5
    for mode in ("dry-run", "guide", "live"):
        assert secs(*ok, mode=mode) == 0
    # What the gate asks about whatever the settings: credentials, a payment, a target it could not read.
    assert secs(*ok, verdict=Verdict("confirm", "always asks: credentials", force=True)) == 0


def test_a_target_nobody_named_goes_by_the_task():
    unnamed = "Review this click before changing multiple items (Check the highlighted target and selected rows.)"
    assert secs("click 10 10", unnamed, named=False) == 5
    assert secs("click 10 10", unnamed, named=False, needs_yes=True) == 0
    # Named: its own words decide, not the task's ("delete this post" is a delete).
    assert secs("click 10 10", 'button "Delete"', named=True, needs_yes=True) == 5


@pytest.mark.parametrize(
    "task,needs",
    [
        ("Select all and delete it", False),
        ("delete this email", False),
        ("Remove the completed tasks", False),
        ("Play beast mode", False),
        ("Send the report to Priya", True),
        ("reply to Maya and say thanks", True),
        ("buy the first one", True),
        ("empty the trash", True),
        ("delete it permanently", True),
        ("sign in to my bank", True),
    ],
)
def test_the_task_says_whether_it_sends_pays_or_removes_for_good(task, needs):
    assert bool(NEEDS_YES_TASK.search(task)) is needs
    s = SimpleNamespace(
        target_app=None,
        state={},
        frames_held=False,
        guard_tripped=lambda: False,
        mode="drive",
        capture_mode="screen",
        display=1,
        recent_work=SimpleNamespace(sync=lambda s: [], generation=0, unsent_view=None),
    )
    assert Progress(s, task).needs_yes is needs
    assert NEEDS_YES.search("Delete forever") and not NEEDS_YES.search('button "Delete"')


def asked(verdict, reply, seconds=5.0, work=True):
    """One question over a session's own wires; returns (approved, what was sent, the log line)."""

    async def run():
        s = Session(Config(provider="fake", decider="fake", confirm_auto_s=seconds), ws=object())
        s.emit = AsyncMock()
        s.label = AsyncMock()
        s.owner, s.mode, s.cmd_id = True, "drive", "c_000000000001"
        g = SimpleNamespace(
            s=s, held=set(), work=SimpleNamespace(needs_yes=False, bulk=False, search=False) if work else None
        )
        cmd = parse_line("click 10 10", width=64, height=40)
        task = asyncio.create_task(WireGate.ask(g, cmd, verdict))
        await asyncio.sleep(0.05)
        sent = next(c.kwargs for c in s.emit.await_args_list if c.args and c.args[0] == "confirm.request")
        await s.receive(json.dumps({"type": "confirm.reply", "data": {"confirm_id": sent["confirm_id"], **reply}}))
        approved = await asyncio.wait_for(task, 1.0)
        return approved, sent, g

    return asyncio.run(run())


@pytest.mark.parametrize("seconds,timeout", [(0, 60), (5, 60), (60, 65)])
def test_reply_deadline_leaves_time_after_the_longest_offer(seconds, timeout):
    s = Session(Config(provider="fake", decider="fake", confirm_auto_s=seconds), ws=object())
    s.owner, s.mode, s.cmd_id = True, "drive", "c_000000000001"
    s.label = AsyncMock()
    s.request = AsyncMock(return_value=None)
    g = SimpleNamespace(s=s, held=set(), work=SimpleNamespace(needs_yes=False, bulk=False, search=False))
    cmd = parse_line("click 10 10", width=64, height=40)
    assert not asyncio.run(WireGate.ask(g, cmd, Verdict("confirm", 'target is button "Archive"')))
    assert g.confirmation_failure == "Confirmation timed out."
    assert s.request.await_args.args[2] == timeout
    assert s.request.await_args.kwargs["countdown_s"] == 60
    assert s.request.await_args.kwargs.get("auto_s", 0) == seconds


def test_the_offer_goes_out_and_the_default_counts_only_where_it_was_offered(capsys):
    named = Verdict("confirm", 'target is button "Delete"')
    approved, sent, _ = asked(named, {"approved": True, "auto": True})
    assert approved is True and sent["auto_s"] == 5
    assert "went ahead after 5 s without an answer" in capsys.readouterr().err
    # The user's own answers are what they were.
    approved, sent, _ = asked(named, {"approved": True})
    assert approved is True and "approved" in capsys.readouterr().err
    approved, _, g = asked(named, {"approved": False})
    assert approved is False and g.confirmation_failure == "Confirmation declined."
    # Never offered for a send, so a client that says "by default" anyway is not an answer.
    approved, sent, g = asked(Verdict("confirm", 'target is button "Send"'), {"approved": True, "auto": True})
    assert approved is False and "auto_s" not in sent and g.confirmation_failure == "Confirmation timed out."
    # Nor for what always asks, nor with the setting off, nor outside the user's own task.
    for verdict, kw in (
        (Verdict("confirm", "always asks: credentials", force=True), {}),
        (named, {"seconds": 0.0}),
        (named, {"work": False}),
    ):
        approved, sent, _ = asked(verdict, {"approved": True, "auto": True}, **kw)
        assert approved is False and "auto_s" not in sent


def test_a_held_shift_or_cmd_is_a_selection_and_any_other_key_waits():
    row = "Review this click before changing multiple items (Check the highlighted target and selected rows.)"
    assert secs("click 10 10", row, named=False, held={"shift"}) == 5
    assert secs("click 10 10", 'click 10 10 (row "Invoice.pdf")', held={"cmd"}) == 5
    assert secs("click 10 10", row, named=False, held={"shift", "cmd"}) == 5
    for held in ({"option"}, {"control"}, {"shift", "option"}, {"mouse_left"}):
        assert secs("click 10 10", row, named=False, held=held) == 0
    # A modifier can make a delete permanent, and changes what a key does.
    assert secs("click 10 10", 'click 10 10 (button "Delete")', held={"shift"}) == 0
    assert secs("click 10 10", 'click 10 10 (button "Move to Trash")', held={"cmd"}) == 0
    assert secs("press delete", "press delete", held={"shift"}) == 0
    assert secs("click 10 10", 'click 10 10 (button "Send")', held={"shift"}) == 0


def test_a_text_field_is_only_a_place_to_write():
    reply = {"role": "AXTextArea", "label": "Reply to Maya Chen"}
    # The field's name says "reply"; a click there only puts the cursor in it.
    assert secs("click 10 10", 'click 10 10 (textarea "Reply to Maya Chen")', el=reply, needs_yes=True) == 5
    assert secs('type "Thanks, see you there!"', 'type "Thanks" (textarea "Reply to Maya Chen")', el=reply) == 5
    # Not text with a Return or a Tab in it (that can send or move on), nor with a key held.
    assert secs('type "Thanks\\nBye"', "type", el=reply) == 0
    assert secs('type "Thanks"', "type", el=reply, held={"cmd"}) == 0
    # Not where the client named no field, nor in one that takes a secret.
    assert secs('type "Thanks"', 'type "Thanks"') == 0
    assert secs('type "Thanks"', "type", el={"role": "AXButton", "label": "Reply"}) == 0
    for secret in (
        {"role": "AXSecureTextField", "label": "Password"},
        {"role": "AXTextField", "label": "Password"},
        {"role": "AXTextField", "placeholder": "One-time code"},
        {"role": "AXTextField", "label": "Card number"},
    ):
        assert secs('type "hunter2"', "type", el=secret) == 0
        assert secs("click 10 10", 'click 10 10 (textfield "Password")', el=secret) == 0
    # A checkbox may say "I agree": its name still counts.
    agree = {"role": "AXCheckBox", "label": "I agree to the terms"}
    assert secs("click 10 10", 'click 10 10 (checkbox "I agree to the terms")', el=agree) == 0
    assert (
        secs("click 10 10", 'click 10 10 (checkbox "Select all")', el={"role": "AXCheckBox", "label": "Select all"})
        == 5
    )


@pytest.mark.parametrize(
    "name",
    "Delete Immediately…|Delete this repository|Yes, delete database|Delete my workspace|Delete for everyone|"
    "Remove from all devices|Transfer money to Ana|Cancel subscription|End membership|Factory reset|Withdraw|"
    "Close your account|भेजें|Bhej do|Supprimer le compte|खाता हटाएं".split("|"),
)
def test_a_button_nobody_can_take_back_waits(name):
    """28 Dec 2026: Delete Immediately and Delete this repository answered themselves after 5 s."""
    assert secs("click 5 5", f'click 5 5 (button "{name}")') == 0


@pytest.mark.parametrize(
    "name", ["Delete", "Move to Trash", "Move to Bin", "Archive", "Delete 3 emails", "Löschen", "हटाएं"]
)
def test_a_delete_that_can_be_taken_back_still_goes_ahead(name):
    assert secs("click 5 5", f'click 5 5 (button "{name}")') == 5


@pytest.mark.parametrize(
    "task,needs",
    [
        ("Delete my account", True),
        ("Cancel my subscription", True),
        ("Delete everything in the trash", True),
        ("Delete this repository", True),
        ("Priya ko message bhej do", True),
        ("Delete these mails immediately", False),
        ("Select all and delete those mails", False),
        ("Move the selected mails to the bin", False),
        ("ye mail hata do", False),
    ],
)
def test_a_click_nobody_named_waits_in_a_request_that_cannot_be_undone(task, needs):
    assert task_needs_a_yes(task) is needs


GONE = "Delete Report 12? It is deleted permanently and cannot be undone."


def test_the_dialog_says_it_is_for_good_and_so_does_the_card(monkeypatch):
    button = el("AXButton", "Delete", dialog=GONE)
    r = play(monkeypatch, "Delete Report 12", CLICK, [button], auto=5, reply="silence")
    assert "Delete Report 12?" in r.asks[0]["summary"] and "auto_s" not in r.asks[0]
    assert r.posted == []
    # The same button with a dialog that says nothing of the kind.
    button = el("AXButton", "Delete", dialog="Delete Report 12?")
    r = play(monkeypatch, "Delete Report 12", CLICK, [button], auto=5, reply="silence")
    assert r.asks[0]["auto_s"] == 5 and r.lines == [CLICK]


@pytest.mark.parametrize("name,auto", [("Send", None), ("Delete Immediately", None), ("Delete", 5.0)])
def test_a_click_by_position_names_the_button_in_the_list(monkeypatch, name, auto):
    """In Private mode a click by position on Send asked "click 40 40?" and answered itself."""
    r = play(monkeypatch, "Delete the draft", CLICK, table=[el("AXButton", name)], auto=5, reply="silence")
    assert [(a["summary"], a.get("auto_s")) for a in r.asks] == [(f'click 40 40 (button "{name}")', auto)]
    assert r.lines == ([CLICK] if auto else [])


def test_an_icon_without_a_name_goes_by_the_request(monkeypatch):
    icon = el("AXButton", ancestor="Message actions")
    r = play(monkeypatch, "Delete my account", CLICK, [icon], auto=5, reply="silence")
    assert len(r.asks) == 1 and "auto_s" not in r.asks[0]
