"""Multi-turn mail and list workflows. Only fake screens and a test WebSocket."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from pixelpilot.commands import parse_line
from pixelpilot.providers.fake import FakeProvider
from pixelpilot.server.progress import Progress, TTL_S
from pixelpilot.server.session import Session
from test_chatgpt_provider import MSGS, note, run_memory
from test_instant import ack, client, page_moved, send
from test_scroll_context import STATE, event, session


@pytest.mark.parametrize("keep_turn", [True, False])
def test_one_tool_batch_does_not_wait_for_any_trailing_model_text(keep_turn):
    async def turn(t):
        await t.from_codex.put(
            {
                "id": 88,
                **note(
                    "item/tool/call",
                    callId="c",
                    tool="pixelpilot_commands",
                    arguments={"lines": ["click 55 10", 'type "NSE"', "press return"]},
                ),
            }
        )
        # No end-of-turn event, as in a stalled connection after the tool call.

    async def consume(p):
        p.single_batch = True
        p.keep_turn = keep_turn
        async with asyncio.timeout(2):
            lines = [c async for c in p.stream(MSGS)]
            await asyncio.sleep(0.02)
        return lines

    lines, transport = run_memory(turn, consume)
    assert lines == ["click 55 10\n", 'type "NSE"\n', "press return\n"]
    # The turn stays open for the task's next step (its call unanswered), or,
    # with a turn per step, the unused rest of it is stopped.
    assert sum(m.get("method") == "turn/interrupt" for m in transport.sent) == (0 if keep_turn else 1)
    assert sum(m.get("id") == 88 for m in transport.sent) == (0 if keep_turn else 1)


def test_unconfirmed_search_records_delivery_only_and_ignores_screen_and_typed_text():
    async def run():
        s = session()
        w = Progress(s, "Search N S E.")
        assert "as NSE" in w.hint
        w.delivered(parse_line('type "other-private-value"'), s.ring.newest())
        w.blocked = "Return"
        s.recent_work.finish(s, w, "stopped")
        follow = Progress(s, "Now select all and delete it")
        assert "search unfinished" in follow.hint and "Return was NOT approved" in follow.hint
        assert "Delivered in order: type." in follow.hint
        assert follow.bulk and "other-private-value" not in follow.hint
        assert "as NSE" not in Progress(s, 'Search "N S E"').hint
        assert "as NSC" in Progress(s, "Please find N S C").hint
        assert "as NSE" not in Progress(s, "Please find N S C").hint

    asyncio.run(run())


@pytest.mark.parametrize("boundary", ["stop", "app", "memory", "capture", "clear", "time", "mode", "display"])
def test_work_is_scoped_to_the_current_app_and_session(boundary):
    async def run():
        s = session()
        work = Progress(s, "Find annual statements")
        s.recent_work.finish(s, work, "done")
        assert "search reported complete" in Progress(s, "Archive them").hint
        if boundary == "stop":
            await s.stop()
        elif boundary == "app":
            await event(s, "client.state", frontmost_app="Mail")
            await event(s, "client.state", **STATE)
        elif boundary == "memory":
            await event(s, "memory.set", text="", enabled=False)
            await event(s, "memory.set", text="Fixture")
        elif boundary == "capture":
            await event(s, "client.state", **STATE, frames_held="secure input")
            await event(s, "client.state", **STATE)
        elif boundary == "clear":
            await s.start("forget this page", user=True)
        elif boundary == "time":
            at, kind, item = s.recent_work.rows.pop()
            s.recent_work.rows.append((at - TTL_S, kind, item))
        elif boundary == "mode":
            await s.call("set_mode", mode="dry-run")
        else:
            await event(s, "media.frame.meta", seq=1, display=21)
        assert "search reported complete" not in Progress(s, "Archive them").hint
        assert not s.recent_work.rows

    asyncio.run(run())


def test_only_an_implicit_navigation_delay_can_be_replaced_by_a_new_view():
    s = session()
    frame = s.ring.newest()
    for title, shorten in [("Open webmail", True), ("Open webmail and wait ten seconds", False)]:
        w = Progress(s, title)
        assert w.before(parse_line("wait 10000"), frame) is None
        w.delivered(parse_line('open "https://mail.example"'), frame)
        assert w.before(parse_line("wait 500"), frame) is None
        assert bool(w.before(parse_line("wait 10000"), frame)) == shorten
        assert w.before(parse_line("wait 10000"), frame) is None


@pytest.mark.parametrize("mode", ["background", "drive"])
@pytest.mark.parametrize("reply", ["yes", "no", "expire", "switch", "changed"])
def test_filtered_selection_and_bulk_action_require_distinct_views_and_approvals(monkeypatch, mode, reply):
    # Deliberately bad planner: click an obsolete button and claim success
    # before seeing the selection. Only the fresh location can reach the client.
    planner = FakeProvider(
        script=[
            'click 22 10\ntype "NSE"\npress return\n',
            'done "Two matches"\n',
            'click 15 25\nclick 44 20\ndone "premature"\n',
            "click 67 25\n",
            'done "Moved two selected conversations to Trash"\n',
            'say "I could not check the selection. Should I go on?"\n',
        ],
        chunk=500,
    )
    planner.name = "chatgpt:test"
    planner.close_after_done = True
    monkeypatch.setattr(Session, "warm_provider", AsyncMock())
    monkeypatch.setattr(Session, "planner", lambda *args: planner)

    async def run():
        async with client(mode, provider="chatgpt:test", decider="local") as (ws, s):
            await send(ws, "memory.set", text="enabled")
            await send(ws, "client.state", **STATE)
            await page_moved(ws, s, "gray")
            posted, asks = [], []
            for i, title in enumerate(("Search N S E.", "Select all and delete it.")):
                await send(ws, "input.text.append", text=title)
                async with asyncio.timeout(12):
                    while True:
                        ev = json.loads(await ws.recv())
                        kind, d = ev["type"], ev["data"]
                        if kind == "confirm.request":
                            asks.append(d)
                            assert d["countdown_s"] == 60
                            last = i and "click 15 25" in posted
                            if last and reply == "switch":
                                await send(ws, "client.state", frontmost_app="Other")
                            if last and reply == "changed":
                                await page_moved(ws, s, "orange")
                            await send(
                                ws,
                                "confirm.reply",
                                confirm_id=d["confirm_id"],
                                approved=not last or reply in ("yes", "switch", "changed"),
                                timed_out=bool(last and reply == "expire"),
                            )
                        elif kind == "computer.commands":
                            for c in d["cmds"]:
                                line = c["line"]
                                assert "44 20" not in line and "premature" not in line
                                if i and line.startswith("click"):
                                    assert c.get("confirmed") and asks[-1]["cmd_id"] == c["cmd_id"]
                                posted.append(line)
                                await ack(ws, c)
                                color = {"press return": "blue", "click 15 25": "green", "click 67 25": "purple"}.get(
                                    line
                                )
                                if color:
                                    await page_moved(ws, s, color)
                        elif kind == "task.updated" and d.get("title") == title and d["state"] in ("done", "stopped"):
                            # "changed": the step did not run, and a planner
                            # that claims it did is not believed.
                            asked = reply == "changed" and i
                            assert d["state"] == ("done" if not i or reply == "yes" or asked else "stopped")
                            if asked:
                                assert "could not check" in " ".join(d["notes"])
                            await s.job
                            break
            assert posted.count("click 15 25") == 1
            assert posted.count("click 67 25") == (1 if reply == "yes" else 0)
            assert "Delivered in order: click, type, Return" in planner.calls[2]["messages"][-1].content
            assert "as NSE" in planner.calls[0]["messages"][-1].content

    asyncio.run(run())


def test_slow_fast_planner_can_retry_only_an_empty_response():
    from pixelpilot.providers.base import PlanningTimeout, blip_delay

    async def turn(t):
        pass

    async def consume(p):
        p.single_batch = True
        p.speed = "fast"
        p.turn_timeout_s = 0.05
        with pytest.raises(PlanningTimeout) as caught:
            async for line in p.stream(MSGS):
                pytest.fail(f"unexpected input: {line}")
        assert blip_delay(caught.value) is not None
        await asyncio.sleep(0.02)

    _, transport = run_memory(turn, consume)
    assert sum(m.get("method") == "turn/interrupt" for m in transport.sent) == 1


def test_unchanged_interrupted_search_blocks_input_before_the_gate():
    async def run():
        s = session()
        work = Progress(s, "Search N S E")
        frame = s.ring.newest()
        work.delivered(parse_line('type "NSE"'), frame)
        work.blocked = "Return"
        s.recent_work.finish(s, work, "stopped")
        follow = Progress(s, "select all and delete it")
        for line in ["click 10 12", "press cmd+a", "press delete", 'done "deleted"']:
            assert "interrupted search" in follow.before(parse_line(line), frame)
        assert follow.before(parse_line('say "Please finish the search first"'), frame) is None

    asyncio.run(run())


def test_bulk_approval_does_not_survive_switching_away_and_back():
    async def run():
        s = session()
        work = Progress(s, "Delete all selected items")
        assert work.current(s)
        await event(s, "client.state", frontmost_app="Mail")
        await event(s, "client.state", **STATE)
        assert not work.current(s)

    asyncio.run(run())


def test_no_wait_for_an_old_reaction_after_a_verification_only_turn():
    from test_takeover_recovery import make

    async def run():
        brain, _, _ = make("", verify_done=True, dry_run=False, early_done_threshold=None)
        brain.provider = FakeProvider(script=["click 6 5\n", 'done "complete"\n'])
        from pixelpilot.brain.settle import StepWait

        waiter = AsyncMock()
        waiter.wait.return_value = StepWait(0.01, "settled", brain.ring.newest())
        brain._act_or_wait = lambda: waiter
        brain._verify_done = AsyncMock(return_value=1.0)
        result = await brain.run("Open the result")
        assert result.status == "done"
        assert waiter.wait.await_count == 1
        assert brain._verify_done.await_count == 1

    asyncio.run(run())


def test_different_rows_under_an_identical_toolbar_invalidate_approval():
    from io import BytesIO
    from PIL import Image, ImageDraw
    from pixelpilot.server.dispatch import selection_changed, stale
    from pixelpilot.types import Frame

    def page(fill, rect=(30, 100, 620, 220)):
        im = Image.new("RGB", (640, 480), "white")
        ImageDraw.Draw(im).rectangle(rect, fill=fill)
        buf = BytesIO()
        im.save(buf, "JPEG")
        return Frame(buf.getvalue(), 640, 480, 0.0)

    a, b = page("gray"), page("blue")
    assert not stale(parse_line("click 45 22"), a, b, 4)
    assert selection_changed(a, b)
    assert not selection_changed(a, page("gray"))
    assert selection_changed(page("white"), page("#2767D8", (60, 300, 77, 317)))


def test_a_waiting_request_starts_when_the_task_ends_and_never_cancels_it(monkeypatch):
    from pixelpilot.audio.hands_free import HandsFree

    async def run():
        s = session()
        monkeypatch.setattr(HandsFree, "__init__", lambda self, session: None)
        s.live = live = HandsFree(s)
        live.session = s
        live.waiting = []
        live.runner = None
        s.owner = s.consent = True
        s.mode = "drive"
        s.start = AsyncMock()
        s.job = asyncio.create_task(asyncio.sleep(0.03))
        await live.wait("first")
        await live.wait("second")
        s.start.assert_not_called()
        await s.job
        await live.runner
        assert not s.job.cancelled()
        assert [c.args[0] for c in s.start.await_args_list] == ["first", "second"]
        assert all("run next" not in str(c) for c in s.emit.await_args_list)
        assert not live.waiting

    asyncio.run(run())


def test_a_held_modifier_is_not_the_one_action_of_a_view():
    # Shift going down changes nothing by itself. Counted as the view's one
    # action, the click it was for was refused and Shift-click never selected.
    s = session()
    w = Progress(s, "Select all and delete it")
    f = s.ring.newest()
    hold, click, release = (parse_line(line) for line in ("hold shift", "click 20 30", "release shift"))
    assert w.bulk and w.before(hold, f) is None
    w.delivered(hold, f)
    assert not w.recheck and w.before(click, f) is None
    w.delivered(click, f)
    assert w.recheck
    assert w.before(release, f) is None  # a key is never left down
    assert w.before(parse_line("click 40 30"), f)  # the next change waits for a new view
