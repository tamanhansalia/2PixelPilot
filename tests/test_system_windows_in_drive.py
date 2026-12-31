"""Drive on the whole screen: macOS's own permission prompts and power items.
The brain reads what is under the click; a prompt is another process on top,
which a newer Mac app names as `owner`. Fake app, no model."""

import pytest

import brain_host
from drive_steps import CLICK, el, play

UNC = {"owner": "com.apple.UserNotificationCenter"}
CAMERA = "“Zoom” would like to access the camera."


@pytest.mark.parametrize("name", ["Allow", "Don’t Allow", "OK"])
def test_a_permission_prompt_is_left_for_the_user(monkeypatch, name):
    r = play(monkeypatch, "Tidy up this window", CLICK, [el("AXButton", name, dialog=CAMERA)], extra=UNC)
    assert r.lines == [] and r.asks == []
    assert "system permission prompt (camera)" in r.refused[0]
    assert r.state == "done"  # the model is told and goes on


def test_a_model_that_keeps_pressing_a_prompt_ends_with_a_plain_reason(monkeypatch, capsys):
    under = [el("AXButton", "Allow", dialog=CAMERA)]
    r = play(monkeypatch, "Tidy up this window", [f"click {x} 40" for x in range(36, 46)], under, extra=UNC)
    assert r.lines == [] and r.state == "stopped"
    assert "Answer it yourself" in capsys.readouterr().err


@pytest.mark.parametrize("said", ["Give Zoom camera access", "Click Allow", "allow it"])
def test_it_asks_when_the_user_named_the_permission_or_the_button(monkeypatch, said):
    r = play(monkeypatch, said, CLICK, [el("AXButton", "Allow", dialog=CAMERA)], extra=UNC, auto=5, reply="silence")
    assert len(r.asks) == 1 and "auto_s" not in r.asks[0] and r.lines == []
    r = play(monkeypatch, said, CLICK, [el("AXButton", "Allow", dialog=CAMERA)], extra=UNC)
    assert r.posted == [(CLICK, True)]


@pytest.mark.parametrize("item,ident", [("Shut Down…", "_shutDownRequested:"), ("Restart…", "_restartRequested:")])
def test_the_apple_menu(monkeypatch, item, ident):
    under = [el("AXMenuItem", item, id=ident)]
    r = play(monkeypatch, "Tidy up this window", CLICK, under)
    assert r.lines == [] and r.asks == [] and r.refused[0].startswith("refused: ")
    said = "Shut down my Mac" if "Shut" in item else "Restart my Mac"
    r = play(monkeypatch, said, CLICK, under, auto=5, reply="silence")
    assert len(r.asks) == 1 and "auto_s" not in r.asks[0] and r.lines == []


def test_the_shut_down_dialog_and_keys(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "macos")
    gone = "Are you sure you want to shut down your computer now?"
    login = {"owner": "com.apple.loginwindow"}
    r = play(monkeypatch, "Tidy up this window", CLICK, [el("AXButton", "Shut Down", dialog=gone)], extra=login)
    assert r.lines == [] and r.refused
    r = play(monkeypatch, "Tidy up this window", "press cmd+option+escape")
    assert r.lines == [] and "force quits an app" in r.refused[0]


def test_an_apps_own_restart_runs(monkeypatch):
    under = [el("AXButton", "Restart", id="restart")]
    r = play(monkeypatch, "Start the level again", CLICK, under)
    assert r.lines == [CLICK] and r.asks == [] and r.refused == []
