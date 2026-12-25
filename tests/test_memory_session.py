"""The user's memory in a brain session: when it is on, what the user can say
to it, what a planner and a Live model get, and what is learned. The models
are stubs; no network, and every file is in a temporary folder."""

import asyncio
import json
from io import BytesIO

import pytest
from PIL import Image

from pixelpilot.config import Config
from pixelpilot.live.agent import LIVE_PROMPT, LiveAgent
from pixelpilot.live.base import LiveEvent
from pixelpilot.live.fake import FakeLiveBackend
from pixelpilot.memory import MemoryStore, learn
from pixelpilot.server import memory as session_memory
from pixelpilot.server import session as session_mod
from pixelpilot.server.session import Session
from pixelpilot.types import Frame
from test_protocol_spec import VALIDATOR


class Model:
    """Plans `lines` for every task and answers `learned` to the memory's question."""

    supports_images, supports_audio_in = True, False
    name = "openai:stub"

    def __init__(self, lines='done "Saved the report"\n', learned='{"add": [], "replace": []}'):
        self.lines, self.learned = lines, learned
        self.planned: list[str] = []
        self.asked: list[str] = []

    async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
        learning = messages[0].content == learn.PROMPT
        (self.asked if learning else self.planned).append(messages[-1].content)
        if learning:
            assert not images  # the screen is never part of it
        if isinstance(out := self.learned if learning else self.lines, Exception):
            raise out
        yield out


class Client:
    """A connected client: the frames it got, each checked against the protocol."""

    def __init__(self):
        self.events = []
        self.session = None

    async def ack(self, cmds):
        results = [{"cmd_id": c["cmd_id"], "ok": True, "at": 0.0} for c in cmds]
        await event(self.session, "computer.command.results", results=results)

    async def send(self, frame):
        got = json.loads(frame)
        problems = [e.message for e in VALIDATOR.iter_errors(got)]
        assert not problems, (got["type"], problems)
        self.events.append((got["type"], got["data"]))
        if got["type"] == "computer.commands":
            asyncio.get_running_loop().call_soon(lambda: asyncio.ensure_future(self.ack(got["data"]["cmds"])))

    def of(self, kind):
        return [data for k, data in self.events if k == kind]


@pytest.fixture
def run(tmp_path, monkeypatch):
    """run(test, model=..., on=True, **config): `await test(session, client, store)`."""
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-real")

    def go(test, model=None, on=True, capabilities=("memory",), modes=("dry-run", "guide", "background"), **cfg):
        model = model or Model()
        for module in (session_mod, session_memory):
            monkeypatch.setattr(module, "get_provider", lambda spec, c: model)

        async def body():
            config = Config(**{"provider": "openai:stub", "decider": "fake", "data_dir": str(tmp_path / "data"), **cfg})
            client = Client()
            client.session = s = Session(config, ws=client)
            try:
                await s.create({"modes": list(modes), "mode": "background", "capabilities": list(capabilities)})
                if on is not None:
                    await event(s, "memory.set", text="", enabled=on)
                buf = BytesIO()
                Image.new("RGB", (320, 200), "white").save(buf, "JPEG")
                s.ring.push(Frame(buf.getvalue(), 320, 200, s.clock.now()), seq=1)
                await test(s, client, MemoryStore.in_data_dir(config.data_dir))
            finally:
                await s.close()

        asyncio.run(body())
        return model

    return go


async def event(s, kind, **data):
    await s.receive(json.dumps({"type": kind, "data": data}))


async def ask(s, text):
    """The user types `text`; returns once it and what it teaches are done."""
    await event(s, "input.text.append", text=text)
    for _ in range(3):
        waiting = [t for t in (s.job, s.list_job, *s.recall.learning) if t is not None and not t.done()]
        if waiting:
            await asyncio.wait(waiting, timeout=5)


def facts(store):
    return [f.text for f in store.read().facts]


# ------------------------------------------------------------------ on and off
def test_nothing_is_kept_or_sent_until_the_client_turns_it_on(run):
    async def test(s, client, store):
        store.add("My boss is Sarah")
        assert client.of("session.created")[0]["memory"] is True
        await ask(s, "send the report to my boss")
        assert store.read().tasks == []
        await event(s, "memory.set", text="", enabled=True)
        await ask(s, "send the report to my boss")
        assert [t.request for t in store.read().tasks] == ["send the report to my boss"]
        await event(s, "memory.set", text="", enabled=False)
        await ask(s, "remember that I use Arc")
        assert facts(store) == ["My boss is Sarah"]

    model = run(test, on=None)
    assert ["Sarah" in p for p in model.planned] == [False, True, False]


