"""A request of several steps starts at once and is carried out to the end:
its first `open` runs before the model has answered, the search inside a
delete request runs like any search, and only the deletion itself asks.

"Go to Chrome, open email, search for invoice, and after that select all and
delete those emails" (scripts/screen_suite.py, chrome-mail-search-delete):
0 of 5 runs passed before, 3 s to the first action and five questions."""

import asyncio
import time

import pytest

import drive_steps
from pixelpilot import instant
from pixelpilot.commands import parse_line
from pixelpilot.server.dispatch import WireGate
from pixelpilot.server.progress import Progress
from test_bulk_steps import CHROME, drive, picture, planner, show
from test_instant import client, send
from test_open_heard import answer
from test_scroll_context import STATE, event, session

APPS = ("Google Chrome", "Finder", "Notes")


@pytest.mark.parametrize(
    "said, opens",
    [
        ("Go to Chrome, open email, and search for invoice", "Google Chrome"),
        ("Okay, go to Chrome. Then open YouTube", "Google Chrome"),
        # As the speech model writes it for Indian voices: no comma.
        ("Go to Chrome Open Email, search for invoice, and after that select all", "Google Chrome"),
        ("Go to Chrome open email, search for invoice", "Google Chrome"),
        ("open Notes write buy milk", "Notes"),
        ("Search for open source apps", None),
        ("find open Notes windows", None),
        ("I want you to go to Chrome and open YouTube", "Google Chrome"),
        ("open Notes and then write buy milk", "Notes"),
        ("open YouTube and search for cats", "YouTube"),
        ("Open Pixelmator application and make a new image", "Pixelmator"),
        ("open example.com and scroll down", "https://example.com"),
        # One step, or a first step that depends on what is on screen.
        ("Open Chrome", None),
        ("open Notes and", None),
        ("open email and search for invoice", None),
        ("open the first email and delete it", None),
        ("open settings and turn on dark mode", None),
        ("go to the second tab and close it", None),
        ("don't open Chrome and close Notes", None),
        ("Search for cats and open Chrome", None),
        ("Type “open Chrome and go” in Notes", None),
    ],
)
def test_the_open_a_longer_request_starts_with(said, opens):
    got = instant.first_open(said, platform="macos", app="Finder", apps=APPS)
    assert (got.text if got else None) == opens


@pytest.mark.parametrize(
    "said",
    ["Open the red ones.", "open the second tab", "open the first email", "open these", "open both of them"],
)
def test_words_for_what_is_on_screen_are_no_app_name(said):
    assert instant.match(said, platform="macos", app="Finder", apps=APPS) is None


def run(monkeypatch, said, script, on_line, state=STATE):
    p = planner(monkeypatch, *script)

    async def go():
        async with client("drive", provider="chatgpt:test", decider="local") as (ws, s):
            s.capabilities = set(s.capabilities) | {"draw", "draw.visible"}
            await send(ws, "client.state", **state)
            await show(ws, s, picture("white"))
            return await drive(ws, s, said, on_line)

    return (*asyncio.run(go()), p)


FINDER = dict(STATE, frontmost_app="Finder", frontmost_bundle="com.apple.finder", apps_at_hand=["Google Chrome"])


def test_it_opens_before_the_model_is_asked_and_goes_on_to_the_end(monkeypatch):
    def on_line(line):
        if line == 'open "Google Chrome"':
            return CHROME, picture("beige")
        return {"click 10 20": picture("lightblue"), "click 67 25": picture("gray")}.get(line)

    lines, asks, end, p = run(
        monkeypatch,
        "Go to Chrome, select all emails and delete them",
        ["click 10 20\n", "click 67 25\n", 'done "Deleted"\n'],
        on_line,
        FINDER,
    )
    assert end["state"] == "done", end
    assert lines[0] == 'open "Google Chrome"' and lines.count('open "Google Chrome"') == 1
    first = p.calls[0]["messages"][-1].content
    assert 'already ran just now: open "Google Chrome"' in first and "Do not open it again" in first
    # Which apps are in the Dock is nobody's business but the brain's.
    assert "apps_at_hand" not in first


