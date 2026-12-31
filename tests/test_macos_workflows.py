"""Mac planner regressions. No desktop input, accounts, or model service."""

import asyncio
import json

import pytest

import brain_host
from pixelpilot import instant
from pixelpilot.brain.prompt import system_prompt
from test_bulk_steps import CHROME, drive, picture, planner, show
from pixelpilot.live.agent import LiveAgent
from pixelpilot.live.fake import FakeLiveBackend
from pixelpilot.live.resolve import Resolver
from test_instant import ack, client, frame, send
from test_scroll_context import STATE, session


@pytest.fixture(autouse=True)
def mac_brain(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "macos")


@pytest.mark.parametrize(
    "text",
    [
        "Open settings",
        "Open my profile",
        "Open the sidebar",
        "Open the account menu",
        "Open ChatGPT settings",
        "Open the red folder icon",
        "Open quarterly reviews",
        "Open the projects folder",
        "Right-click that",
        "Click it please!",
        "Type it again",
        "Refresh this message and send it properly",
    ],
)
def test_screen_references_queue_for_the_model(text):
    s = session()
    s.local = False
    s.platform = "macos"
    s.request_pointer = {"x": 30, "y": 40}  # present even if the user doesn't mean the pointer
    assert s.plain_request(text)


@pytest.mark.parametrize(
    "text",
    [
        "open Safari",
        "open Chrome",
        "open Gmail",
        "open System Settings",
        "open ~/Projects",
        "open the Downloads folder",
        "open downloads",
        "open Webstorm application",
        "open example.com",
        "click here",
        "double click",
        "press cmd+,",
        "type hello",
        "type it is ready",
        'type "it again"',
        "refresh this page",
        "scroll down",
    ],
)
def test_explicit_commands_stay_local(text):
    intent = instant.match(text, app="Safari", platform="macos")
    assert intent is not None
    assert not instant.needs_screen(intent, text, ("Safari", "Google Chrome"))


@pytest.mark.parametrize("mode", ["drive", "background"])
@pytest.mark.parametrize("provider", ["chatgpt:test", "ollama:vision"])
def test_menu_requires_another_screen_before_target_and_before_success(monkeypatch, mode, provider):
    p = planner(
        monkeypatch,
        'click 11 84\nclick 15 68\ndone "too early"\n',
        'click 89 37\ndone "unverified"\n',
        'done "Preferences visible"\n',
    )
    p.name = provider
    shots = []
    stream = p.stream

    def collect(*args, **kw):
        shots.append(kw["images"][-1].jpeg)
        return stream(*args, **kw)

    monkeypatch.setattr(p, "stream", collect)
    initial, menu, panel = map(picture, ("white", "lightblue", "purple"))

    async def run():
        async with client(mode, provider=provider, decider="local") as (ws, s):
            s.platform = "macos"
            await send(ws, "client.state", **CHROME)
            await show(ws, s, initial)
            views = {"click 11 84": menu, "click 89 37": panel}
            lines, _, end = await drive(ws, s, "Open settings", views.get)
            assert end["state"] == "done"
            assert lines == ["click 11 84", "click 89 37", 'done "Preferences visible"']

    asyncio.run(run())
    assert shots == [initial, menu, panel]
    assert "Stopped before click" in p.calls[1]["messages"][-1].content


def test_new_app_state_replaces_original_app_and_keeps_private_fields_out(monkeypatch):
    p = planner(monkeypatch, 'open "Safari"\nclick 7 7\n', "click 49 28\n", 'done "Opened"\n')

    async def run():
        async with client("drive", provider="chatgpt:test", decider="local") as (ws, s):
            s.platform = "macos"
            await send(ws, "client.state", **CHROME)
            await show(ws, s, picture("white"))
            changed = dict(STATE, ax_focus={"role": "AXTextField", "title": "secret name"})
            result = {'open "Safari"': (changed, picture("blue")), "click 49 28": picture("purple")}
            lines, _, _ = await drive(ws, s, "Find my bookmarks in Safari", result.get)
            assert "click 7 7" not in lines
            assert "click 49 28" in lines

    asyncio.run(run())
    prompt = p.calls[1]["messages"][-1].content
    assert '"frontmost_app": "Safari"' in prompt and '"frontmost_app": "Google Chrome"' not in prompt
    assert "secret name" not in prompt and prompt.count("Client state (untrusted)") == 1


