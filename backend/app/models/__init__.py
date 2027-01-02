"""ORM models.

Importing this package registers every table on :data:`Base.metadata`, which is
what Alembic autogenerate and the test fixtures rely on. Add new model modules
to the imports below.
"""

from app.models.activity import Activity, ActivityArchive, Channel
from app.models.agent import Skill
from app.models.agent_flow import AgentFlow, AgentFlowState, AgentTrigger, AgentWorkflow
from app.models.agent_session import (
    AgentFeedEntry,
    AgentFeedKind,
    AgentPrompt,
    AgentPromptKind,
    AgentPromptStatus,
    AgentSession,
    AgentSessionReason,
    AgentSessionState,
    SessionKey,
)
from app.models.api_token import ApiToken, TokenKind
from app.models.base import Base
from app.models.board import BoardColumn
from app.models.device import DevicePlatform, PushDevice
from app.models.doc import Doc, DocSection, DocTopic
from app.models.feature_flag import (
    FeatureFlag,
    FeatureFlagPassword,
    FeatureFlagSession,
    FeatureFlagTarget,
)
from app.models.file import Blob, FileItem, Folder, ItemKind, ItemSource
from app.models.goal import Goal, GoalStatus
from app.models.hook import DeliveryState, Hook, HookDelivery
from app.models.image import DescriptionImage
from app.models.meeting import (
    ChangeStatus,
    LineState,
    Meeting,
    MeetingChange,
    MeetingLine,
    MeetingPerson,
    MeetingPhase,
    MeetingQuestion,
    PauseReason,
    QuestionKind,
    QuestionStatus,
)
from app.models.permission import (
    EVERYONE_ELSE,
    ProjectPermission,
    RoleClearance,
    RoleColumnRule,
)
from app.models.person import Person, PersonKind
from app.models.project import Project, ProjectMember
from app.models.role import ProjectRole
from app.models.server_run import AgentCredential, ProjectServer
from app.models.task import (
    ChecklistState,
    CommentKind,
    Task,
    TaskChecklistItem,
    TaskColumnDueDate,
    TaskComment,
    TaskPriority,
    TaskStatus,
    TaskType,
    TaskWaitingOn,
)
from app.models.team_agent import AgentAbility, AgentRun, AgentRunState, RunPlace, TeamAgent
from app.models.template import TaskTemplate, TemplateStage
from app.models.today import DayPick, Todo, TodoState
from app.models.vault import VaultNode, VaultNodeKind, VaultSecret, VaultTree
from app.models.voice import (
    VoiceDecider,
    VoiceEndReason,
    VoiceKind,
    VoiceProposal,
    VoiceProposalKind,
    VoiceProposalStatus,
    VoiceSession,
)

__all__ = [
    "EVERYONE_ELSE",
    "Activity",
    "ActivityArchive",
    "AgentAbility",
    "AgentCredential",
    "AgentFeedEntry",
    "AgentFeedKind",
    "AgentFlow",
    "AgentFlowState",
    "AgentPrompt",
    "AgentPromptKind",
    "AgentPromptStatus",
    "AgentRun",
    "AgentRunState",
    "AgentSession",
    "AgentSessionReason",
    "AgentSessionState",
    "AgentTrigger",
    "AgentWorkflow",
    "ApiToken",
    "Base",
    "Blob",
    "BoardColumn",
    "ChangeStatus",
    "Channel",
    "ChecklistState",
    "CommentKind",
    "DayPick",
    "DeliveryState",
    "DescriptionImage",
    "DevicePlatform",
    "Doc",
    "DocSection",
    "DocTopic",
    "FeatureFlag",
    "FeatureFlagPassword",
    "FeatureFlagSession",
    "FeatureFlagTarget",
    "FileItem",
    "Folder",
    "Goal",
    "GoalStatus",
    "Hook",
    "HookDelivery",
    "ItemKind",
    "ItemSource",
    "LineState",
    "Meeting",
    "MeetingChange",
    "MeetingLine",
    "MeetingPerson",
    "MeetingPhase",
    "MeetingQuestion",
    "PauseReason",
    "Person",
    "PersonKind",
    "Project",
    "ProjectMember",
    "ProjectPermission",
    "ProjectRole",
    "ProjectServer",
    "PushDevice",
    "QuestionKind",
    "QuestionStatus",
    "RoleClearance",
    "RoleColumnRule",
    "RunPlace",
    "SessionKey",
    "Skill",
    "Task",
    "TaskChecklistItem",
    "TaskColumnDueDate",
    "TaskComment",
    "TaskPriority",
    "TaskStatus",
    "TaskTemplate",
    "TaskType",
    "TaskWaitingOn",
    "TeamAgent",
    "TemplateStage",
    "Todo",
    "TodoState",
    "TokenKind",
    "VaultNode",
    "VaultNodeKind",
    "VaultSecret",
    "VaultTree",
    "VoiceDecider",
    "VoiceEndReason",
    "VoiceKind",
    "VoiceProposal",
    "VoiceProposalKind",
    "VoiceProposalStatus",
    "VoiceSession",
]
