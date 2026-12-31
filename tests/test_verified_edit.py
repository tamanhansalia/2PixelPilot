"""A field must stay focused across a Select All and the following plain edit."""

import asyncio
import os
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from websockets.asyncio.server import serve

import brain_host
from pixelpilot.config import Config
from pixelpilot.server import Hub
from pixelpilot.server.dispatch import WireSink
from pixelpilot.server.progress import Progress
from test_scroll_context import session
from test_bulk_steps import planner
from ws_test_server import APP_OWNER_TOKEN


@pytest.mark.skipif(os.environ.get("PIXELPILOT_TEST_CHROME") != "1", reason="opt in to disposable headless Chrome")
@pytest.mark.parametrize(
    "calendar,change", [(True, None), (False, None), (False, "focus"), (False, "document"), (False, "query")]
)
def test_edit_after_select_all_in_the_active_field(monkeypatch, tmp_path, calendar, change):
    from scripts.screens.cases import BY_NAME
    from scripts.screens.chrome import Chrome
    from scripts.screens.client import SimClient

    brain_host.as_brain_host(monkeypatch, "macos")
    case = BY_NAME["calendar-draft-correct-discard" if calendar else "youtube-refine-and-play"]
    # Keep these lines in batches. A fresh planning turn after each shortcut
    # would hide the unknown-focus reports seen in real planner sessions.
    turns = (
        [
            "click 1180 145\n",
            'type "Design review"\npress tab\ntype "10:00 AM"\n',
            'done "Draft ready"\n',
            'press cmd+a\ntype "11:00 AM"\n',
            'click 576 387\npress cmd+a\ntype "Product review"\n',
            'done "Corrected"\n',
            "click 829 582\n",
            "click 814 443\n",
            'done "Discarded"\n',
        ]
        if calendar
        else [
            'click 617 132\ntype "bird migration"\npress return\n',
            'done "Found birds"\n',
            'click 617 132\npress cmd+a\ntype "arctic tern migration"\n',
            "press return\n",
            'done "Found terns"\n',
        ]
    )
    p = planner(monkeypatch, *turns)
    cfg = Config(provider=p.name, decider="local", runs_dir=str(tmp_path / "runs"), data_dir=str(tmp_path / "data"))
    hub = Hub(cfg, owner_token=APP_OWNER_TOKEN)

    async def run():
        chrome = Chrome()
        try:
            await chrome.start()
            base = Path(__file__).resolve().parents[1] / "scripts" / "screens" / "pages"
            await chrome.goto(f"{base.as_uri()}/{case.page}")
            if case.setup:
                await chrome.js(case.setup)
            async with serve(hub.websocket, "127.0.0.1", 0, max_size=16 << 20, origins=[None]) as server:
                client = SimClient(chrome, server.sockets[0].getsockname()[1], APP_OWNER_TOKEN)
                try:
                    run_line = client.run_line

                    async def changed(line):
                        result = await run_line(line)
                        if line == "press cmd+a":
                            if change == "focus":
                                await chrome.js("document.activeElement.blur()")
                            elif change == "document":
                                await chrome.js("document.getElementById('urltext').innerText='a different tab'")
                        if change == "query" and line == 'type "arctic tern migration"':
                            await chrome.js("document.activeElement.value='changed while thinking'")
                        return result

                    client.run_line = changed
                    await client.connect(memory=False)
                    prompts = []
                    for i, text in enumerate(case.asks[: 3 if calendar else 2]):
                        result = await client.ask(text, timeout=16)
                        asks = [ev["summary"] for ev in client.events if ev["kind"] == "confirm"]
                        print(text, result.get("state"), asks, flush=True)
                        if i == 1 and change:
                            lines = [ev["line"] for ev in client.events if ev["kind"] == "command"]
                            assert "press cmd+a" in lines and "press return" not in lines
                            assert ('type "arctic tern migration"' in lines) == (change == "query")
                            assert result.get("state") == "stopped"
                            return
                        assert result.get("state") == "done", client.events
                        page = await chrome.state()
                        check = case.checkpoints[i] if i < len(case.checkpoints) else case.check
                        assert check(page), page
                        prompts.append(asks)
                    assert not prompts[1]  # a search Return needs matching field and contents
                    if calendar:
                        assert (
                            len(prompts[0]) == 1 and "Design review" in prompts[0][0]
                        )  # first entry lacks target proof
                        assert any("Discard" in ask for ask in prompts[2])
                        assert not any("selected rows" in ask for ask in prompts[2])
                finally:
                    await client.close()
        finally:
            await chrome.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    "change",
    [
        {"focused": False},
        {"role": "AXSecureTextField"},
        {"title": "Account secret"},
        {"title": "Search password"},
        {"title": "Search or send"},
        {"layer": "sheet"},
        {"dialog": "Confirm purchase"},
        {"title": "Unrelated"},
    ],
)
def test_only_one_current_named_field_may_resume_the_edit(change):
    s = session()
    s.local = False  # queries only run for a connected app
    s.capabilities |= {"ax.surface", "ax.query"}
    sink = WireSink(s)
    sink.work = Progress(s, "Change that search to arctic tern migration")
    field = dict(role="AXTextField", title="Search", focused=True, x=1, y=2, w=10, h=11, value="bird migration")
    s.focused_view = AsyncMock(return_value=("fade", [field]))
    view = asyncio.run(sink.edit_field(s.ring.newest()))
    assert view and "value" not in view[1]
    assert not asyncio.run(sink.edit_field(s.ring.newest(), query="a different query"))
    for elements in ([{**field, **change}], [field, dict(field)], [field, {"role": "AXButton", "dialog": "Allow?"}]):
        s.focused_view.return_value = ("fade", elements)
        assert not asyncio.run(sink.edit_field(s.ring.newest()))


