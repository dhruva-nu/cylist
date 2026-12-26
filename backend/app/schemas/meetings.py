"""Meetings: wire shapes."""

from __future__ import annotations

from app.schemas.common import Page
from app.services.commands.meetings import (
    MeetingAnswer as MeetingAnswer,
)
from app.services.commands.meetings import (
    MeetingStart as MeetingStart,
)
from app.services.readmodels.meetings import (
    MeetingChangeRead as MeetingChangeRead,
)
from app.services.readmodels.meetings import (
    MeetingLineRead as MeetingLineRead,
)
from app.services.readmodels.meetings import (
    MeetingQuestionRead as MeetingQuestionRead,
)
from app.services.readmodels.meetings import (
    MeetingRead as MeetingRead,
)
from app.services.readmodels.meetings import (
    MeetingStarted as MeetingStarted,
)


class MeetingPage(Page[MeetingRead]):
    """A page of a project's meetings, newest first."""


class MeetingLinePage(Page[MeetingLineRead]):
    """A page of what was said, in the order it was said."""


class MeetingChangePage(Page[MeetingChangeRead]):
    """A page of what a meeting did, in the order it was heard."""


class MeetingQuestionPage(Page[MeetingQuestionRead]):
    """A page of what a meeting asked, in the order it was heard."""