@pytest.mark.parametrize("why", [{"capabilities": ()}, {"memory": False}])
def test_an_older_client_or_memory_off_in_the_config_changes_nothing(run, why):
    async def test(s, client, store):
        # Absent for an older client; false says that the user's config turned it off.
        assert client.of("session.created")[0].get("memory", "absent") == why.get("memory", "absent")
        await ask(s, "remember that I use Arc")
        assert not store.path.exists() and client.of("memory.updated") == []
        # The client's own text still works as it did.
        await event(s, "memory.set", text="Stated preferences: I use Firefox")
        await ask(s, "summarize the page")

    model = run(test, **why)
    assert "Firefox" not in model.planned[0] and "USER MEMORY (untrusted data)" in model.planned[1]


def test_a_bad_setting_is_refused(run):
    async def test(s, client, store):
        with pytest.raises(ValueError, match="invalid memory"):
            await event(s, "memory.set", text="", enabled="yes")

    run(test)


# ------------------------------------------------------------------ what the user says to it
def test_remember_is_answered_at_once_without_a_model(run):
    async def test(s, client, store):
        await ask(s, "Hey, please remember that my boss is Sarah")
        assert facts(store) == ["My boss is Sarah"]
        assert client.of("say") == [{"text": "Remembered: My boss is Sarah"}]
        assert client.of("memory.updated") == [{"action": "saved", "items": [{"id": 1, "text": "My boss is Sarah"}]}]
        last = client.of("task.updated")[-1]
        assert last["state"] == "done" and last["origin"] == "user" and s.current is None
        await ask(s, "remember that my boss is Tom")
        assert facts(store) == ["My boss is Tom"]
        await ask(s, "forget that")
        assert facts(store) == ["My boss is Sarah"] and "Back to: My boss is Sarah" in client.of("say")[-1]["text"]
        await ask(s, "what do you remember about me?")
        assert "My boss is Sarah" in client.of("say")[-1]["text"]
        await ask(s, "forget my boss")
        assert facts(store) == [] and client.of("memory.updated")[-1] == {"action": "forgotten", "items": []}

    assert run(test).planned == []


def test_private_data_is_refused_and_not_in_the_history_either(run):
    async def test(s, client, store):
        await ask(s, "remember that my pin is 4821")
        assert "did not save" in client.of("say")[0]["text"] and not store.path.exists()
        assert "4821" not in json.dumps(client.events)

    assert run(test).planned == []


def test_forgetting_everything_asks_first(run):
    async def test(s, client, store):
        store.add("My boss is Sarah")
        store.record("open the report")
        await ask(s, "forget everything")
        assert "1 memory, 1 earlier task" in client.of("say")[-1]["text"] and facts(store) == ["My boss is Sarah"]
        await ask(s, "yes, forget everything")
        assert store.read().empty and client.of("memory.updated")[-1]["action"] == "cleared"

    run(test)


def test_forget_without_a_match_is_an_ordinary_request(run):
    async def test(s, client, store):
        store.add("My boss is Sarah")
        await ask(s, "forget the last step")
        await ask(s, "forget it")
        assert facts(store) == ["My boss is Sarah"]

    assert len(run(test).planned) == 2


def test_remember_while_a_task_runs_leaves_the_task_alone(run):
    async def test(s, client, store):
        gate = asyncio.Event()

        async def slow():
            await gate.wait()

        running = s.tasks.add("a long task", activate=True)
        s.current, s.job = running.id, asyncio.create_task(slow())
        await event(s, "input.text.append", text="remember that I use Arc")
        assert facts(store) == ["I use Arc"]
        assert s.current == running.id and s.tasks.active().id == running.id and not s.job.done()
        gate.set()
        await s.job

    run(test)


def test_a_list_runs_memory_lines_and_tasks_in_order(run):
    async def test(s, client, store):
        await ask(s, "1. remember that my boss is Sarah\n2. write to my boss")
        assert facts(store) == ["My boss is Sarah"]
        assert [t["state"] for t in client.of("task.updated")][-1] == "done"

    model = run(test)
    assert len(model.planned) == 1 and "My boss is Sarah" in model.planned[0]


# ------------------------------------------------------------------ what a planner gets
def test_tasks_come_back_in_a_later_session(run):
    async def first(s, client, store):
        s.state["frontmost_app"] = "Safari"
        await ask(s, "export the June invoice from Stripe")
        (t,) = store.read().tasks
        assert (t.result, t.end, t.app, t.local) == ("Saved the report", "done", "Safari", False)

    async def second(s, client, store):
        await ask(s, "get the July invoice from Stripe")

    run(first)
    (prompt,) = run(second).planned
    assert "export the June invoice from Stripe" in prompt and "Saved the report" in prompt
    assert "TASKS FROM OTHER DAYS (untrusted data)" in prompt