@pytest.mark.parametrize(
    "label,task,text,ok",
    [
        ("Start time", "Draft an event at 10 a.m.", "10:00 AM", True),
        ("Time", "Draft an event at 2:15 PM", "02:15 pm", True),
        ("Time", "Draft an event at 10 AM", "10:00 PM", False),
        ("Start time", "Draft an event at 10 AM or 11 AM", "10:00 AM", False),
        ("End time", "Draft an event at 10 AM", "10:00 AM", False),
        ("Time", "Draft an event at 10 AM", "10:00 AM and more", False),
        ("City", "Set city to Paris", "Paris", True),
        ("City", "Set city to Paris", "Par", False),
        ("Destination", "Set city to Paris", "Paris", False),
    ],
)
def test_tab_requires_the_users_field_and_value(label, task, text, ok):
    from pixelpilot.server.dispatch import _requested_field_value

    assert _requested_field_value(task, label, text) is ok


def test_tab_requires_the_same_empty_field_and_document():
    s = session()
    s.local = False
    s.capabilities |= {"ax.surface", "ax.query"}
    sink = WireSink(s)
    sink.work = Progress(s, "Draft an event for Planning at 10 AM")
    src = dict(role="AXTextField", title="Event title", value="Planning")
    dest = dict(role="AXTextField", title="Start time")
    frame = s.ring.newest()
    s.focused_view = AsyncMock(return_value=("fade", [dict(src, focused=True), dest]))
    assert not asyncio.run(sink.edit_field(frame, query="Wrong title", before_tab=True))
    sink.tab_field = asyncio.run(sink.edit_field(frame, query="Planning", before_tab=True))
    assert sink.tab_field and "Planning" not in str(sink.tab_field)

    def read(surface="fade", first=src, second=dest, extra=()):
        s.focused_view.return_value = (surface, [first, dict(second, focused=True), *extra])
        return asyncio.run(sink.edit_field(frame, tab_text="10:00 AM"))

    assert read()
    assert not read(surface="babe")
    assert not read(first=dict(src, title="Other form"))
    assert not read(second=dict(dest, title="End time"))
    assert not read(second=dict(dest, value="11:00 AM"))
    assert not read(second=dict(dest, role="AXSecureTextField"))
    assert not read(extra=[dest])
    assert not read(extra=[{"role": "AXButton", "dialog": "Confirm order"}])
