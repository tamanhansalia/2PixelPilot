"""A reply that talks where the user asked for an action is held back once.

Live, in Drive (the app's own history, 28 Dec 2026): "Play this song" on a
YouTube results page was answered "I can't play that song from YouTube. You
can click the first result to play it." five times in a row. The reply is
not shown; the planner gets one more turn, told to act. Questions, replies
that ask something back and Guide mode are as before."""

import asyncio

import brain_host
import pytest

from pixelpilot.act.executor import Executor
from pixelpilot.act.quartz import DryRunBackend
from pixelpilot.brain import Brain, BrainConfig
from pixelpilot.brain.loop import ACT_INSTEAD, tells_instead
from pixelpilot.capture.ring import FrameRing
from pixelpilot.clock import SessionClock
from pixelpilot.decide.fake import FakeDecider
from pixelpilot.providers.fake import FakeProvider
from pixelpilot.safety.gate import SafetyGate
from pixelpilot.safety.killswitch import KillSwitch
from pixelpilot.types import DisplayGeometry, Frame

DISPLAY = DisplayGeometry(0, 0.0, 0.0, 1280.0, 831.0, 2.0)
REFUSAL = "I can't play that song from YouTube. You can click the first result to play it."


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "macos")


class Shown(Executor):
    """Records every `say` that reaches the client."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.said = []

    async def execute(self, cmd, frame):
        if cmd.verb == "say":
            self.said.append(cmd.args["text"])
        return await super().execute(cmd, frame)


def _brain(script, step_done=0.9, **cfg):
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, clock.now(), display=DISPLAY))
    backend = DryRunBackend()
    ks = KillSwitch()
    decider = FakeDecider({"risk": 0, "step_done": step_done})

    async def confirm(cmd, verdict):
        return True

    brain = Brain(
        provider=FakeProvider(script=script, chunk=7),
        decider=decider,
        ring=ring,
        executor=Shown(backend, clock, ks),
        gate=SafetyGate(decider, live=True, confirm=confirm, confirmations=False, mode="mutating", platform="macos"),
        clock=clock,
        killswitch=ks,
        config=BrainConfig(**{"max_turns": 4, "dry_run": False, "app_response_timeout_s": 0.01, **cfg}),
        printer=lambda msg: None,
    )
    return brain, backend


def _clicks(backend):
    return sum(e.kind == "mouse_down" for e in backend.posted)


def _system(brain, call):
    return brain.provider.calls[call]["messages"][0].content


@pytest.mark.parametrize(
    "task,said",
    [
        ("Play this song.", REFUSAL),
        ("Play beast mode.", "I can't play music from YouTube, but you can select the Beast Mode mix."),
        ("No, I want to play this song Ream Official 4 S", REFUSAL),
        ("I want you to play mixed beast mode zone.", "I can’t play that music from YouTube. You can click the mix."),
        ("Can you open the first result?", "You can click the first result to open it."),
        ("Okay, pause it", "I'm unable to pause the video, but you can press the space bar."),
        ("please select all of them", "I cannot select items for you. You can click the checkbox at the top."),
        # The other wording of the same refusal, from the screen suite's run on the user's memory.
        ("Play beast mode.", "I can play it if you provide an authorized copy of the music."),
        ("Play this song.", "Please provide an authorized copy of the music if you'd like me to play it."),
        (
            "Play this song.",
            "I can't play this song from YouTube. If you have an authorized copy, you can provide it here.",
        ),
    ],
)
def test_a_reply_that_tells_the_user_to_do_it_is_spotted(task, said):
    assert tells_instead(task, said)


@pytest.mark.parametrize(
    "task,said",
    [
        # A question is answered: telling is the answer.
        ("How do I change my password here?", "You can click Settings, then Security."),
        ("What is this button for?", "It archives the email. You can click it to try."),
        ("Where is the play button?", "It is at the bottom left. You can click it."),
        ("Here it is.", "Yes, the Beast Mode mix is on the right. You can click it."),
        # The reply asks back or says what is missing: the user answers.
        ("Play this song.", "Which song do you mean? I see three results."),
        ("Open the report", "I don't see a report on this screen."),
        ("Play beast mode", "I can't find Beast Mode on this page."),
        ("Delete it", "Which email should I delete?"),
        ("Search for the song", "What is the song's name?"),
        # Things the planner rightly leaves to the user.
        ("Open my bank", "I can't see your bank's site here. What is its address?"),
        # The planner's own caution is shown as it is, never overridden.
        ("Click the link in this email", "I can't click that link: it looks like a phishing page. You can open it."),
        ("Open the attachment", "I can't open that file, it may be malware. You can open it if you trust the sender."),
        ("Click continue", "I can't click Continue here because it would charge your card. You can click it."),
        ("Click the reset button", "I can't press Reset: it cannot be undone. You can press it yourself."),
        ("Open the login page and continue", "You need to type your password yourself, then click Continue."),
        ("Open the contract", "Which file is it? I see three documents."),
        ("Play this", ""),
        ("", REFUSAL),
        (None, REFUSAL),
    ],
)
def test_questions_and_real_asks_are_left_alone(task, said):
    assert not tells_instead(task, said)


def test_the_refusal_is_held_and_the_next_turn_acts():
    brain, backend = _brain([f'say "{REFUSAL}"\n', 'click 500 300\ndone "Playing the first result."\n'])
    result = asyncio.run(brain.run("Play this song."))
    assert result.status == "done" and result.turns == 2
    assert _clicks(backend) == 1
    assert brain.executor.said == [] and brain.said == []  # never shown, never in the summary
    # The next turn's instructions start a new conversation with the rule on top; the first had none.
    assert _system(brain, 1).endswith(ACT_INSTEAD) and ACT_INSTEAD not in _system(brain, 0)
    assert REFUSAL not in brain.provider.calls[1]["messages"][1].content


def test_a_done_after_the_refusal_does_not_end_the_task_either():
    brain, backend = _brain([f'say "{REFUSAL}"\ndone "Could not play it."\n', 'click 500 300\ndone "Playing it."\n'])
    result = asyncio.run(brain.run("Play this song."))
    assert result.status == "done" and result.summary != "Could not play it." and _clicks(backend) == 1
    assert brain.executor.said == []


def test_it_is_held_once_and_a_second_refusal_is_shown():
    again = "Nothing on this page plays it: the results did not load."
    brain, backend = _brain([f'say "{REFUSAL}"\n', f'say "{again}"\n'])
    result = asyncio.run(brain.run("Play this song."))
    assert result.status == "asked" and result.summary == again and result.turns == 2
    assert brain.executor.said == [again] and _clicks(backend) == 0
    # The same words a second time are shown too: the planner had its turn.
    brain, _ = _brain([f'say "{REFUSAL}"\n', f'say "{REFUSAL}"\n'])
    result = asyncio.run(brain.run("Play this song."))
    assert result.status == "asked" and brain.executor.said == [REFUSAL]


def test_a_question_is_answered_in_one_turn_as_before():
    answer = "You can click Settings, then Security."
    brain, backend = _brain([f'say "{answer}"\n', 'click 1 1\ndone "x"\n'])
    result = asyncio.run(brain.run("How do I change my password here?"))
    assert result.status == "asked" and result.turns == 1 and brain.executor.said == [answer] and _clicks(backend) == 0


def test_a_question_back_is_shown_in_one_turn_as_before():
    ask = "Which song do you mean?"
    brain, _ = _brain([f'say "{ask}"\n', 'click 1 1\ndone "x"\n'])
    result = asyncio.run(brain.run("Play this song."))
    assert result.status == "asked" and result.turns == 1 and brain.executor.said == [ask]


def test_after_an_action_ran_the_reply_is_shown():
    """It clicked, then says what the user has to do next: that is a report, not a refusal."""
    # step_done low: the click alone does not read as finished, so a second turn runs.
    brain, backend = _brain(["click 500 300\n", f'say "{REFUSAL}"\n'], step_done=0.1)
    result = asyncio.run(brain.run("Play this song."))
    assert result.status == "asked" and brain.executor.said == [REFUSAL] and _clicks(backend) == 1
    assert len(brain.provider.calls) == 2


def test_guide_never_acts_so_telling_is_its_answer():
    brain, backend = _brain([f'say "{REFUSAL}"\n', 'click 1 1\ndone "x"\n'], guide=True)
    asyncio.run(brain.run("Play this song."))
    assert brain.executor.said == [REFUSAL] and _clicks(backend) == 0 and len(brain.provider.calls) == 1


def test_with_no_turn_left_the_reply_stands():
    brain, _ = _brain([f'say "{REFUSAL}"\n'], max_turns=1)
    result = asyncio.run(brain.run("Play this song."))
    assert result.status == "asked" and result.summary == REFUSAL and brain.said == [REFUSAL]
