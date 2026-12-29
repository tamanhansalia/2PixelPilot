"""Instant commands for how people really say them.

From the app's own task history (28 Dec 2026): "Go down." and "Okay, go
down." went to the model (2.5 to 5.6 s) while "Scroll up." ran at once;
"I want to open Gmail." took 17 s; "Open YouTube in New Tab." 11.7 s;
"Hello?" and "Are you there?" 2.5 to 7.7 s for a greeting back. None of
them needs the screen read."""

import asyncio
import json

import pytest

from pixelpilot import instant
from test_instant import NoNetwork, ack, client, page_moved, send, until

CHROME = "Google Chrome"


SEEN = ("Google Chrome", "Finder", "Code", "T3 Code (Nightly)", "System Settings", "Microsoft Edge")


def m(text, app=CHROME, apps=SEEN):
    return instant.match(text, platform="macos", app=app, apps=apps)


def test_go_down_is_a_scroll_in_a_browser():
    assert m("Go down.") == m("scroll down") == instant.Intent("scroll", dy=360)
    assert m("go up") == m("scroll up")
    assert m("Go down a bit.") == m("scroll down a bit") and m("go down a lot") == m("scroll down a lot")
    assert m("go down more") == m("scroll down more")
    # Anywhere else it may mean the folder above or the next line: the model reads the screen.
    for app in ("Finder", "Xcode", "Mail", None):
        assert m("go down", app) is None and m("go up", app) is None
    # A longer sentence is a task.
    for task in ("go down to the comments", "go up and click the first one", "go down the list", "go downstairs"):
        assert m(task) is None


@pytest.mark.parametrize(
    "said,same_as",
    [
        ("Okay, go down.", "go down"),
        ("Okay scroll down", "scroll down"),
        ("Now scroll down.", "scroll down"),
        ("So, scroll up", "scroll up"),
        ("Alright, next tab", "next tab"),
        ("I want you to refresh this page.", "refresh this page"),
        ("I want to go back", "go back"),
        ("I'd like you to zoom in", "zoom in"),
        ("Would you please scroll down a lot", "scroll down a lot"),
        ("Okay, now I want you to scroll down", "scroll down"),
        ("Well, new tab", "new tab"),
        ("Okay, press enter", "press enter"),
        ("Okay, undo", "undo"),
        ("I want to open Gmail.", "open Gmail"),
        ("Okay, open Chrome", "open Chrome"),
        ("I want you to open YouTube.com.", "open YouTube.com."),
    ],
)
def test_a_spoken_lead_in_does_not_send_a_command_to_the_model(said, same_as):
    assert m(same_as) is not None and m(said) == m(same_as)


@pytest.mark.parametrize(
    "said",
    [
        # A sentence cut short after these would click where the pointer is, or type.
        "I want you to click",
        "Okay, click",
        "Now double click",
        "Okay, type hello",
        "I want you to type hello",
        # Only a lead-in, or a lead-in before a task.
        "Okay.",
        "So",
        "Now",
        "Yes",
        "I want you to",
        "I want you to play beast mode",
        "Okay, open the settings and turn on dark mode",
        "Now search for 4K videos",
        "I want you to go to Chrome and open YouTube in a new tab",
    ],
)
def test_a_lead_in_never_clicks_types_or_guesses(said):
    assert m(said) is None


def test_the_same_commands_without_a_lead_in_are_as_before():
    assert m("click") == instant.Intent("click") and m("type hello") == instant.Intent("type", text="hello")


def test_open_a_site_in_a_new_tab_opens_its_address():
    assert m("Open YouTube in New Tab.") == instant.Intent("open", text="https://www.youtube.com")
    assert m("open gmail in a new tab") == instant.Intent("open", text="https://mail.google.com")
    assert m("open example.com in a new tab") == instant.Intent("open", text="https://example.com")
    assert m("I want you to open YouTube in a new tab") == m("open YouTube in new tab")
    # Not a site this knows, a file, or more than that: the model.
    for task in (
        "open Slack in a new tab",
        "open my report in a new tab",
        "open the first result in a new tab",
        "open this link in a new tab",
        "open YouTube in a new tab and search for cats",
        "open file:///etc/passwd in a new tab",
    ):
        assert m(task) is None


@pytest.mark.parametrize(
    "said",
    ["Hello?", "Hello", "hello there", "Hi", "Hey there.", "Are you there?", "Hey, are you there?", "Can you hear me?"]
    + ["are you listening", "Hello, are you still there?", "you there?"],
)
def test_a_greeting_is_answered_at_once(said):
    assert m(said) == instant.Intent("say", text=instant.HELLO_REPLY)
    assert m(said, app=None) == m(said)
    assert instant.plan(m(said), 128, 96) == ['say "I\'m here. What would you like me to do?"']


