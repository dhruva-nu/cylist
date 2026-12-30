"""The off switch, and the settings behind it."""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from app.config import Settings
from app.models.voice import VoiceKind
from app.voice import worker
from tests.voice import API_KEY, GEMINI_KEY, VOICE_KEYS


class TestVoiceEnabled:
    def test_off_unless_configured(self) -> None:
        assert Settings().voice_enabled is False

    def test_on_with_all_four(self) -> None:
        settings = Settings(**VOICE_KEYS)

        assert settings.voice_enabled is True
        assert settings.voice_model == "gemini-3.1-flash-lite"
        assert settings.voice_meeting_model == "gemini-2.5-flash"
        assert settings.meeting_line_retention_days == 90

    @pytest.mark.parametrize("missing", sorted(VOICE_KEYS))
    @pytest.mark.parametrize("blank", ["", " \n"])
    def test_off_with_any_one_missing(self, missing: str, blank: str) -> None:
        assert Settings(**{**VOICE_KEYS, missing: blank}).voice_enabled is False

    def test_read_from_the_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The names a deployment's secret has to use."""
        for name, value in VOICE_KEYS.items():
            monkeypatch.setenv(f"CYLIST_{name.upper()}", f"{value}\n")

        assert Settings().voice_enabled is True

    @pytest.mark.parametrize("address", ["https://relay.example.test/agent", "relay", "wss://"])
    def test_a_relay_address_that_cannot_be_dialled_is_refused(self, address: str) -> None:
        with pytest.raises(ValueError, match="not a WebSocket address"):
            Settings(**{**VOICE_KEYS, "voqalize_cortex_url": address})

    def test_printing_the_settings_shows_neither_key(self) -> None:
        shown = repr(Settings(**VOICE_KEYS))

        assert API_KEY not in shown
        assert GEMINI_KEY not in shown


def test_each_kind_of_session_is_read_by_its_own_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """Meetings are tried out on one model and conversation on another, so
    neither may quietly run on the other's."""
    asked: dict[str, str] = {}
    monkeypatch.setattr(
        worker, "GeminiReader", lambda client, model: asked.setdefault("meeting", model)
    )
    monkeypatch.setattr(
        worker,
        "BoardBrain",
        lambda call, *, client, model, backup, library: asked.update(board=model, backup=backup),
    )

    brains = worker.brains_for(
        Settings(
            **VOICE_KEYS,
            voice_model="talks",
            voice_backup_model="covers",
            voice_meeting_model="listens",
        )
    )
    brains[VoiceKind.BOARD](Mock())

    assert asked == {"meeting": "listens", "board": "talks", "backup": "covers"}
