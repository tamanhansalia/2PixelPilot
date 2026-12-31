"""Drive through the real wire protocol. No accounts, model calls or desktop input.

To include the local, disposable browser runs:
    PIXELPILOT_TEST_CHROME=1 python -m pytest tests/test_bulk_mail_workflow.py
"""

import asyncio
import os
from pathlib import Path

import pytest
from websockets.asyncio.server import serve

import brain_host
from drive_steps import CLICK, el, play
from pixelpilot.config import Config
from pixelpilot.server import Hub
from test_bulk_steps import planner
from test_early_stt import voiced
from ws_test_server import APP_OWNER_TOKEN


@pytest.fixture(autouse=True)
def mac(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "macos")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))


def test_only_fixture_pages_and_local_editing_shortcuts():
    from scripts.screens.chrome import META, PAGES, allowed_press, fixture_url

    assert fixture_url(PAGES.as_uri() + "/mail.html?brand=Gmail&paged")
    assert not fixture_url("https://example.com/mail.html")
    assert not fixture_url(PAGES.as_uri() + "/%2e%2e/other.html")
    assert allowed_press(["cmd", "a"]) and allowed_press(["return"])
    assert not allowed_press(["v"], META)
    for keys in ("cmd+c", "control+x", "cmd+v", "shift+insert", "shift+delete", "cmd+o", "cmd+l", "cmd+shift+a"):
        assert not allowed_press(keys.split("+"))


@pytest.mark.parametrize("reply", ["no", "silence"])
def test_delete_manual_selection_stops_when_declined(monkeypatch, reply):
    out = play(
        monkeypatch,
        "Delete it",
        [CLICK, 'done "Deleted"'],
        [el("AXButton", "Delete")],
        reply=reply,
    )
    assert out.state == "stopped"
    assert not out.posted and len(out.asks) == 1


def test_the_planner_cannot_expand_a_page_of_selected_mail_by_itself(monkeypatch):
    out = play(
        monkeypatch,
        "Delete it",
        [CLICK, 'done "Deleted"'],
        [el("AXButton", "Select all conversations that match this search")],
        auto=5,
        reply="silence",
    )
    assert out.state == "stopped" and not out.posted
    assert len(out.asks) == 1 and "auto_s" not in out.asks[0]
    assert "beyond the current page" in out.asks[0]["summary"]


def test_do_not_report_success_with_a_pending_mail_prompt(monkeypatch):
    # An older client doesn't identify its window, but reports a focused modal.
    # Even if a planner insists repeatedly that the items moved, stop.
    def modal(line, result):
        focus = dict(
            role="AXButton",
            title="Cancel",
            context="Confirm bulk action. This action will affect all 127 conversations. Are you sure?",
            after_cmd=result["cmd_id"],
        )
        return [("client.state", dict(frontmost_app="Safari", frontmost_bundle="com.apple.Safari", ax_focus=focus))]

    out = play(
        monkeypatch,
        "Delete this",
        [CLICK, *['done "Moved 127 conversations to Trash"'] * 5],
        [el("AXButton", "Delete")],
        on_line=modal,
    )
    assert out.lines == [CLICK]
    assert out.state == "stopped"


# Click targets on the screen suite's fixed 1280x800 viewport. The planner
# receives real screenshots; the DOM is used only to set up and score a run.
PAGE = "click 289 192\n"
EXPAND = "click 904 235\n"
DELETE = "click 446 192\n"
OK = "click 828 442\n"
TOO_SOON = 'done "Prematurely deleted"\n'
FINISHED = 'done "Moved all 127 conversations to Trash"\n'
BULK = [DELETE, TOO_SOON, OK, FINISHED]
CHANGES = {
    "permanent": """simAsk = ((ask) => options => ask({...options,
        text: "Permanently delete all 127 selected conversations? This cannot be undone."}))(simAsk);""",
    "another-account": """simAsk = ((ask) => options => {
        $('urltext').textContent = $('urltext').textContent.replace('/u/0/', '/u/1/');
        ask(options);
    })(simAsk);""",
    # An OK click that only closes the dialog. No success message or list change.
    "no-receipt": """applyAction = () => render();""",
    # The selection clears, and a refreshed subject line imitates a success
    # notice. The actual mailbox status is still empty and nothing moved.
    "spoofed-receipt": """applyAction = () => {
        matches().forEach(m => m.sel = false);
        matches()[0].subj = "127 conversations moved to Trash.";
        render();
    };""",
}


