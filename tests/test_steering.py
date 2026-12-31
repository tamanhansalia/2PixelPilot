"""What words said during a task mean for it (audio/steering.py). The spellings
are what the on-device recognizer wrote for Indian and US English voices."""

import pytest

from pixelpilot.audio import steering
from pixelpilot.audio.utterance import is_stop


def kind(text):
    checks = dict(
        stop=lambda t: is_stop(t) or steering.stops(t),
        hold=steering.holds,
        no=steering.bare_no,
        correct=steering.corrects,
    )
    found = [name for name, check in checks.items() if check(text)]
    assert len(found) < 2, found
    return found[0] if found else None


@pytest.mark.parametrize(
    "text",
    [
        "Stop, stop, stop, stop.", "No, stop.", "Ну, стоп.", "Nu stop.", "Wait, stop.", "Stop doing that.", "Stop the task.",
        "Stop right now.", "Oh no stop.", "Stop everything.", "Stop typing.", "Can you stop?", "No no no stop.",
        "Stop what you're doing.", "Cancel the task.", "Never mind, stop.", "Could you please stop that?",
    ],
)  # fmt: skip
def test_ways_to_say_stop(text):
    assert kind(text) == "stop"


@pytest.mark.parametrize(
    "text",
    [
        "No, don't send it.", "Don't do that.", "Don't", "Do not send it yet.", "Wait.", "No wait.", "Hold on.",
        "Wait a second.", "Not this one.", "No, not that one.",
    ],
)  # fmt: skip
def test_ways_to_say_not_like_this(text):
    assert kind(text) == "hold"


@pytest.mark.parametrize(
    "text",
    [
        "No, the blue one.", "Wait, use my work email instead.", "Wait use my work email instead.", "No use Gmail.",
        "Not that button, the one below.", "Not that button the one below.", "I meant the second one.",
        "I mean the second one.", "Sorry, I meant the red one.", "Use my work email instead.", "No no, the other tab.",
        "Don't click that click the one below.", "Stop. Open Gmail instead.", "Hold on that is the wrong folder.",
        "No, archive it instead.", "But not the first one.", "Except the first one.", "Don't send it to John.",
        "Don't forget to add the subject.", "No, I want to play this song Ream Official 4 Since Old Sinners.",
    ],
)  # fmt: skip
def test_ways_to_correct(text):
    assert kind(text) == "correct"


@pytest.mark.parametrize(
    "text",
    [
        # They name something of their own.
        "Stop the timer.", "Stop the music.", "Pause the music.", "Pause.", "Stop recording.", "Cancel my subscription.",
        "Stop playing this song.", "Cancel the meeting with John.", "Stop at the third slide.", "Freeze the first row.",
        "Wait for the page to load and then click download.", "Wait 5 seconds and refresh.", "Turn on do not disturb.",
        # A new request, or none.
        "Open Gmail.", "Now open Gmail.", "Actually I want to open Gmail.", "Search for honey instead of sugar.",
        "Open the second one, not the first.", "Notice the title.", "Note this down.", "No problem.", "No worries.",
        "No sound is coming.", "No, thank you.", "Nope, that's fine.", "Don't worry about it.", "Don't stop.",
        "I don't know.", "I mean, it's good.", "Not bad.", "But why?", "And tell him I will be late.", "", "…",
        "Okay, no worries go open new tape check the calendars",
    ],
)  # fmt: skip
def test_everything_else_is_left_alone(text):
    assert kind(text) is None


def test_only_a_sentence_that_goes_on_adds_to_a_request():
    assert steering.adds("And tell him I will be late.") and steering.adds("And also add the subject.")
    assert not steering.adds("And you?") and not steering.adds("Android settings") and not steering.adds("Open it and")