@pytest.mark.parametrize(
    "said",
    [
        "Hello world",
        "Hi Maya, are you free on Thursday?",
        "say hello",
        "type hello",
        "Hello, open Chrome",
        "Are you sure?",
    ]
    + ["Can you hear the video?", "Is anyone there?", "hey"[:0]],
)
def test_other_sentences_with_hello_in_them_are_not_a_greeting(said):
    got = m(said)
    assert got is None or got.kind != "say"


def test_hello_is_answered_with_no_model_and_shown_as_an_answer(monkeypatch):
    for name in ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-real-key")  # a model is set up; it is not called
    net = NoNetwork(monkeypatch)

    async def run():
        async with client("drive") as (ws, s):
            await send(ws, "input.text.append", text="Hello?")
            said = await until(ws, "say")
            assert said["text"] == instant.HELLO_REPLY
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"].startswith("say ")
            await ack(ws, c)
            await until(ws, "computer.label.updated", label="Listening")
            await asyncio.wait_for(s.job, 1)
            task = s.tasks.list()[-1]
            assert s.tasks.notes(task.id) == [instant.HELLO_REPLY] and task.id in s.asked and task.id not in s.stopped

    asyncio.run(run())
    assert net.calls == []


def test_go_down_scrolls_with_no_model(monkeypatch):
    for name in ("OPENAI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    net = NoNetwork(monkeypatch)

    async def run():
        async with client("drive") as (ws, s):
            await send(ws, "client.state", held=[], pointer=dict(x=110, y=60), frontmost_app=CHROME)
            await asyncio.sleep(0.05)
            await send(ws, "input.text.append", text="Okay, go down.")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "scroll 64 48 0 360"
            await ack(ws, c)
            await page_moved(ws, s, "gray")
            await until(ws, "computer.label.updated", label="Listening")
            await asyncio.wait_for(s.job, 1)
            assert s.tasks.list()[-1].id not in s.stopped

    asyncio.run(run())
    assert net.calls == []


@pytest.mark.parametrize(
    "said",
    [
        # The bare "open inbox" has always tried an app or folder of that name.
        # As a sentence it is about the screen, and the model reads the screen.
        "I want to open my email",
        "I want to open the settings",
        "Okay, open inbox",
        "Well, open the cart",
        "I'd like to open my profile",
        "Now open the file menu",
        "Okay, open Blender",  # an app, but not one this session has seen in front
        "I want to open the Downloads folder",
    ],
)
def test_after_a_lead_in_only_a_sure_name_opens(said):
    assert m(said) is None
    bare = said.split("open", 1)[1]
    assert m("open" + bare) is not None  # the command itself is as before


def test_after_a_lead_in_a_sure_name_opens():
    assert m("I want to open Gmail.") == instant.Intent("open", text="Gmail")  # a well-known site
    assert m("Okay, open chrome") == instant.Intent("open", text="chrome")  # seen in front
    assert m("Okay, open chrome", apps=()) is None
    assert m("Could you open the Notes app") == instant.Intent("open", text="Notes")  # called an app
    assert m("I want you to open github.com/trending") == instant.Intent("open", text="https://github.com/trending")


def test_go_to_an_app_that_was_in_front_opens_it():
    def go(text, apps=SEEN):
        return instant.match(text, platform="macos", app="Finder", apps=apps)

    assert go("Go to Chrome.") == instant.Intent("open", text="Google Chrome")
    assert go("Okay, go to Chrome.") == go("switch to chrome") == go("go back to Google Chrome") == go("Go to Chrome.")
    assert go("switch to the Finder") == instant.Intent("open", text="Finder")
    assert go("go to Edge") == instant.Intent("open", text="Microsoft Edge")
    assert go("go to the Chrome app") == go("Go to Chrome.")
    # Not seen in this session, or not an app: the model reads the screen.
    for text in (
        "Go to YouTube.",
        "go to settings",
        "go to Safari",
        "go to the top",
        "go to my inbox",
        "go to Chrome and open YouTube",
    ):
        assert go(text) is None, text
    assert go("Go to Chrome.", apps=()) is None
    # A name that fits two apps is not guessed.
    assert go("go to code", apps=("Code", "code")) is None
    # The tab phrases keep their own meaning.
    assert go("go to the next tab") == instant.Intent("press", keys=("control", "tab"))


def test_a_session_remembers_the_apps_that_were_in_front(monkeypatch):
    for name in ("OPENAI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    net = NoNetwork(monkeypatch)

    async def run():
        async with client("drive") as (ws, s):
            for app in ("Google Chrome", "Terminal"):
                await send(ws, "client.state", held=[], pointer=dict(x=110, y=60), frontmost_app=app)
            await asyncio.sleep(0.05)
            assert list(s.seen_apps) == ["Google Chrome", "Terminal"]
            await send(ws, "input.text.append", text="Go to Chrome.")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == 'open "Google Chrome"'
            await ack(ws, c)
            await until(ws, "computer.label.updated", label="Listening")
            await asyncio.wait_for(s.job, 1)
            assert s.tasks.list()[-1].id not in s.stopped

    asyncio.run(run())
    assert net.calls == []


def test_hello_with_no_key_still_says_the_key_is_missing(monkeypatch):
    """As before: "I'm here" would hide that no model is set up."""
    for name in ("OPENAI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    NoNetwork(monkeypatch)

    async def run():
        async with client("drive") as (ws, s):
            assert not s.planner_ready()
            await send(ws, "input.text.append", text="Hello?")
            async with asyncio.timeout(3):
                while True:
                    event = json.loads(await ws.recv())
                    assert event["type"] not in ("say", "computer.commands"), event
                    if event["type"] == "error":
                        assert event["data"]["code"] == "missing_key"
                        break
            # The commands themselves need no key, as before.
            await send(ws, "input.text.append", text="Okay, scroll down.")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "scroll 64 48 0 360"
            await ack(ws, c)

    asyncio.run(run())


NEW_FORMS = ("Hello?", "Are you there?", "Okay, go down.", "go down", "I want you to refresh this page.")
NEW_FORMS += ("Go to Chrome.", "Open YouTube in New Tab.", "Okay, scroll down", "I want to open Gmail.")


def test_while_a_task_runs_the_new_forms_wait_as_before():
    """A request said while a task runs is queued behind it (Session.plain_request).
    The commands as people say them stay requests there; only the commands
    themselves ("scroll down") never waited."""
    for said in NEW_FORMS:
        assert instant.match(said, platform="macos", app=CHROME, apps=SEEN) is not None, said
        assert instant.match(said, platform="macos", app=CHROME, apps=SEEN, spoken=False) is None, said
    for said in ("scroll down", "next tab", "open Chrome", "press enter", "go back", "click", "type hello"):
        was = instant.match(said, platform="macos", app=CHROME, apps=SEEN)
        assert was is not None and instant.match(said, platform="macos", app=CHROME, apps=SEEN, spoken=False) == was


def test_a_new_form_said_while_a_task_runs_is_queued(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-real-key")
    NoNetwork(monkeypatch)

    async def run():
        async with client("drive") as (ws, s):
            await send(ws, "client.state", held=[], pointer=dict(x=110, y=60), frontmost_app=CHROME)
            await asyncio.sleep(0.05)
            for said in NEW_FORMS:
                assert s.plain_request(said), said
            for said in ("scroll down", "next tab", "open Chrome"):
                assert not s.plain_request(said), said

    asyncio.run(run())


def test_open_a_site_here_or_now_drops_the_last_words():
    """ "Open Gmail here." looked for an app called "Gmail here" and ended there."""
    seen = ["Google Chrome", "Finder"]
    for said in ("Open Gmail here.", "open Gmail now", "Okay, open Gmail for me", "open Finder right here"):
        got = instant.match(said, app="Google Chrome", apps=seen)
        assert got == instant.Intent("open", text="Finder" if "Finder" in said else "Gmail"), said
    for said in ("open the menu here", "open Budget here", "open this now"):
        assert instant.match(said, app="Google Chrome", apps=seen) is None, said


@pytest.mark.parametrize(
    "text, kind",
    [
        ("Can you scroll down?", "scroll"),
        ("Could you open Chrome?", "open"),
        ("Open Chrome?", "open"),
        ("Can you go back?", "press"),
        # A question or a doubt, not a command.
        ("Undo?", None),
        ("Delete?", None),
        ("Is Chrome open?", None),
        ("Can you open Chrome and search for cats?", None),
        ("What is this?", None),
    ],
)
def test_a_command_with_the_question_mark_speech_recognition_adds(text, kind):
    got = instant.match(text, app="Google Chrome")
    assert (got.kind if got else None) == kind
