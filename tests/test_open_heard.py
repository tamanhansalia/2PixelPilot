"""`open` with a name as speech recognition wrote it: "Grogboat" for Grok
Bot. The client says which installed apps sound like it; the brain opens the
sure one by its real name, and hands anything else to the model. Fake client
and model only."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from pixelpilot.providers.fake import FakeProvider
from pixelpilot.server.dispatch import near_names, recoverable
from pixelpilot.server.session import Session
from test_instant import NoNetwork, client, page_moved, send, until


async def answer(ws, near=(), sure=False, ok=False, error="open_not_found"):
    c = (await until(ws, "computer.commands"))["cmds"][0]
    r = dict(cmd_id=c["cmd_id"], at=1, ok=ok)
    if not ok:
        r["error"] = error
        if near:
            r["observed"] = dict(near="\n".join(near), near_sure="true" if sure else "false")
    await send(ws, "computer.command.results", results=[r])
    return c["line"]


def with_model(monkeypatch, *script):
    planner = FakeProvider(script=list(script), chunk=500)
    planner.name = "chatgpt:test"
    planner.close_after_done = True
    monkeypatch.setattr(Session, "warm_provider", AsyncMock())
    real = Session.planner
    monkeypatch.setattr(Session, "planner", lambda self, spec: planner if spec == "chatgpt:test" else real(self, spec))
    return planner


@pytest.mark.parametrize("mode", ["drive", "background"])
@pytest.mark.parametrize(
    "said, first, near",
    [
        ("Open Grogboat.", "Grogboat", "Grok Bot"),
        ("Open Grokboat application.", "Grokboat", "Grok Bot"),
        ("I want to open Cloud application.", "Cloud", "Claude"),
        ("Open chat GPT application", "chat GPT", "ChatGPT"),
        ("open chat GPT", "chat GPT", "ChatGPT"),
    ],
)
def test_the_app_that_sounds_like_it_opens_without_a_model(monkeypatch, mode, said, first, near):
    net = NoNetwork(monkeypatch)
    planner = with_model(monkeypatch)

    async def run():
        async with client(mode, provider="chatgpt:test", decider="local") as (ws, s):
            await send(ws, "input.text.append", text=said)
            assert await answer(ws, [near, "Something Else"], sure=True) == f'open "{first}"'
            # The real name goes through the gate and into History.
            assert await answer(ws, ok=True) == f'open "{near}"'
            done = await until(ws, "task.updated", state="done")
            assert near in " ".join(done["notes"])
            await asyncio.wait_for(s.job, 3)
            assert not s.stopped

    asyncio.run(run())
    assert planner.calls == [] and net.calls == []


def test_an_app_that_has_app_in_its_name(monkeypatch):
    planner = with_model(monkeypatch)

    async def run():
        async with client("drive", provider="chatgpt:test", decider="local") as (ws, s):
            await send(ws, "input.text.append", text="Open two pixel app.")
            assert await answer(ws, ["2PixelCanvas", "2PixelApp"]) == 'open "two pixel"'
            assert await answer(ws, ["2PixelApp"], sure=True) == 'open "two pixel app"'
            # Only one more name is tried after it: the sure one.
            assert await answer(ws, ok=True) == 'open "2PixelApp"'
            await asyncio.wait_for(s.job, 3)
            assert not s.stopped

    asyncio.run(run())
    assert planner.calls == []


@pytest.mark.parametrize(
    "said, near, opens",
    [
        ("open GitHub", "GitHub Desktop", "https://github.com"),  # the site is called exactly that
        ("open GitHub application", "GitHub Desktop", "GitHub Desktop"),  # the user said which
        ("open you tube", None, "https://www.youtube.com"),
    ],
)
def test_a_site_of_that_name_unless_the_user_said_app(monkeypatch, said, near, opens):
    planner = with_model(monkeypatch)

    async def run():
        async with client("drive", provider="chatgpt:test", decider="local") as (ws, s):
            await send(ws, "input.text.append", text=said)
            await answer(ws, [near] if near else [], sure=bool(near))
            assert await answer(ws, ok=True) == f'open "{opens}"'
            await asyncio.wait_for(s.job, 3)
            assert not s.stopped

    asyncio.run(run())
    assert planner.calls == []


@pytest.mark.parametrize("mode", ["drive", "background"])
def test_a_name_nothing_answers_goes_to_the_model_with_what_is_known(monkeypatch, mode):
    planner = with_model(monkeypatch, 'open "Photo Booth"\n', 'done "Photo Booth is open"\n')

    async def run():
        async with client(mode, provider="chatgpt:test", decider="local") as (ws, s):
            await send(ws, "input.text.append", text="Open photo.")
            assert await answer(ws, ["Photos", "Photo Booth"]) == 'open "photo"'
            assert await answer(ws, ok=True) == 'open "Photo Booth"'
            await page_moved(ws, s, "green")
            assert await answer(ws, ok=True) == 'done "Photo Booth is open"'
            done = await until(ws, "task.updated", state="done")
            assert done["title"] == "Open photo."
            await asyncio.wait_for(s.job, 3)

    asyncio.run(run())
    prompt = planner.calls[0]["messages"][-1].content
    assert "Open photo." in prompt and "Photos, Photo Booth" in prompt and "misheard" in prompt


def test_the_model_may_try_another_name_in_drive(monkeypatch):
    """A name the model got wrong opened nothing: it reads the near names and goes on."""
    planner = with_model(monkeypatch, 'open "OBS Studios"\n', 'open "OBS"\n', 'done "OBS is open"\n')

    async def run():
        async with client("drive", provider="chatgpt:test", decider="local") as (ws, s):
            await send(ws, "input.text.append", text="Get my recording software ready")
            assert await answer(ws, ["OBS"], sure=True) == 'open "OBS Studios"'
            assert await answer(ws, ok=True) == 'open "OBS"'
            await page_moved(ws, s, "green")
            await answer(ws, ok=True)
            await until(ws, "task.updated", state="done")
            await asyncio.wait_for(s.job, 3)

    asyncio.run(run())
    assert "similar name: OBS" in planner.calls[1]["messages"][-1].content


def test_a_wrong_name_over_and_over_still_stops(monkeypatch):
    with_model(monkeypatch, *[f'open "Nope {i}"\n' for i in range(6)])

    async def run():
        async with client("drive", provider="chatgpt:test", decider="local") as (ws, s):
            await send(ws, "input.text.append", text="Get my recording software ready")
            for _ in range(3):
                await answer(ws)
            await until(ws, "task.updated", state="stopped")
            await asyncio.wait_for(s.job, 3)

    asyncio.run(run())


@pytest.mark.parametrize(
    "observed, expected",
    [
        (dict(near="Claude\nClock", near_sure="true"), (("Claude", "Clock"), True)),
        (dict(near="Claude"), (("Claude",), False)),
        (dict(near="", near_sure="true"), ((), False)),
        (dict(near='a" done "x\n' + "b" * 100 + "\nOK\n\x07bad", near_sure="true"), (("OK",), True)),
        (dict(near=["Claude"]), ((), False)),
        ("Claude", ((), False)),
        (None, ((), False)),
    ],
)
def test_near_names_are_cleaned(observed, expected):
    assert near_names(observed) == expected


def test_only_a_missing_name_is_recoverable_in_drive():
    assert recoverable("open_not_found: installed apps with a similar name: Claude", "drive")
    for error in ("no_target_app", "off_target_app", "element_disabled: x", "open_failed", "stale_target", None):
        assert recoverable(error, "drive") is None
    assert recoverable("open_not_found", "guide") is None


@pytest.mark.parametrize(
    "scope, says", [("user-input", "you moved the mouse"), ("escape", "Esc"), (None, "Stopped by you")]
)
def test_history_says_why_a_task_stopped(monkeypatch, scope, says):
    """24 of 46 stopped tasks in the owner's history gave no reason."""

    class Slow(FakeProvider):
        async def stream(self, *a, **kw):
            await asyncio.sleep(30)
            yield 'done "late"\n'

    monkeypatch.setattr(Session, "warm_provider", AsyncMock())
    monkeypatch.setattr(Session, "planner", lambda *args: Slow(script=[]))

    async def run():
        async with client("drive", provider="chatgpt:test", decider="local") as (ws, s):
            await send(ws, "input.text.append", text="find the cheapest flight to Pune")
            await until(ws, "computer.label.updated", label="Thinking")
            if scope:
                await send(ws, "computer.input.nack", scope=scope, cmd_ids=[], released=[])
            else:
                await s.stop()
            ended = await until(ws, "task.updated", state="stopped")
            assert says in " ".join(ended["notes"])

    asyncio.run(run())