def test_a_first_step_that_opens_nothing_leaves_all_of_it_to_the_model(monkeypatch):
    p = planner(monkeypatch, 'done "Nothing to do"\n')

    async def go():
        async with client("drive", provider="chatgpt:test", decider="local") as (ws, s):
            await send(ws, "client.state", **FINDER)
            await show(ws, s, picture("white"))
            await send(ws, "input.text.append", text="Open Pixelmator application and make a new image")
            assert await answer(ws) == 'open "Pixelmator"'
            assert (await answer(ws, ok=True)).startswith("done")
            await asyncio.wait_for(s.job, 5)

    asyncio.run(go())
    assert "already ran" not in p.calls[0]["messages"][-1].content


def test_a_correction_knows_the_app_is_open_already(monkeypatch):
    """ "Go to Chrome and open my email" ... "No, open YouTube instead"."""
    p = planner(monkeypatch, 'done "Opened"\n')

    async def go():
        async with client("drive", provider="chatgpt:test", decider="local") as (ws, s):
            waits = asyncio.Event()
            real = type(s).plan

            async def slow(self, b, t, routine=None, first=None):
                if first is None:
                    return await real(self, b, t, routine)
                await self.first_step(b, t, first)
                waits.set()
                await asyncio.sleep(30)

            monkeypatch.setattr(type(s), "plan", slow)
            await send(ws, "client.state", **FINDER)
            await show(ws, s, picture("white"))
            await send(ws, "input.text.append", text="Go to Chrome and open my email")
            assert await answer(ws, ok=True) == 'open "Google Chrome"'
            await asyncio.wait_for(waits.wait(), 5)
            assert s.untouched()  # nothing the model chose has run yet
            assert await s.correct("No, open YouTube instead")
            await show(ws, s, picture("beige"))  # after a stop only a new picture counts
            assert (await answer(ws, ok=True)).startswith("done")
            await asyncio.wait_for(s.job, 5)

    asyncio.run(go())
    asked = p.calls[-1]["messages"][-1].content
    assert 'oldest first: open "Google Chrome"' in asked and "No, open YouTube instead" in asked
    assert "already ran just now" not in asked


def test_an_app_in_the_dock_is_known_before_it_was_ever_in_front(monkeypatch):
    lines, _, end, p = run(monkeypatch, "Go to Chrome.", [], lambda line: (CHROME, picture("beige")), FINDER)
    assert lines == ['open "Google Chrome"'] and end["state"] == "done" and not p.calls


def test_the_search_in_a_delete_request_runs_in_one_go(monkeypatch):
    """Held line by line, it ended as "The search did not run. Please search for invoice"."""
    lines, _, end, _ = run(
        monkeypatch,
        "Search for invoice, then select all and delete those",
        [
            'click 30 10\ntype "invoice"\npress return\nclick 10 20\n',
            "click 10 20\n",
            "click 67 25\n",
            'done "Deleted"\n',
        ],
        lambda line: {
            "press return": picture("beige"),
            "click 10 20": picture("lightblue"),
            "click 67 25": picture("gray"),
        }.get(line),
    )
    assert end["state"] == "done", end
    # The selection still waits for the results: once, on the view that shows them.
    assert [x.split()[0] for x in lines[:4]] == ["click", "type", "press", "click"]
    assert lines.count("click 10 20") == 1 and lines.count("click 67 25") == 1


def test_wiping_its_own_box_takes_no_time(monkeypatch):
    at = {}

    def on_line(line):
        at[line.split()[0] + line.split()[1] if " " in line else line] = time.monotonic()
        return {
            "click 10 20": picture("lightblue"),
            'box 60 18 14 14 "Move to trash"': picture("lightblue", box=True),
            "clear": picture("lightblue"),
            "click 67 25": picture("gray"),
        }.get(line)

    _, _, end, _ = run(
        monkeypatch,
        "Select all and delete this",
        ["click 10 20\n", 'box 60 18 14 14 "Move to trash"\nclick 67 25\n', 'done "Moved to Trash"\n'],
        on_line,
    )
    assert end["state"] == "done", end
    assert at["click67"] - at["clear"] < 2.5  # its answer went unread: 5 s before every delete