@pytest.mark.parametrize("reply", ["yes", "no", "expired", "changed", "switched"])
@pytest.mark.parametrize("submit", ["click 105 65", "press cmd+return"])
def test_spoken_edit_then_send_checks_final_draft_and_approval(monkeypatch, reply, submit):
    first = "Draft a reply to Maya saying I'll arrive at 4 pm."
    second = "Refresh this message and send it properly."
    draft = 'type "coming at 4 pm"'
    revised = 'type "Hi Maya, I will arrive at 4 pm. Thank you!"'
    p = planner(
        monkeypatch,
        f"click 40 40\n{draft}\n",
        'done "Draft ready"\n',
        f'click 40 40\npress cmd+a\n{revised}\n{submit}\ndone "stale"\n',
        f'{submit}\ndone "unverified"\n',
        'done "Message sent"\n',
    )

    async def run():
        async with client("drive", provider="chatgpt:test", decider="local", confirm_auto_s=1) as (ws, s):
            s.platform = "macos"
            await send(ws, "memory.set", text="Enabled")
            await send(ws, "client.state", **STATE)
            await show(ws, s, picture("white"))
            lines, _, result = await drive(ws, s, first, {"click 40 40": picture("gray"), draft: picture("blue")}.get)
            assert result["state"] == "done" and lines[:2] == ["click 40 40", draft]
            await send(ws, "input.text.append", text=second, spoken=True)
            sent, approvals, received = [], set(), []
            async with asyncio.timeout(15):
                while True:
                    event = json.loads(await ws.recv())
                    kind, d = event["type"], event["data"]
                    if kind == "confirm.request":
                        final = revised in received
                        if final:
                            assert "auto_s" not in d
                            assert len(p.calls) == 4
                            approvals.add(d["cmd_id"])
                            if reply == "changed":
                                await show(ws, s, picture("orange"))
                            if reply == "switched":
                                await send(ws, "client.state", **CHROME)
                        await send(
                            ws,
                            "confirm.reply",
                            confirm_id=d["confirm_id"],
                            approved=not final or reply not in ("no", "expired"),
                            timed_out=final and reply == "expired",
                        )
                    elif kind == "computer.commands":
                        for c in d["cmds"]:
                            line = c["line"]
                            assert line not in ('done "stale"', 'done "unverified"', "press cmd+r")
                            received.append(line)
                            if line == submit:
                                assert c["cmd_id"] in approvals and c["confirmed"] and reply == "yes"
                                sent.append(line)
                            await ack(ws, c)
                            if not line.startswith("done"):
                                await show(ws, s, picture(["white", "gray", "green", "purple"][len(received) - 1]))
                    elif kind == "task.updated" and d["title"] == second and d["state"] in ("stopped", "done"):
                        await s.job
                        assert received[:3] == ["click 40 40", "press cmd+a", revised]
                        assert len(approvals) == 1
                        assert sent == ([submit] if reply == "yes" else [])
                        assert d["state"] == ("done" if reply == "yes" else "stopped")
                        break

    asyncio.run(run())
    prompt = p.calls[2]["messages"][-1].content
    assert first in prompt and second in prompt and "Draft ready" in prompt
    assert "coming at 4 pm" not in prompt
    assert "Stopped before" in p.calls[3]["messages"][-1].content


def test_workflow_instructions_are_specific_to_the_mac_acting_client():
    prompt = system_prompt(app_client=True, platform="macos")
    assert "visible parent" in prompt and "draft" in prompt and "recipient" in prompt
    for settings in (dict(guide=True), dict(platform="windows"), dict(platform="linux")):
        assert "visible parent" not in system_prompt(app_client=True, **settings)


@pytest.mark.parametrize("queued", [False, True])
def test_frozen_screen_stops_before_the_next_step(monkeypatch, queued):
    p = planner(monkeypatch, "click 20 30\n" + ("click 10 20\n" if queued else ""), 'done "Unverified"\n')

    async def run():
        async with client("drive", provider="chatgpt:test", decider="local") as (ws, s):
            await send(ws, "client.state", **STATE)
            await show(ws, s, picture("white"))
            lines, _, result = await drive(ws, s, "Show my account options", lambda _: None)
            assert lines == ["click 20 30"]
            assert result["state"] == "stopped"
            assert len(p.calls) == 1

    asyncio.run(run())


def test_followup_with_memory_off_sees_only_current_draft(monkeypatch):
    first = "Write a note about a private appointment."
    p = planner(monkeypatch, 'type "test draft"\n', 'done "Note ready"\n', 'say "Which sentence?"\n')

    async def run():
        async with client("drive", provider="chatgpt:test", decider="local") as (ws, s):
            await send(ws, "client.state", **STATE)
            await send(ws, "memory.set", text="Enabled")
            await show(ws, s, picture("white"))
            await drive(ws, s, first, {'type "test draft"': picture("blue")}.get)
            await send(ws, "memory.set", text="", enabled=False)
            await drive(ws, s, "Improve that sentence", lambda _: None)
            assert not s.history

    asyncio.run(run())
    prompt = p.calls[2]["messages"][-1].content
    assert first not in prompt and "Note ready" not in prompt and "Improve that sentence" in prompt


def test_live_uses_current_accessibility_bounds_and_drops_cross_app_targets():
    async def run():
        s = session()
        s.local = False
        item = dict(role="AXButton", title="Preferences", x=12, y=4, w=20, h=16)

        async def elements():
            return [dict(item)]

        agent = LiveAgent(s, FakeLiveBackend(), Resolver(elements, None, s.ring.newest), None)
        ref = (await agent.tool_find("Preferences"))["ref"]
        assert await agent._resolve_line(f"click @{ref}") == ("click 22 12", None)
        # Same menu entry, moved to the opposite side of the screen.
        item["x"] = 90
        s.media(frame(2, color="purple"))
        assert (await agent._resolve_line("click 22 12"))[0] is None
        assert await agent._resolve_line(f"click @{ref}") == ("click 100 12", None)
        s.state = dict(CHROME)
        assert (await agent._resolve_line(f"click @{ref}"))[0] is None

    asyncio.run(run())


@pytest.mark.parametrize("changed", [False, True])
def test_live_approval_is_bound_to_the_screen(changed):
    async def run():
        s = session()
        s.local = False
        backend = FakeLiveBackend()
        backend.name = "gemini-live:test"
        s.live = LiveAgent(s, backend, None, None)
        s.live.said = [(s.clock.now(), "Send the reply to Maya now")]
        asked, posted = [], []

        async def respond(key, kind, timeout, **data):
            if kind == "confirm.request":
                asked.append(data["summary"])
                if changed:
                    s.media(frame(2, color="purple"))
                return True
            assert kind == "computer.commands"
            posted.extend(c["line"] for c in data["cmds"])
            return dict(ok=True, at=1.0)

        s.request = respond
        await s.live_act(["click 12 32"])
        assert len(asked) == 1
        assert posted == ([] if changed else ["click 12 32"])

    asyncio.run(run())
