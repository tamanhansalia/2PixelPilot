"""Two avatars in Chrome, a native profile menu and synthetic client acknowledgements."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from pixelpilot import chrome_profiles, instant
from pixelpilot.audio.hands_free import joined, unfinished
from pixelpilot.live.agent import LiveAgent
from pixelpilot.live.base import LiveEvent
from pixelpilot.live.fake import FakeLiveBackend
from pixelpilot.live.resolve import Resolver, match_ax
from test_instant import NoNetwork, ack, client, page_moved, send
from test_scroll_context import STATE, session
from brain_host import as_brain_host


@pytest.fixture(autouse=True)
def mac(monkeypatch):
    as_brain_host(monkeypatch, "macos")


CHROME = "Google Chrome"
MENU = "press cmd+shift+m"
ACCOUNT = dict(role="AXButton", title="Google Account: Work", x=98, y=42, w=18, h=18)
BUTTON = dict(role="AXButton", title="Person 1", x=98, y=4, w=18, h=18, chrome_profile="menu")
PROFILE = dict(role="AXButton", title="Work", x=80, y=54, w=36, h=14, chrome_profile="other")


@pytest.mark.parametrize(
    "words",
    [
        "I want to switch the Chrome profile.",
        "Switch Chrome profiles",
        "switch profiles",
        "No, I said switch the Chrome profile, not my Google account.",
        "I want to switch the Chrome pro, I want to switch the Chrome profile.",
        "please open the Google Chrome profile menu",
        "change my browser profile",
        "Switch to another Chrome profile",
        "switch the Chrome pro, I want to switch the Chrome profile",
    ],
)
def test_menu_only_in_chrome(words):
    for platform, key in [("macos", MENU), ("windows", "press control+shift+m"), ("linux", "press control+shift+m")]:
        intent = instant.match(words, app=CHROME, platform=platform)
        assert intent and intent.kind == "chrome_profile" and not intent.text
        assert instant.plan(intent, 128, 96) == [key]
    for app in ["Safari", None, "Chrome Remote Desktop"]:
        assert instant.match(words, app=app) is None


@pytest.mark.parametrize(
    "words",
    [
        "Switch my Google account",
        "Don't change Chrome profile",
        "switch the chrome pro",
        "switch Chrome profiles and open Gmail",
        'type "switch Chrome profiles"',
    ],
)
def test_unrelated_commands_do_not_switch_profiles(words):
    intent = instant.match(words, app=CHROME)
    assert not intent or intent.kind != "chrome_profile"


def test_a_google_account_has_no_match_for_a_chrome_profile():
    assert match_ax("Google Chrome profile button", [ACCOUNT]) is None
    assert match_ax("Google Account", [ACCOUNT])[0] == ACCOUNT


def test_hands_free_waits_for_the_rest_of_a_chrome_profile_request():
    before = "I want to switch the Chrome pro"
    assert unfinished(before)
    for rest in ["I want to switch the Chrome profile", "file"]:
        words = joined(before, rest)
        assert not unfinished(words)
        assert instant.match(words, app=CHROME).kind == "chrome_profile"


def setup(rows=None, hit=PROFILE, before=None, button_hit=BUTTON):
    s = session()
    s.local = False
    s.platform = "macos"
    s.state.update(frontmost_app=CHROME, frontmost_bundle="com.google.Chrome")
    s.capabilities = {"ax.query", "ax.at"}
    posted = []

    def visible(*, chrome_profiles=False):
        if not chrome_profiles:
            return [ACCOUNT]
        if posted:
            return [ACCOUNT, PROFILE] if rows is None else rows
        return [ACCOUNT] if before is None else before

    s.ax_query = AsyncMock(side_effect=visible)

    async def ax_at(x, y):
        return dict(app=CHROME, at=[x, y], frame=[128, 96], elements=[button_hit if y == 13 else hit])

    s.ax_at = ax_at

    async def request(key, kind, timeout, **data):
        if kind == "confirm.request":
            return True
        assert kind == "computer.commands"
        posted.extend(c["line"] for c in data["cmds"])
        return dict(ok=True, at=1.0)

    s.request = request
    backend = FakeLiveBackend()
    backend.name = "gemini-live:test"
    s.live = LiveAgent(s, backend, Resolver(s.ax_query, None, s.ring.newest), None)
    return s, posted


async def heard(agent, words):
    await agent._on_event(LiveEvent("activity", active=True))
    await agent._on_event(LiveEvent("transcript_in", text=words, final=True))


def test_native_queries_and_clicks_round_trip_over_the_client_protocol(monkeypatch):
    offline = NoNetwork(monkeypatch)

    async def run():
        async with client("drive", decider="local") as (ws, s):
            s.capabilities.update({"ax.query", "ax.at"})
            await send(ws, "client.state", **(STATE | dict(frontmost_app=CHROME, frontmost_bundle="com.google.Chrome")))
            await send(ws, "input.text.append", text="Switch my Chrome profile to Work")
            points = [[107, 13], [98, 61]]
            for i, row in enumerate((BUTTON, PROFILE)):
                listed = checked = False
                async with asyncio.timeout(5):
                    while True:
                        event = json.loads(await ws.recv())
                        data = event["data"]
                        if event["type"] == "ax.query":
                            reply = dict(query_id=data["query_id"], frame=[128, 96], app=CHROME, elements=[row])
                            if "at" in data:
                                assert data["at"] == points[i]
                                reply["at"] = data["at"]
                                checked = True
                            else:
                                assert data.get("chrome_profiles") is True
                                listed = True
                            await send(ws, "ax.result", **reply)
                        elif event["type"] == "confirm.request":
                            await send(ws, "confirm.reply", confirm_id=data["confirm_id"], approved=True)
                        elif event["type"] == "error":
                            pytest.fail(str(data))
                        elif event["type"] == "computer.commands":
                            assert listed and checked
                            (cmd,) = data["cmds"]
                            assert cmd["line"] == "click %d %d" % tuple(points[i])
                            await ack(ws, cmd)
                            await page_moved(ws, s, "blue" if i == 0 else "green")
                            break
            await s.job
            assert not s.stopped

    asyncio.run(run())
    assert not offline.calls


def test_unnamed_profile_asks_once_and_uses_only_the_users_reply():
    async def run():
        s, posted = setup()
        a = s.live
        wrong = await a.tool_find("Google Account")
        await heard(a, "I want to switch the Chrome profile")
        for lines in [[f"click @{wrong['ref']}", 'click @"Work"'], ['click @"Google Account"'], [MENU]]:
            await a.tool_act(lines)
        await a.tool_task("delegate", "Click Google Account")
        assert posted == [MENU]
        assert any(c.kwargs.get("text") == chrome_profiles.ASK for c in s.emit.await_args_list)
        await heard(a, "Work, please.")
        await a.tool_act(['click @"Google Account"'])
        await a.tool_act(['click @"Work"'])
        assert posted == [MENU, "click 98 61"]

    asyncio.run(run())


@pytest.mark.parametrize("case", ["toolbar", "already open", "duplicate toolbar", "stale toolbar", "closed"])
def test_native_chrome_toolbar_and_menu(case):
    async def run():
        before = [BUTTON, ACCOUNT]
        if case == "already open":
            before.append(PROFILE)
        if case == "duplicate toolbar":
            before.append(dict(BUTTON, x=62))
        s, posted = setup(before=before, button_hit=ACCOUNT if case == "stale toolbar" else BUTTON, rows=[ACCOUNT])
        if case == "closed":
            await heard(s.live, "switch Chrome profiles")
            await s.live.tool_act([MENU])
            await heard(s.live, "Work")
        else:
            s.ax_query.side_effect = lambda **kwargs: [ACCOUNT, PROFILE] if posted else before
            await heard(s.live, "switch Chrome profile to Work")
        await s.live.tool_act(['click @"Google Account"'])
        expected = {
            "toolbar": ["click 107 13", "click 98 61"],
            "already open": ["click 98 61"],
            "closed": ["click 107 13"],
        }
        assert posted == expected.get(case, [])

    asyncio.run(run())


@pytest.mark.parametrize("via", ["live", "typed", "delegate", "typed answer", "late"])
def test_named_switch_uses_only_a_verified_menu_item(via):
    async def run():
        s, posted = setup()
        title = "Switch my Chrome profile to Work"
        if via.startswith("typed"):
            if via == "typed answer":
                await s.start("switch Chrome profiles", user=True)
                await s.job
                title = "Work"
            await s.start(title, user=True)
            await s.job
        elif via == "late":
            await s.live._on_event(LiveEvent("activity", active=True))
            await s.live._on_event(LiveEvent("transcript_in", text="Switch my Chrome pro"))
            task = asyncio.create_task(s.live.tool_act(['click @"Google Account"']))
            await asyncio.sleep(0.01)
            assert not posted
            await s.live._on_event(LiveEvent("transcript_in", text=title, final=True))
            await task
        else:
            await heard(s.live, title)
            if via == "delegate":
                await s.live.tool_task("delegate", "Switch Google account")
            else:
                await s.live.tool_act(['click @"Google Account"'])
        assert posted == [MENU, "click 98 61"]

    asyncio.run(run())


@pytest.mark.parametrize("case", ["missing", "duplicate", "changed", "unmarked", "background", "stop", "disabled"])
def test_unverified_or_stale_targets_receive_no_click(case):
    async def run():
        rows = [ACCOUNT, PROFILE]
        if case == "missing":
            rows = []
        if case == "duplicate":
            rows.append(dict(PROFILE, y=72))
        if case == "unmarked":
            rows = [dict(PROFILE, chrome_profile=False)]
        if case == "disabled":
            rows = [dict(PROFILE, enabled=False)]
        s, posted = setup(rows=rows, hit=dict(PROFILE, chrome_profile=False) if case == "changed" else PROFILE)
        if case in ("background", "stop"):

            async def changed(**kwargs):
                if not posted:
                    return [ACCOUNT]
                if case == "background":
                    s.state.update(frontmost_app="Mail")
                else:
                    s.live.closed = True
                return rows

            s.ax_query = changed
        await heard(s.live, "switch to the Work Chrome profile")
        await s.live.tool_act(['click @"Google Account"'])
        assert posted == [MENU]

    asyncio.run(run())


def test_reworded_retry_does_not_click_the_same_target_again():
    async def run():
        s, posted = setup([ACCOUNT], hit=ACCOUNT)
        await heard(s.live, "Open my Google account")
        await s.live.tool_act(['click @"Google account"'])
        await s.live.tool_act(['click @"Google Account button"'])
        assert posted == ["click 107 51"]
        await heard(s.live, "Again")
        await s.live.tool_act(['click @"Google account"'])
        assert posted == ["click 107 51", "click 107 51"]

    asyncio.run(run())


def test_incomplete_request_never_picks_the_account(monkeypatch):
    async def run():
        monkeypatch.setattr("pixelpilot.live.agent.SAID_WAIT_S", 0.01)
        s, posted = setup(before=[ACCOUNT, BUTTON])
        a = s.live
        await a._on_event(LiveEvent("transcript_in", text="switch the Chrome pro"))
        assert not (await a.tool_task("delegate", "Open Google Account"))["ok"]
        assert not (await a.tool_act('click @"Google Account"'))["ok"]
        await a._on_event(LiveEvent("transcript_in", text="switch the Chrome pro", final=True))
        assert not (await a.tool_find("Google Account"))["found"]
        assert not (await a.tool_act('click @"Google Account"'))["ok"]
        assert not posted
        await heard(a, "I want to switch the Chrome profile")
        await a.tool_act('click @"Google Account"')
        assert posted == ["click 107 13"]

    asyncio.run(run())
