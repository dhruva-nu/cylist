"""The off switch, and the settings behind it."""

from __future__ import annotations

import pytest

from app.config import Settings
from tests.voice import API_KEY, GEMINI_KEY, VOICE_KEYS


class TestVoiceEnabled:
    def test_off_unless_configured(self) -> None:
        assert Settings().voice_enabled is False

    def test_on_with_all_four(self) -> None:
        settings = Settings(**VOICE_KEYS)

        assert settings.voice_enabled is True
        assert settings.voice_model == "gemini-3.1-flash-lite"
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
