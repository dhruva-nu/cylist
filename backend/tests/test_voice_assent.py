"""What counts as a yes. Everything else must not."""

from __future__ import annotations

import pytest

from app.voice.board.assent import Reply, pressed_the_button, reply


@pytest.mark.parametrize(
    "said",
    [
        "Yes.",
        "yes",
        "Yeah, do it.",
        "Yep!",
        "Yes, please.",
        "Um, yes.",
        "Okay, go ahead.",
        "Sure.",
        "Yes yes yes",
        "That's right.",
        "That\N{RIGHT SINGLE QUOTATION MARK}s right",
        "Yes, move it.",
        "Confirm.",
    ],
)
def test_a_yes(said: str) -> None:
    assert reply(said, "move") is Reply.YES


@pytest.mark.parametrize(
    "said",
    [
        "No.",
        "Nope",
        "No, thanks.",
        "Cancel.",
        "cancel that please",
        "Never mind.",
        "Don't.",
        "No, don't do it",
        "Stop!",
        "Forget it",
        "Oh no",
    ],
)
def test_a_no(said: str) -> None:
    assert reply(said, "move") is Reply.NO


@pytest.mark.parametrize("said", ["", "Um.", "Okay.", "Mhm", "Yes?", "What?", "Say that again."])
def test_nothing_to_go_on(said: str) -> None:
    assert reply(said, "move") is Reply.AGAIN


@pytest.mark.parametrize(
    "said",
    [
        "Yes, but make it Review.",
        "Yes, and comment that it is done.",
        "No, move it to Review.",
        "Yes no",
        "No, yes",
        "Not yes",
        "Yes, move CYL-1 to Done.",
        "Is that a yes",
        "Yesterday.",
        "Yes, delete it.",
        "He said yes",
        "What's blocked?",
        "Yes if Rahul agrees",
        "Don't, yes",
        "Do it tomorrow",
        "Yes to the other one",
        "I pressed the button.",
        "Yeah, no.",
        "Yes, लेकिन नहीं",
        "Yes, но не сейчас",
        "Yes, 但是",
        "Yeah, right.",
        "Is that a yes?",
        "Sure, whatever, what's blocked?",
        "Okay, so where were we?",
        "Yes, tomorrow.",
        "I'd say yes",
        "Do it now.",
    ],
)
def test_neither(said: str) -> None:
    assert reply(said, "move") is Reply.SOMETHING_ELSE


def test_a_yes_that_names_another_kind_of_change_is_not_one() -> None:
    assert reply("Yes, send it.", "answer_agent") is Reply.YES
    assert reply("Yes, send it.", "move") is Reply.SOMETHING_ELSE
    assert reply("Move it.", "comment") is Reply.SOMETHING_ELSE


def test_unblocking_can_be_agreed_to_by_name() -> None:
    assert reply("Yes, unblock it.", "unblock") is Reply.YES
    assert reply("Unblock it.", "move") is Reply.SOMETHING_ELSE


def test_the_button() -> None:
    assert pressed_the_button("I pressed the button.")
    assert not pressed_the_button("I pressed the button, yes.")