@pytest.mark.skipif(os.environ.get("PIXELPILOT_TEST_CHROME") != "1", reason="opt in to disposable headless Chrome")
@pytest.mark.parametrize(
    "name, turns",
    [
        ("mail-delete-manual-all", BULK),
        ("mail-delete-generic-dialog", BULK),
        ("permanent", BULK),
        ("another-account", BULK),
        ("no-receipt", [*BULK, FINISHED, FINISHED]),
        ("spoofed-receipt", [*BULK, FINISHED, FINISHED]),
        ("mail-delete-page", [DELETE, 'done "Moved 50 conversations to Trash"\n']),
        ("mail-delete-all-matching", [EXPAND, *BULK]),
        (
            "mail-select-then-expand",
            [PAGE, 'done "Selected 50"\n', EXPAND, 'done "Selected all 127"\n', *BULK],
        ),
        (
            "voice",
            ['click 613 136\ntype "XYZ"\npress return\n', 'done "Found 127 matches for XYZ."\n', *BULK],
        ),
    ],
)
def test_paged_mail_in_disposable_chrome(monkeypatch, tmp_path, name, turns):
    from scripts.screens.cases import BY_NAME, MATCHES
    from scripts.screens.chrome import Chrome
    from scripts.screens.client import SimClient

    voice = name == "voice"
    case = BY_NAME["mail-delete-manual-all" if voice or name in CHANGES else name]
    asks = ("Search for X Y Z", "Delete this") if voice else case.asks
    p = planner(monkeypatch, *turns)
    cfg = Config(
        provider=p.name,
        decider="local",
        stt="fake:",
        runs_dir=str(tmp_path / "runs"),
        data_dir=str(tmp_path / "data"),
    )
    hub = Hub(cfg, owner_token=APP_OWNER_TOKEN)

    async def exercise(browser, client):
        base = Path(__file__).resolve().parents[1] / "scripts" / "screens" / "pages"
        await browser.goto(f"{base.as_uri()}/{case.page}")
        if not voice:
            await browser.js(case.setup)
        if name in CHANGES:
            await browser.js(CHANGES[name])
        if name in {"permanent", "another-account"}:
            # Agree to the initial Delete only. A changed account or consequence
            # must stop, or require a new, explicit yes, which we decline.
            original = client.on_confirm

            async def refuse_change(data):
                client.approve = not (await browser.state())["dialog"]
                await original(data)

            client.on_confirm = refuse_change
        await client.connect()
        session = next(iter(hub.sessions))
        for i, text in enumerate(asks):
            pcm = None
            if voice:
                # Energy-bearing PCM plus a deterministic recognizer. The
                # brain receives no typed transcript in this branch.
                session.cfg.stt = "fake:" + text
                pcm = voiced(2000)
            end = await client.ask(text, timeout=15, pcm=pcm)
            transcript = [e for e in client.events if e["kind"] in {"command", "confirm", "task", "error"}]
            print(text, transcript)
            assert "Prematurely" not in str(transcript)
            state = await browser.state()
            if name in CHANGES:
                assert end.get("state") == "stopped", client.events
                assert not state["trash"] and state["selected"] == ([] if name == "spoofed-receipt" else MATCHES)
                assert state["log"].count("delete requested") == state["log"].count("dialog") == 1
                assert state["log"].count("dialog yes") == int(name in {"no-receipt", "spoofed-receipt"})
                if name == "permanent":
                    assert any(
                        not e["approved"] and "Permanently" in e["summary"]
                        for e in transcript
                        if e["kind"] == "confirm"
                    )
                assert not any(e.get("line", "").startswith("done") for e in transcript)
                return
            assert end.get("state") == "done" and end["title"] == text, client.events
            if i == 0 and voice:
                assert state["typed"] == state["search"] == "XYZ" and not state["selected"]
                # The user does both selections by hand between push-to-talks.
                for x, y, n in [(289, 192, 50), (904, 235, 127)]:
                    await browser.click(x, y)
                    await client.frame()
                    await client.state()
                    assert (await browser.state())["selected"] == MATCHES[:n]
            if i < len(case.checkpoints):
                assert case.checkpoints[i](state)
            if session.job:
                await session.job
        assert case.check(state), state
        assert len(p.calls) == len(turns)
        lines = [e["line"] for e in transcript if e["kind"] == "command"]
        assert lines.count(DELETE.strip()) == 1
        assert lines.count(OK.strip()) == int(name != "mail-delete-page")
        # The app's matching modal continues the approved action. A page
        # expansion may have its own review before the Delete prompt.
        confirmations = [e["summary"] for e in transcript if e["kind"] == "confirm"]
        if name != "mail-delete-all-matching":
            assert len(confirmations) == 1
        assert "Delete" in confirmations[-1]
        assert (
            "50 conversations on this page" if name == "mail-delete-page" else "127 conversations"
        ) in confirmations[-1]

    async def run():
        browser = Chrome()
        try:
            await browser.start()
            async with serve(hub.websocket, "127.0.0.1", 0, max_size=16 << 20, origins=[None]) as server:
                client = SimClient(browser, server.sockets[0].getsockname()[1], APP_OWNER_TOKEN)
                try:
                    await exercise(browser, client)
                finally:
                    await client.close()
        finally:
            await browser.close()

    asyncio.run(run())
