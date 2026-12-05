from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel as DTO
from pydantic import ConfigDict, Field, StringConstraints, field_validator, model_validator
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field as SqlField

from api.infrastructure.postgres.models import BaseModel

# Counted in Unicode code points; a step's goal and its folded output share this limit.
TEXT_LIMIT = 4000
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=TEXT_LIMIT)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class StrictDTO(DTO):
    model_config = ConfigDict(extra="forbid")


class WorkflowInput(StrictDTO):
    key: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
    label: Name
    description: Text
    type: Literal["text", "number", "boolean", "file"] = "text"
    required: bool = True


def default_capabilities() -> list[Literal["reasoning", "business_action", "native_command"]]:
    return ["reasoning"]


def default_destinations() -> list[Literal["web"]]:
    return ["web"]


StepType = Literal["agent", "approval"]
StepDecision = Literal["approve", "request_changes", "reject"]
# Approve is always offered; an Approval step that could never let the run continue would only stop it.
ALL_DECISIONS: tuple[StepDecision, ...] = ("approve", "request_changes", "reject")


class WorkflowStep(StrictDTO):
    id: UUID
    name: Name
    # An Agent step is run by the run's Agent; an Approval step waits for a person instead.
    type: StepType = "agent"
    # For an Approval step, what the person deciding should check.
    goal: Text
    # Retain criteria on historical snapshots; new steps need only a goal.
    completion_criteria: Text | None = None
    # Only on versions saved before a step's output became part of its goal; saving folds it in.
    artifact_description: Text | None = None
    required_capabilities: list[Literal["reasoning", "business_action", "native_command"]] = Field(
        default_factory=default_capabilities, min_length=1, max_length=3
    )
    # The decisions the person at an Approval step may make; absent means all of them.
    allowed_decisions: list[StepDecision] | None = None

    @model_validator(mode="after")
    def approval_steps_have_only_instructions(self) -> WorkflowStep:
        if self.type == "approval" and (self.completion_criteria or self.artifact_description):
            raise ValueError("An Approval step has only its instructions; it has no criteria or output description")
        if self.type == "agent" and self.allowed_decisions is not None:
            raise ValueError("Only an Approval step has allowed decisions")
        if self.type == "approval":
            chosen = set(self.allowed_decisions or ALL_DECISIONS)
            if "approve" not in chosen:
                raise ValueError("An Approval step always allows Approve")
            # Stored in a fixed order so equal choices save as equal snapshots.
            self.allowed_decisions = [decision for decision in ALL_DECISIONS if decision in chosen]
        return self


class WorkflowDraft(StrictDTO):
    schema_version: Literal[1] = 1
    name: Name
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] = ""
    steps: list[WorkflowStep] = Field(min_length=1, max_length=50)
    inputs: list[WorkflowInput] = Field(default_factory=list, max_length=30)
    # Other destinations require notification capability, delivered in a later slice.
    review_destination: Literal["web"] = "web"

    @model_validator(mode="before")
    @classmethod
    def discard_legacy_final_description(cls, value: Any) -> Any:
        if isinstance(value, dict):
            return {key: item for key, item in value.items() if key != "final_artifact_description"}
        return value

    @field_validator("steps")
    @classmethod
    def unique_step_ids(cls, steps: list[WorkflowStep]) -> list[WorkflowStep]:
        _require_unique([str(step.id) for step in steps], "Steps", "id")
        return steps

    @field_validator("steps")
    @classmethod
    def approval_steps_follow_agent_steps(cls, steps: list[WorkflowStep]) -> list[WorkflowStep]:
        """Requesting changes reruns the step before an Approval step, so that step is always an Agent step."""
        for index, step in enumerate(steps):
            if step.type != "approval":
                continue
            if index == 0:
                raise ValueError("Step 1 is an Approval step; an Approval step must follow an Agent step")
            if steps[index - 1].type == "approval":
                raise ValueError(
                    f"Steps {index} and {index + 1} are both Approval steps; an Approval step must follow an Agent step"
                )
        return steps

    @field_validator("inputs")
    @classmethod
    def unique_input_keys(cls, inputs: list[WorkflowInput]) -> list[WorkflowInput]:
        _require_unique([item.key for item in inputs], "Inputs", "key")
        return inputs


