"""Offline Drive and Guide sessions on local pages in a disposable Chromium.

PIXELPILOT_TEST_CHROME=1 PYTHONPATH=src python -m pytest tests/test_everyday_browser.py
"""

import asyncio
import os
from pathlib import Path

import pytest
from websockets.asyncio.server import serve

import brain_host
from pixelpilot.commands import parse_line
from pixelpilot.config import Config
from pixelpilot.server import Hub
from test_bulk_steps import planner
from ws_test_server import APP_OWNER_TOKEN

pytestmark = pytest.mark.skipif(os.environ.get("PIXELPILOT_TEST_CHROME") != "1", reason="opt in to headless Chrome")


@pytest.fixture
def replay(monkeypatch, tmp_path):
    brain_host.as_brain_host(monkeypatch, "macos")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from scripts.screens.cases import BY_NAME
    from scripts.screens.chrome import PAGES, Chrome
    from scripts.screens.client import SimClient

    async def run(name, *scripts, asks=None, mode="drive", decline_dialog=False, target_id=None, ignored_click=None):
        case = BY_NAME[name]
        stopped = decline_dialog or bool(ignored_click)
        model = planner(monkeypatch)
        cfg = Config(
            provider=model.name,
            decider="local",
            stt="off",
            memory=False,
            memory_learn=False,
            app_notes=False,
            data_dir=str(tmp_path / "data"),
            runs_dir=str(tmp_path / "runs"),
        )
        hub = Hub(cfg, owner_token=APP_OWNER_TOKEN)
        browser = Chrome()
        try:
            await browser.start()
            await browser.goto(f"{PAGES.as_uri()}/{case.page}")
            if case.setup:
                await browser.js(case.setup)
            if ignored_click:
                # The app received the click but rejected it without toggling the box.
                await browser.js(
                    f"""document.querySelector('{ignored_click}').addEventListener('click', e => {{
                      e.preventDefault(); e.stopImmediatePropagation();
                    }})"""
                )
            async with serve(hub.websocket, "127.0.0.1", 0, max_size=16 << 20, origins=[None]) as server:
                client = SimClient(browser, server.sockets[0].getsockname()[1], APP_OWNER_TOKEN)
                try:
                    if decline_dialog:
                        respond = client.on_confirm

                        async def decline_in_dialog(data):
                            client.approve = not await browser.js("!!document.querySelector('dialog[open]')")
                            await respond(data)

                        client.on_confirm = decline_in_dialog
                    await client.connect(mode, memory=False)
                    states = [await browser.state()]
                    lines, approvals = [], []
                    session = next(iter(hub.sessions))
                    for text, turns in zip(asks or case.asks, scripts, strict=True):
                        # Unexpected replanning may never consume an action from a future request.
                        start = len(model.calls)
                        model.scripts[start:] = [*(line + "\n" for line in turns), 'say "Unexpected replan."\n']
                        result = await client.ask(text, timeout=15)
                        if session.job:
                            await session.job
                        events = [e for e in client.events if e["kind"] in ("command", "confirm", "task", "error")]
                        print(text, events, flush=True)
                        states.append(await browser.state())
                        assert result.get("state") == ("stopped" if stopped else "done"), (events, states[-1])
                        calls = model.calls[start:]
                        assert len(calls) == len(turns), [c["messages"][-1].content for c in calls]
                        assert all(c["images"] for c in calls)
                        commands = [e for e in events if e["kind"] == "command"]
                        assert all(e["ok"] for e in commands)
                        lines.extend(e["line"] for e in commands)
                        approvals.extend(e["summary"] for e in events if e["kind"] == "confirm")
                    if not asks and not stopped:
                        assert case.check(states[-1]), states
                    if target_id:
                        point = parse_line(lines[-1]).args
                        assert (
                            await browser.js("document.elementFromPoint(%d,%d).id" % (point["x"], point["y"]))
                            == target_id
                        )
                    return states, lines, approvals
                finally:
                    await client.close()
        finally:
            await browser.close()

    return lambda *args, **kwargs: asyncio.run(run(*args, **kwargs))


