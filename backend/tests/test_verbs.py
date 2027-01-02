"""The vocabulary of the audit trail."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from app.auth.principal import BY_VOICE, Via, in_meeting
from app.models.activity import Activity, Channel, EntityType, Verb
from app.services.activity import wording
from app.services.hooks import EVENTS


def _entry(verb: Verb) -> Activity:
    return Activity(
        actor_label="Aditi K",
        channel=Channel.WEB,
        verb=verb,
        entity_type=EntityType.TASK,
        payload={},
    )


def _done(verb: Verb, payload: dict[str, Any], via: Via) -> str:
    entry = _entry(verb)
    entry.payload = {**payload, "via": via.recorded()}
    return wording.describe(entry)


class TestHowItWasDone:
    """AC16's and AC33's wording. By hand is the ordinary case and says nothing."""

    @pytest.mark.parametrize(
        ("verb", "payload", "said"),
        [
            (Verb.TASK_CREATED, {}, "Created this task by voice."),
            (
                Verb.TASK_STATUS_CHANGED,
                {"to": "blocked", "reason": "Finance has not replied."},
                "Status blocked — Finance has not replied, by voice.",
            ),
            (Verb.TASK_COMMENTED, {"comment": "Works."}, "Commented: “Works.”, by voice."),
        ],
    )
    def test_by_voice(self, verb: Verb, payload: dict[str, Any], said: str) -> None:
        assert _done(verb, payload, BY_VOICE) == said

    def test_in_a_meeting_by_the_name_it_had(self) -> None:
        via = in_meeting(uuid4(), "Platform sync")

        assert _done(Verb.TASK_CREATED, {}, via) == (
            "Created this task in the meeting 'Platform sync'."
        )

    @pytest.mark.parametrize("verb", list(Verb))
    def test_every_verb_can_say_it(self, verb: Verb) -> None:
        assert _done(verb, {}, BY_VOICE).endswith(" by voice.")

    def test_a_payload_nobody_understands_is_left_alone(self) -> None:
        entry = _entry(Verb.TASK_CREATED)
        entry.payload = {"via": "telepathy"}
        assert wording.describe(entry) == "Created this task."


class TestVerbs:
    @pytest.mark.parametrize("verb", list(Verb))
    def test_every_verb_has_a_sentence_of_its_own(self, verb: Verb) -> None:
        """A verb nobody worded would read as its last word — "Deleted." — in a history."""
        assert wording.is_worded(verb)
        assert wording.describe(_entry(verb))

    def test_a_verb_is_its_member_name(self) -> None:
        """Written once and spelt the same way everywhere, so nothing is looked up by guess."""
        assert all(verb.name == verb.value.upper().replace(".", "_") for verb in Verb)

    def test_the_hook_catalogue_offers_only_verbs_the_trail_records(self) -> None:
        assert set(EVENTS) <= {verb.value for verb in Verb} | {"hook.test"}