def snapshot_of(draft: WorkflowDraft) -> dict[str, Any]:
    """The stored form of a draft. Agent steps are stored without a type, as before Approval steps
    existed, so a version without Approval steps stays readable by an API that predates them."""
    snapshot = draft.model_dump(mode="json")
    for step in snapshot["steps"]:
        if step.get("type") == "agent":
            del step["type"]
            del step["allowed_decisions"]
    return snapshot


def allowed_decisions(step: dict[str, Any]) -> list[StepDecision]:
    """What the person at a stored Approval step may decide; versions saved before the choice allow all."""
    return list(step.get("allowed_decisions") or ALL_DECISIONS)


def is_approval(step: dict[str, Any]) -> bool:
    """Whether a stored step waits for a person rather than running in the Agent."""
    return step.get("type") == "approval"


def _require_unique(values: list[str], noun: str, attribute: str) -> None:
    first: dict[str, int] = {}
    for index, value in enumerate(values, start=1):
        if value in first:
            raise ValueError(f"{noun} {first[value]} and {index} share the {attribute} {value!r}; each must be unique")
        first[value] = index


SlackUserId = Annotated[str, StringConstraints(pattern=r"^[UW][A-Z0-9]{2,31}$")]
SlackTeamId = Annotated[str, StringConstraints(pattern=r"^[TE][A-Z0-9]{2,31}$")]


# Who gets approval requests: one chosen Slack user, or whoever started the run, through their Slack Link.
ApprovalNoticeRecipient = Literal["slack_user", "run_initiator"]


class ApprovalNotice(StrictDTO):
    """Send approval requests: a Slack direct message when a step's command needs a decision or a
    run waits at an Approval step. It only links to the run; the decision is made on the web."""

    enabled: bool = False
    platform: Literal["slack"] = "slack"
    recipient: ApprovalNoticeRecipient = "slack_user"
    # The chosen user; kept while the run's initiator is the recipient, but not used.
    slack_user_id: SlackUserId | None = None
    # The name shown when the user was chosen; Slack names change, the ID does not.
    slack_user_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)] | None = None
    # The Slack workspace (team) the user was chosen from.
    slack_team_id: SlackTeamId | None = None

    @model_validator(mode="after")
    def enabled_needs_a_recipient(self) -> ApprovalNotice:
        if (
            self.enabled
            and self.recipient == "slack_user"
            and (self.slack_user_id is None or self.slack_team_id is None)
        ):
            raise ValueError("Choose the Slack user who receives approval requests before turning them on")
        if (self.slack_user_id is None) != (self.slack_team_id is None):
            raise ValueError("A Slack user is chosen together with the workspace they belong to")
        return self


class ApprovalNoticeRead(DTO):
    enabled: bool
    platform: Literal["slack"]
    # Only for those who may change the workflow; others see whether it is on.
    recipient: ApprovalNoticeRecipient | None = None
    slack_user_id: str | None = None
    slack_user_name: str | None = None
    slack_team_id: str | None = None


class WorkflowCreate(StrictDTO):
    draft: WorkflowDraft
    # Preselected when a run starts; the person starting it may choose another Agent.
    default_agent_id: UUID | None = None
    approval_notice: ApprovalNotice | None = None


class AgentWorkflowCreate(StrictDTO):
    """A workflow an Agent proposes for the Member it is chatting with; once they confirm it, it is
    saved as theirs with that Agent as its default Agent."""

    draft: WorkflowDraft
    # The Agent's id for this proposal: asking again with it returns the same proposal.
    client_request_id: UUID | None = None


class WorkflowUpdate(StrictDTO):
    """Changes what is not versioned; a field left out keeps its value."""

    expected_revision: int = Field(ge=1)
    default_agent_id: UUID | None = None
    approval_notice: ApprovalNotice | None = None


class WorkflowVersionCreate(StrictDTO):
    expected_revision: int = Field(ge=1)
    draft: WorkflowDraft


class WorkflowArchive(StrictDTO):
    expected_revision: int = Field(ge=1)


APPROVAL_NOTICE_CHECK = (
    "NOT approval_notice_enabled OR (approval_notice_platform = 'slack' "
    "AND (approval_notice_recipient = 'run_initiator' "
    "OR (approval_notice_user_id IS NOT NULL AND approval_notice_team_id IS NOT NULL)))"
)
APPROVAL_NOTICE_RECIPIENT_CHECK = "approval_notice_recipient IN ('slack_user','run_initiator')"