def test_one_question_for_a_button_the_planner_boxed_first(monkeypatch):
    """The box came into the picture while the question waited: the approved
    click was refused as stale and asked a second time."""
    p = planner(monkeypatch, 'box 60 18 14 14 "Delete"\nclick 67 25\n', 'done "Deleted"\n')

    async def go():
        async with client("drive", provider="chatgpt:test", decider="local") as (ws, s):
            s.capabilities = set(s.capabilities) | {"draw", "draw.visible"}
            await send(ws, "client.state", **STATE)
            await show(ws, s, picture("white"))
            on_line = {
                'box 60 18 14 14 "Delete"': picture("white", box=True),
                "clear": picture("white"),
                "click 67 25": picture("gray"),
            }.get
            await asyncio.sleep(1.6)  # real models take their time: the frame they saw is old by then
            return await drive(ws, s, "Delete the email from Stripe", on_line)

    lines, asks, end = asyncio.run(go())
    assert end["state"] == "done", end
    assert asks == 1 and len(p.calls) == 2
    assert lines[:3] == ['box 60 18 14 14 "Delete"', "clear", "click 67 25"]


def test_a_click_that_asks_nothing_does_not_wait_for_its_box_to_go(monkeypatch):
    lines, asks, end, _ = run(
        monkeypatch,
        "Click on the second tab in this window",
        ['box 60 18 14 14 "Second"\nclick 67 25\n', 'done "Opened"\n'],
        lambda line: {"click 67 25": picture("gray")}.get(line),
    )
    assert end["state"] == "done" and not asks
    assert lines[:2] == ['box 60 18 14 14 "Second"', "click 67 25"]


@pytest.mark.parametrize(
    "line, el, looks",
    [
        ('type "is:unread"', dict(role="AXTextField", title="Search mail"), True),
        ('type "is:unread"', dict(role="AXTextField", title="Search messages"), True),
        ("press return", dict(role="AXTextField", title="Search mail"), True),
        ("press return", dict(role="AXTextField", title="Search or post"), False),
        ("press return", dict(role="AXTextArea", title="Search mail"), False),
        ('type "old"', dict(role="AXTextField", title="Rename"), False),
        ("click 5 5", dict(role="AXMenuButton", title="Select"), True),
        ("click 5 5", dict(role="AXButton", title="Select all"), True),
        ("click 5 5", dict(role="AXMenuItem", title="Unread"), True),
        ("click 5 5", dict(role="AXMenuItem", title="Starred"), False),
        ("click 5 5", dict(role="AXButton", title="Unread"), False),
        ("click 5 5", dict(role="AXLink", title="Select all 1,234 conversations"), False),
        ("click 5 5", dict(role="AXMenuItem", title="Delete"), False),
        ("click 5 5", dict(role="AXMenuItem", title="Delete all"), False),
        ("click 5 5", dict(role="AXButton", title="Delete"), False),
    ],
)
def test_finding_and_picking_what_the_request_names(line, el, looks):
    """ "Delete all the unread emails" asked five times: to search, to press
    Return, for Select, for Unread, and for Delete."""

    async def go():
        s = session()
        gate = WireGate(s, None)
        gate.work = Progress(s, "Delete all the unread emails")
        assert gate.only_looks(parse_line(line, width=128, height=96), el) is looks

    asyncio.run(go())


@pytest.mark.parametrize(
    "line, el, looks",
    [
        ("click 5 5", dict(role="AXTextArea", title="Reply to Maya Chen"), True),
        ('type "Thanks"', dict(role="AXTextArea", title="Reply to Maya Chen"), True),
        ('type "Thanks\\nBye"', dict(role="AXTextArea", title="Reply to Maya Chen"), False),
        ("press return", dict(role="AXTextArea", title="Reply to Maya Chen"), False),
        ("double 5 5", dict(role="AXTextArea", title="Reply to Maya Chen"), False),
        ("click 5 5", dict(role="AXButton", title="Reply to Maya Chen"), False),
        ("click 5 5", dict(role="AXButton", title="Send"), False),
        ('type "1234"', dict(role="AXTextField", title="One-time code"), False),
        ('type "1234"', dict(role="AXSecureTextField", title="Password"), False),
    ],
)
def test_filling_in_a_reply_asks_nothing_and_sending_it_does(line, el, looks):
    async def go():
        s = session()
        gate = WireGate(s, None)
        gate.work = Progress(s, "Reply thanks, see you there and send it")
        cmd = parse_line(line, width=128, height=96)
        assert gate.only_looks(cmd, el) is looks
        # In a request that deletes several things, a field may hold what is deleted.
        gate.work = Progress(s, "Delete all of these and reply thanks")
        assert not gate.only_looks(cmd, el)

    asyncio.run(go())


