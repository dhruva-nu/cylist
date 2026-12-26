"""Voice sessions: wire shapes."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from app.models.voice import VoiceKind
from app.schemas.common import Schema


class LiveMeeting(Schema):
    id: UUID
    title: str | None = Field(description="Null when the meeting has since been deleted.")


class LiveVoiceSession(Schema):
    """The voice session the caller is in, whichever tab it was started from."""

    id: UUID
    kind: VoiceKind
    started_at: datetime
    project_id: UUID | None = Field(description="The meeting's project; null for board voice.")
    meeting: LiveMeeting | None = Field(description="Null for board voice.")


class VoiceStatus(Schema):
    enabled: bool = Field(
        description=(
            "Whether the caller can use voice here: this server has its keys, and the caller "
            "is a person rather than the bootstrap session. While false, offer none of it."
        )
    )
    live: LiveVoiceSession | None = Field(
        description=(
            "Starting board voice ends a live `board` session. A live `meeting` refuses it."
        )
    )


class BoardVoiceStart(BaseModel):
    tz: str = Field(
        max_length=64,
        description='The browser\'s IANA time zone, which "today" and "Tuesday" are read in.',
        examples=["Asia/Kolkata"],
    )


class VoiceSessionStarted(Schema):
    id: UUID = Field(description="Cylist's id for the session. End it with this.")
    kind: VoiceKind
    started_at: datetime
    connect: dict[str, Any] = Field(
        description=(
            "What Voqalize answered, to hand to its browser client as it is: "
            "`webrtc_request_params`, `ice_config` and its own `session_id`. Holds a "
            "short-lived token for this session alone; do not store or log it."
        )
    )


class VoiceChangeOutcome(StrEnum):
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"
    STALE = "stale"


class VoiceChangeDecided(Schema):
    """How a change that was read back ended, which need not be how it was asked to."""

    id: UUID
    outcome: VoiceChangeOutcome = Field(
        description=(
            "`confirmed`: it was made. `cancelled`: it was dropped, and nothing was written. "
            "`stale`: what was read back had stopped being true, and nothing was written; "
            "the voice asks again if there is still something to ask."
        )
    )