class Workflow(BaseModel, table=True):
    __tablename__: str = "workflow"
    __table_args__ = (
        sa.CheckConstraint("revision >= 1", name="ck_workflow_revision"),
        sa.CheckConstraint(APPROVAL_NOTICE_CHECK, name="ck_workflow_approval_notice"),
        sa.CheckConstraint(APPROVAL_NOTICE_RECIPIENT_CHECK, name="ck_workflow_approval_notice_recipient"),
    )
    organization_id: UUID = SqlField(foreign_key="organization.id", ondelete="CASCADE", index=True)
    created_by_membership_id: UUID | None = SqlField(
        default=None, foreign_key="user_organization.id", ondelete="SET NULL"
    )
    default_agent_id: UUID | None = SqlField(default=None, foreign_key="agent.id", ondelete="SET NULL")
    revision: int = SqlField(default=1, nullable=False)
    # Send approval requests (see ApprovalNotice); off by default.
    approval_notice_enabled: bool = SqlField(
        default=False, sa_column=sa.Column(sa.Boolean(), nullable=False, server_default=sa.false())
    )
    approval_notice_platform: str | None = SqlField(default=None, max_length=32)
    approval_notice_recipient: str = SqlField(
        default="slack_user",
        sa_column=sa.Column(sa.String(32), nullable=False, server_default="slack_user"),
    )
    approval_notice_user_id: str | None = SqlField(default=None, max_length=32)
    approval_notice_user_name: str | None = SqlField(default=None, max_length=255)
    approval_notice_team_id: str | None = SqlField(default=None, max_length=32)
    archived_at: datetime | None = SqlField(default=None, sa_column=sa.Column(sa.DateTime(timezone=True)))


class WorkflowVersion(BaseModel, table=True):
    __tablename__: str = "workflow_version"
    __table_args__ = (
        sa.UniqueConstraint("workflow_id", "number", name="uq_workflow_version_number"),
        sa.CheckConstraint("number >= 1", name="ck_workflow_version_number"),
    )
    workflow_id: UUID = SqlField(foreign_key="workflow.id", ondelete="CASCADE", index=True)
    number: int = SqlField(nullable=False)
    snapshot: dict[str, Any] = SqlField(sa_column=sa.Column(JSONB, nullable=False))
    created_by_user_id: UUID | None = SqlField(default=None, foreign_key="user.id", ondelete="SET NULL")


class WorkflowVersionRead(DTO):
    id: UUID
    number: int
    created_at: datetime
    created_by_user_id: UUID | None
    draft: WorkflowDraft


class WorkflowVersionSummaryRead(DTO):
    """List projection of a saved version: enough for a card, never the full snapshot."""

    id: UUID
    number: int
    created_at: datetime
    created_by_user_id: UUID | None
    name: str
    description: str
    step_count: int
    input_count: int


class WorkflowCreatorRead(DTO):
    membership_id: UUID
    user_id: UUID | None
    name: str | None


class WorkflowSummaryRead(DTO):
    id: UUID
    created_by: WorkflowCreatorRead | None
    # Null when unset, archived, or not readable by the caller.
    default_agent_id: UUID | None
    default_agent_name: str | None = None
    # Runs the caller can read, counted as the run lists count them.
    run_count: int = 0
    revision: int
    archived_at: datetime | None
    version: WorkflowVersionSummaryRead
    allowed_actions: list[Literal["save_version", "archive"]]
    execution_available: bool = False


class WorkflowRead(DTO):
    id: UUID
    created_by: WorkflowCreatorRead | None
    # Null when unset, archived, or not readable by the caller.
    default_agent_id: UUID | None
    approval_notice: ApprovalNoticeRead
    revision: int
    archived_at: datetime | None
    version: WorkflowVersionRead
    allowed_actions: list[Literal["save_version", "archive"]]
    execution_available: bool = False


class AgentWorkflowRead(WorkflowRead):
    """A workflow as an Agent reads it for the Member it is chatting with, with the page to share."""

    # /dashboard/{organization_id}/workflows?workflow={id}, and that page under WEB_APP_URL.
    page_path: str
    page_url: str


class WorkflowCapabilitiesRead(DTO):
    # Always true: workflows are on for every installation. Kept for clients that read it.
    authoring: bool = True
    execution: bool = False
    review_destinations: list[Literal["web"]] = Field(default_factory=default_destinations)