@pytest.mark.parametrize(
    "said, at, asks",
    [
        ("On this page I want to see the passwords page in settings", ("AXLink", "Payments"), 0),
        ("Go to Chrome, open email and delete all from Stripe", ("AXLink", "Gmail"), 0),
        ("Go to Chrome, open email and delete all from Stripe", ("AXLink", "Delete account"), 1),
        ("Delete the invoice", ("AXLink", "Buy now"), 1),
        ("Delete the invoice", ("AXButton", "Delete"), 1),
    ],
)
def test_the_name_under_the_point_has_the_last_word(monkeypatch, said, at, asks):
    """A step that only looks runs in a request with a risky word, unless what
    it lands on is called something that cannot be taken back."""
    r = drive_steps.play(monkeypatch, said, drive_steps.CLICK, [drive_steps.el(*at)])
    assert (len(r.asks), r.refused) == (asks, [])


def test_shift_on_a_row_only_selects():
    async def go():
        s = session()
        gate = WireGate(s, None)
        gate.work = Progress(s, "Select all and delete it")
        gate.held = {"shift"}
        click = parse_line("click 5 5", width=128, height=96)
        assert gate.only_looks(click, dict(role="AXRow", title="Budget 2026"))
        assert not gate.only_looks(click, dict(role="AXLink", title="Budget 2026"))
        gate.held = {"option"}
        assert not gate.only_looks(click, dict(role="AXRow", title="Budget 2026"))

    asyncio.run(go())


FIELD = dict(role="AXTextField", title="Search mail")


@pytest.mark.parametrize(
    "line, el, looks",
    [
        ('open "Google Chrome"', None, True),
        ('open "https://mail.google.com"', None, True),
        ('open "mailto:jo@example.com"', None, False),
        ("click 5 5", dict(role="AXLink", title="Gmail"), True),
        ("click 5 5", dict(role="AXLink", title="Select all 1,234 conversations in Inbox"), False),
        ("click 5 5", dict(role="AXLink", title="Delete forever"), False),
        ("click 5 5", dict(role="AXLink"), False),
        ("click 5 5", dict(role="AXButton", title="Gmail"), False),
        ("double 5 5", dict(role="AXLink", title="Gmail"), False),
        ("click 5 5", None, False),
        ("click 5 5", dict(role="AXRow", title="Invoice.pdf me 12 Dec"), True),
        ("click 5 5 right", dict(role="AXRow", title="Invoice.pdf me 12 Dec"), True),
        ("double 5 5", dict(role="AXRow", title="Invoice.pdf me 12 Dec"), False),
        ("click 5 5", dict(role="AXCell", title="Delete forever"), False),
        ("click 5 5", dict(role="AXRow"), False),
        ('type "invoice"', FIELD, True),
        ('type "invoice"', dict(role="AXTextField", title="Subject"), False),
        ("press return", FIELD, True),
        ("press return", dict(role="AXTextField", title="Message #search"), False),
        ("press cmd+return", FIELD, False),
        ("press delete", FIELD, False),
    ],
)
def test_which_steps_of_a_delete_request_only_look(line, el, looks):
    async def go():
        s = session()
        gate = WireGate(s, None)
        gate.work = Progress(s, "Go to Chrome, search for invoice and delete all of them")
        assert gate.only_looks(parse_line(line, width=128, height=96), el) is looks
        # Never in a request that also sends or pays.
        gate.work = Progress(s, "Search for invoice, send them to Jo and delete all of them")
        assert not gate.only_looks(parse_line(line, width=128, height=96), el)
        await event(s, "client.state", held=["cmd"])
        gate.work = Progress(s, "Search for invoice and delete all of them")
        # With cmd held a row is only added to the selection; a link opens elsewhere.
        row = looks and bool(el) and el["role"] == "AXRow"
        assert gate.only_looks(parse_line(line, width=128, height=96), el) is row

    asyncio.run(go())