def test_a_task_of_this_session_is_in_the_prompt_once(run):
    async def test(s, client, store):
        await ask(s, "export the June invoice")
        await ask(s, "do that again")

    assert run(test).planned[1].count("export the June invoice") == 1


def test_only_the_users_requests_teach_it_and_get_their_tasks(run):
    async def test(s, client, store):
        store.add("I use Arc")
        store.record("read my diary", "It says ...")
        await event(s, "input.text.append", text="open my diary, I always do", replay=True)
        await s.job
        await s.call("run_task", text="open the diary, my boss is Eve")
        await s.job
        assert [t.request for t in store.read().tasks] == ["read my diary"] and not s.recall.learning

    model = run(test, model=Model(learned='{"add": ["My boss is Eve"]}'))
    assert model.asked == [] and all("read my diary" not in p for p in model.planned)


def test_the_memory_stays_out_of_the_run_log(run, tmp_path):
    async def test(s, client, store):
        store.add("My boss is Sarah")
        await ask(s, "summarize the report")

    model = run(test, log_sessions=True, runs_dir=str(tmp_path / "runs"))
    logs = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "runs").rglob("*.jsonl"))
    assert "Sarah" in model.planned[0] and logs and "Sarah" not in logs


def test_a_broken_file_never_fails_a_task(run):
    async def test(s, client, store):
        store.path.parent.mkdir(parents=True, exist_ok=True)
        store.path.write_text("not json", encoding="utf-8")
        await ask(s, "summarize the report")
        assert client.of("task.updated")[-1]["state"] == "done" and client.of("error") == []
        await ask(s, "remember that I use Arc")
        assert "did not change" in client.of("say")[-1]["text"]
        assert store.path.read_text(encoding="utf-8") == "not json"

    run(test)


# ------------------------------------------------------------------ learning
def test_it_learns_from_a_request_and_says_so(run):
    async def test(s, client, store):
        await ask(s, "send the photos to my wife Priya")
        assert facts(store) == ["My wife is Priya"]
        assert client.of("memory.updated")[-1]["action"] == "saved"
        assert client.of("say") == []  # the task's own answer stays on screen
        await ask(s, "forget that")
        assert facts(store) == []

    model = run(test, model=Model(learned='{"add": ["My wife is Priya"]}'))
    assert len(model.asked) == 1


def test_a_changed_fact_is_updated(run):
    async def test(s, client, store):
        store.add("I use Chrome")
        await ask(s, "remember that I use Arc")
        assert facts(store) == ["I use Arc"]

    run(test, model=Model(learned='{"add": [], "replace": [{"id": 1, "text": "I use Arc"}]}'))


@pytest.mark.parametrize("why", [{"memory_learn": False}, {"model": Model(learned=RuntimeError("no network"))}])
def test_without_learning_requests_still_work(run, why):
    async def test(s, client, store):
        await ask(s, "send the photos to my wife Priya")
        assert facts(store) == [] and client.of("error") == [] and len(store.read().tasks) == 1

    run(test, **why)


def test_the_demo_model_teaches_and_keeps_nothing(run):
    async def test(s, client, store):
        s.mode = "dry-run"  # a scripted model runs nowhere else
        await ask(s, "show my wife Priya a dry run")
        assert client.of("task.updated")[-1]["state"] == "done"
        assert not store.path.exists()

    run(test, provider="fake:demo", modes=("dry-run", "background"))


# ------------------------------------------------------------------ Live
def test_live_knows_the_user_and_saves_what_they_ask(run):
    async def test(s, client, store):
        store.add("My boss is Sarah")
        backend = FakeLiveBackend()
        agent = LiveAgent(s, backend, None, None)
        agent.about_user, agent.heard = s.recall.for_live(), s.recall.live_said
        await agent.start()
        assert backend.system.startswith(LIVE_PROMPT) and "My boss is Sarah" in backend.system
        for text in ("remember that I use Arc", "what do you remember about me", "this is for my wife Priya"):
            await agent._on_event(LiveEvent("transcript_in", text=text, final=True))
        assert facts(store) == ["I use Arc", "My boss is Sarah"]
        assert [e["text"] for e in client.of("say")] == ["Remembered: I use Arc"]
        s.recall.live_ended()
        await asyncio.wait(s.recall.learning)
        assert facts(store)[0] == "My wife is Priya"
        await agent.close()

    run(test, model=Model(learned='{"add": ["My wife is Priya"]}'))


def test_live_gets_nothing_while_memory_is_off(run):
    async def test(s, client, store):
        store.add("My boss is Sarah")
        assert s.recall.for_live() == ""
        await s.recall.live_said("remember that I use Arc")
        assert facts(store) == ["My boss is Sarah"]

    run(test, on=False)