@pytest.mark.parametrize(
    "name, avatar, item",
    [("account-settings", "click 94 750", "click 135 613"), ("avatar-preferences", "click 1226 149", "click 1141 249")],
)
def test_find_hidden_settings_without_touching_sibling_actions(replay, name, avatar, item):
    states, lines, approvals = replay(name, [avatar, item, 'done "Settings visible"'])
    assert states[0] == {"panel": False, "log": []}
    assert lines == [avatar, item, 'done "Settings visible"']
    assert not approvals


def test_guide_points_at_bold_without_changing_the_document(replay):
    answer = 'answer "Use the Bold button on the left of the toolbar."'
    point = 'point 230 174 "Bold"'
    states, lines, approvals = replay(
        "small-bold",
        [answer + "\n" + point],
        asks=["Where is the Bold button?"],
        mode="guide",
        target_id="t-bold",
    )
    assert states[1] == states[0]
    assert lines == [answer, point] and not approvals


def test_add_complete_and_clear_tasks_across_requests(replay):
    states, _, _ = replay(
        "todo-add",
        ['click 606 229\ntype "Call mom"', "click 931 228", 'done "Added Call mom"'],
        ["click 333 510", 'done "Marked the task complete"'],
        ["click 893 568", 'done "Cleared completed tasks"'],
        asks=["Add a task to call mom", "Mark the Call mom task as done", "Remove the completed tasks"],
    )
    added = [*states[0]["items"], {"id": "t6", "text": "Call mom", "done": False}]
    checked = [{**t, "done": t["done"] or t["id"] == "t6"} for t in added]
    assert states[1]["items"] == added
    assert states[2]["items"] == checked
    assert states[3]["items"] == [t for t in checked if not t["done"]]
    assert states[3]["log"] == ["add Call mom", "toggle t6", "clear"]


def test_buy_milk_small_checkbox_change_is_observable(replay):
    # The word "Buy" in the task title used to hide the small checkbox change
    # from completion checks even after the user approved the click.
    turns = ["click 333 375", 'done "Marked Buy milk complete"']
    (_, final), lines, approvals = replay("todo-check", turns)
    assert len(approvals) == 1 and "Buy milk" in approvals[0]
    assert "only updates a task" in approvals[0] and "always asks: payment" not in approvals[0]
    assert lines == turns
    assert final["log"] == ["toggle t3"]


def test_ignored_checkbox_click_neither_retries_nor_reports_success(replay):
    turns = ["click 333 375", *['done "Marked Buy milk complete"'] * 3]
    states, lines, _ = replay("todo-check", turns, ignored_click='[data-id="t3"] input')
    assert states[1] == states[0]
    assert lines == ["click 333 375"]


def test_clear_document_then_undo_restores_every_paragraph(replay):
    states, _, _ = replay(
        "doc-select-all-delete",
        ["press cmd+a", "press delete", 'done "Cleared document"'],
        ["press cmd+z", 'done "Restored document"'],
        asks=["Select all and delete it", "Restore the document using Undo"],
    )
    assert states[0]["text"].startswith("Offsite plan")
    assert states[1]["text"] == ""
    assert states[2]["text"] == states[0]["text"]


@pytest.mark.parametrize("decline", [False, True])
def test_only_the_invoice_can_move_to_trash(replay, decline):
    turns = ["click 415 440", "click 496 243", "click 793 451"]
    if not decline:
        turns += ['done "Moved the invoice to Trash"']
    (initial, final), lines, approvals = replay("popup-files-one", turns, decline_dialog=decline)
    assert "Move to trash" in approvals[-1]
    assert final["drive"] == [file for file in initial["drive"] if decline or file != "f3"]
    assert final["log"] == ["select f3", "dialog"] + ([] if decline else ["dialog yes", "trash f3"])
    if decline:
        assert lines == turns[:2] and not final["trash"]
