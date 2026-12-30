from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from api.domains.communications.models import CommunicationErrorDetails
from api.domains.egress.models import NetworkAccessMode
from api.domains.events.models import EventScope
from api.domains.events.registry import DomainEventDefinition, DomainEventRegistry
from api.domains.llm_providers.models import MAX_MODEL_ID_LENGTH, OrganizationAccess

ORGANIZATION_ROLE_CHANGED = "organization.role.changed"
AGENT_ACCESS_GRANTED = "agent.access.granted"
AGENT_ACCESS_REVOKED = "agent.access.revoked"
AGENT_GENERAL_ACCESS_CHANGED = "agent.general_access.changed"
AGENT_CREATED = "agent.created"
AGENT_STARTED = "agent.started"
AGENT_STOPPED = "agent.stopped"
AGENT_FAILED = "agent.failed"
AGENT_CRASHED = "agent.crashed"
AGENT_TEMPLATE_OVERRIDE_DRAFT_SAVED = "agent.template_override.draft_saved"
AGENT_TEMPLATE_OVERRIDE_PUBLISHED = "agent.template_override.published"
AGENT_TEMPLATE_OVERRIDE_SELECTED = "agent.template_override.selected"
AGENT_UPDATED = "agent.updated"
AGENT_DELETED = "agent.deleted"
AGENT_RESTORE_POINT_CREATED = "agent.restore_point.created"
AGENT_RESTORE_POINT_RESTORED = "agent.restore_point.restored"
AGENT_RESTORE_POINT_DELETED = "agent.restore_point.deleted"
AGENT_MANAGED_UPDATE_BACKUP_SKIPPED = "agent.managed_update.backup_skipped"
AGENT_SECRET_ADDED = "agent.secret.added"
AGENT_SECRET_UPDATED = "agent.secret.updated"
AGENT_SECRET_REMOVED = "agent.secret.removed"
AGENT_WEBHOOK_CREATED = "agent_webhook.created"
AGENT_WEBHOOK_ROTATED = "agent_webhook.rotated"
AGENT_WEBHOOK_RETIRED = "agent_webhook.retired"
AGENT_MEMORY_ENABLED = "agent.memory.enabled"
AGENT_MEMORY_DISABLED = "agent.memory.disabled"
AGENT_MEMORY_GRANT_CREATED = "agent.memory_grant.created"
AGENT_MEMORY_GRANT_REVOKED = "agent.memory_grant.revoked"
AGENT_FILE_SYNC_ENABLED = "agent.file_sync.enabled"
AGENT_FILE_SYNC_DISABLED = "agent.file_sync.disabled"
SHARED_TRANSCRIPT_CREATED = "shared_transcript.created"
SHARED_TRANSCRIPT_REVOKED = "shared_transcript.revoked"
SHARED_TRANSCRIPT_TAKEN_DOWN = "shared_transcript.taken_down"
SHARED_TRANSCRIPT_RESTORED = "shared_transcript.restored"
PLAYBOOK_EXTRACTION_REQUESTED = "playbook.extraction.requested"
TEMPLATE_CREATED = "template.created"
TEMPLATE_UPDATED = "template.updated"
TEMPLATE_DELETED = "template.deleted"
ORGANIZATION_MODEL_ALLOWLIST_CHANGED = "organization.model_allowlist.changed"
ORGANIZATION_AGENT_SETTINGS_CHANGED = "organization.agent_settings.changed"
ORGANIZATION_ANOMALY_DETECTION_CHANGED = "organization.anomaly_detection.changed"
ORGANIZATION_ANOMALY_ALERTS_CHANGED = "organization.anomaly_alerts.changed"
ORGANIZATION_NETWORK_ACCESS_CHANGED = "organization.network_access.changed"
ORGANIZATION_VALUE_SETTINGS_CHANGED = "organization.value_settings.changed"
ORGANIZATION_CREATED = "organization.created"
ORGANIZATION_UPDATED = "organization.updated"
ORGANIZATION_DELETED = "organization.deleted"
ORGANIZATION_MEMBER_ADDED = "organization.member.added"
ORGANIZATION_MEMBER_REMOVED = "organization.member.removed"
ORGANIZATION_OWNERSHIP_TRANSFERRED = "organization.ownership_transferred"
# No longer emitted: the setting was removed. Registered so stored events and audit records still resolve.
PLATFORM_WORKFLOW_AUTHORING_CHANGED = "platform.workflow_authoring.changed"
PLATFORM_MEMORY_MODEL_CHANGED = "platform.memory_model.changed"
PLATFORM_PLAYBOOK_MODEL_CHANGED = "platform.playbook_model.changed"
PLATFORM_DEFAULT_MODEL_CHANGED = "platform.default_model.changed"
PLATFORM_DECISION_MODEL_CHANGED = "platform.decision_model.changed"
PLATFORM_ANOMALY_DETECTION_CHANGED = "platform.anomaly_detection.changed"
PLATFORM_IDLE_AUTOSTOP_CHANGED = "platform.idle_autostop.changed"
# A platform volume, or a node's disk, reached a higher level than last alerted (AF-544).
PLATFORM_VOLUME_NEARLY_FULL = "platform.volume.nearly_full"
# The leftover cleanup removed a deleted Agent's Kubernetes objects.
PLATFORM_AGENT_LEFTOVERS_REMOVED = "platform.agent_leftovers.removed"
PLATFORM_LLM_PROVIDER_CREATED = "platform.llm_provider.created"
PLATFORM_LLM_PROVIDER_CHANGED = "platform.llm_provider.changed"
PLATFORM_LLM_PROVIDER_DELETED = "platform.llm_provider.deleted"
PLATFORM_LLM_PROVIDER_MODELS_CHANGED = "platform.llm_provider.models_changed"
PLATFORM_LLM_PROVIDER_ORGANIZATIONS_CHANGED = "platform.llm_provider.organizations_changed"
PLATFORM_LLM_PROVIDER_PLATFORM_FEATURES_CHANGED = "platform.llm_provider.platform_features_changed"
PLATFORM_USER_PRIVILEGE_GRANTED = "platform.user_privilege.granted"
PLATFORM_USER_PRIVILEGE_REVOKED = "platform.user_privilege.revoked"
PLATFORM_USER_VIEWER_GRANTED = "platform.user_viewer.granted"
PLATFORM_USER_VIEWER_REVOKED = "platform.user_viewer.revoked"
PLATFORM_RESOURCE_LIMITS_CHANGED = "platform.resource_limits.changed"
PLATFORM_AGENT_SIZE_CREATED = "platform.agent_size.created"
PLATFORM_AGENT_SIZE_CHANGED = "platform.agent_size.changed"
PLATFORM_AGENT_SIZE_DELETED = "platform.agent_size.deleted"
PLATFORM_AGENT_STORAGE_SIZE_CREATED = "platform.agent_storage_size.created"
PLATFORM_AGENT_STORAGE_SIZE_CHANGED = "platform.agent_storage_size.changed"
PLATFORM_AGENT_STORAGE_SIZE_DELETED = "platform.agent_storage_size.deleted"
PLATFORM_TIER_CREATED = "platform.tier.created"
PLATFORM_TIER_CHANGED = "platform.tier.changed"
PLATFORM_TIER_DELETED = "platform.tier.deleted"
PLATFORM_TRIAL_SETTINGS_CHANGED = "platform.trial_settings.changed"
PLATFORM_BILLING_SETTINGS_CHANGED = "platform.billing_settings.changed"
PLATFORM_CREDIT_PURCHASE_UNAPPLIED = "platform.credit_purchase.unapplied"
PLATFORM_ORGANIZATION_SETTINGS_CHANGED = "platform.organization_settings.changed"
API_KEY_CREATED = "api_key.created"
API_KEY_REVOKED = "api_key.revoked"
CONNECTED_APP_AUTHORIZED = "connected_app.authorized"
CONNECTED_APP_REVOKED = "connected_app.revoked"
USER_LOGGED_IN = "user.logged_in"
USER_SIGNED_UP = "user.signed_up"
USER_ONBOARDING_COMPLETED = "user.onboarding.completed"
TELEGRAM_ACCOUNT_LINKED = "telegram.account.linked"
TELEGRAM_ACCOUNT_UNLINKED = "telegram.account.unlinked"
TELEGRAM_FIRST_MESSAGE_RECEIVED = "telegram.first_message.received"
COMMUNICATION_CONNECTION_CREATED = "communication.connection.created"
COMMUNICATION_CONNECTION_HEALTH_CHANGED = "communication.connection.health.changed"
COMMUNICATION_CONNECTION_RECONNECT_REQUESTED = "communication.connection.reconnect.requested"
COMMUNICATION_DELIVERY_DEAD_LETTERED = "communication.delivery.dead_lettered"
COMMUNICATION_DELIVERY_RETRY_REQUESTED = "communication.delivery.retry.requested"
COMMUNICATION_DELIVERY_RECOVERED = "communication.delivery.recovered"
ORGANIZATION_LLM_BUDGET_THRESHOLD_REACHED = "organization.llm_budget.threshold_reached"
ORGANIZATION_LLM_BUDGET_EXHAUSTED = "organization.llm_budget.exhausted"
ORGANIZATION_LLM_BUDGET_CHANGED = "organization.llm_budget.changed"
ORGANIZATION_TRIAL_ENDED = "organization.trial.ended"
ORGANIZATION_AGENT_SIZES_CHANGED = "organization.agent_sizes.changed"
AGENT_AGENT_SIZE_CHANGED = "agent.agent_size.changed"
ORGANIZATION_AGENT_STORAGE_SIZES_CHANGED = "organization.agent_storage_sizes.changed"
AGENT_AGENT_STORAGE_SIZE_CHANGED = "agent.agent_storage_size.changed"
AGENT_BROWSER_CHANGED = "agent.browser.changed"
AGENT_LISTEN_IN_TOOLS_CHANGED = "agent.listen_in_tools.changed"
ORGANIZATION_TRIAL_EXPIRED = "organization.trial.expired"
ORGANIZATION_AGENT_LIMIT_CHANGED = "organization.agent_limit.changed"
ORGANIZATION_BOT_LIMIT_CHANGED = "organization.bot_limit.changed"
ORGANIZATION_TIER_CHANGED = "organization.tier.changed"
ORGANIZATION_TIER_HOLDS_CHANGED = "organization.tier_holds.changed"
ORGANIZATION_SUBSCRIPTION_STARTED = "organization.subscription.started"
ORGANIZATION_SUBSCRIPTION_CHANGED = "organization.subscription.changed"
ORGANIZATION_SUBSCRIPTION_RENEWED = "organization.subscription.renewed"
ORGANIZATION_SUBSCRIPTION_ENDED = "organization.subscription.ended"
AGENT_LLM_BUDGET_CHANGED = "agent.llm_budget.changed"
AGENT_ANOMALY_OVERRIDE_CHANGED = "agent.anomaly_override.changed"
AGENT_ANOMALY_ACKNOWLEDGED = "agent.anomaly.acknowledged"
AGENT_ANOMALY_RESOLVED = "agent.anomaly.resolved"
AGENT_QUARANTINED = "agent.quarantined"
AGENT_QUARANTINE_RELEASED = "agent.quarantine_released"
AGENT_LLM_BUDGET_THRESHOLD_REACHED = "agent.llm_budget.threshold_reached"
AGENT_LLM_BUDGET_EXHAUSTED = "agent.llm_budget.exhausted"
# An Agent's volume reached a higher level than last alerted (AF-543).
AGENT_VOLUME_NEARLY_FULL = "agent.volume.nearly_full"
ORGANIZATION_MCP_SERVER_CREATED = "organization.mcp_server.created"
ORGANIZATION_MCP_SERVER_UPDATED = "organization.mcp_server.updated"
ORGANIZATION_MCP_SERVER_DELETED = "organization.mcp_server.deleted"
AGENT_ANOMALY_FLAGGED = "agent.anomaly.flagged"

SECURITY_AUDIT_HANDLER = "security_audit.projection"
AGENT_LIFECYCLE_EMAIL_HANDLER = "agent.lifecycle_email.notification"
AGENT_FAILURE_EMAIL_HANDLER = "agent.failure_email.notification"
ORGANIZATION_LLM_BUDGET_EMAIL_HANDLER = "organization.llm_budget_email.notification"
ORGANIZATION_TRIAL_EXPIRY_HANDLER = "organization.trial_expiry.projection"
AGENT_LLM_BUDGET_EMAIL_HANDLER = "agent.llm_budget_email.notification"
AGENT_VOLUME_EMAIL_HANDLER = "agent.volume_email.notification"
PLATFORM_VOLUME_EMAIL_HANDLER = "platform.volume_email.notification"
AGENT_ANOMALY_ALERT_EMAIL_HANDLER = "agent.anomaly_alert_email.notification"
AGENT_ANOMALY_QUARANTINE_HANDLER = "agent.anomaly_quarantine.action"
PRODUCT_ANALYTICS_HANDLER = "product_analytics.posthog"
WORKFLOW_RUN_CHANGED = "workflow.run.changed"
WORKFLOW_CONTROLLER_HANDLER = "workflow.controller"
# Posts news of a run started from an Agent's chat back into that chat.
WORKFLOW_CHAT_NEWS_HANDLER = "workflow.chat_news"
WORKFLOW_APPROVAL_NOTICE_HANDLER = "workflow.approval_notice"
MAX_LISTED_MODEL_IDS = 20
MAX_LISTED_ORGANIZATION_IDS = 20
MAX_LISTED_DOMAINS = 20

ModelId = Annotated[str, StringConstraints(max_length=MAX_MODEL_ID_LENGTH)]


class WorkflowRunChangedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: UUID
    revision: int
    state: str


class PlatformWorkflowAuthoringChangedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    previous: bool
    current: bool
    actor_display: str
    subject_display: str


class PlatformMemoryModelChangedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    previous: str
    current: str
    actor_display: str
    subject_display: str


class OrganizationRoleChangedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    membership_id: UUID
    user_id: UUID | None
    previous_role: str
    new_role: str
    actor_display: str
    subject_display: str


class AgentAccessGrantedPayload(BaseModel):
    """subject_display names the Agent (the event's Subject); member_display is a
    write-time snapshot of the target member's name/email, since membership_id alone
    can't be resolved to a human-readable identity once the membership or user is
    later deleted (records must survive that per the retention ADR).

    previous_access_role_id is set when this event represents a role change for a
    member who already had direct access (None means a brand-new grant) — reusing
    "granted" rather than adding a third event type, since both cases converge on
    the same "member has this access role now" fact."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    membership_id: UUID
    access_role_id: UUID
    previous_access_role_id: UUID | None = None
    actor_display: str
    subject_display: str
    member_display: str


class AgentAccessRevokedPayload(BaseModel):
    """See AgentAccessGrantedPayload — same subject_display/member_display split."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    membership_id: UUID
    previous_access_role_id: UUID
    actor_display: str
    subject_display: str
    member_display: str


class AgentGeneralAccessChangedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    previous_access_role_id: UUID | None
    new_access_role_id: UUID | None
    actor_display: str
    subject_display: str


class AgentCreatedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    agent_name: str
    created_by_user_id: UUID | None
    runtime: str


class AgentLifecyclePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    agent_name: str
    previous_status: str
    new_status: str
    runtime: str
    # Set only on a stop made by idle autostop: the Organization's idle window, in days, that
    # the Agent went unused for. Optional in version 1, so events recorded before it stay valid.
    idle_days: int | None = None
    # Set only on a stop a person asked for with the Stop action, not one made to restart or
    # move the Agent. Optional in version 1, so events recorded before it stay valid.
    requested: bool | None = None


class AgentFailedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    agent_name: str
    runtime: str
    failure_code: str
    send_email: bool


class AgentCrashedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    agent_name: str
    runtime: str
    crash_reason: str
    send_email: bool


class AgentTemplateOverrideDraftSavedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    draft_id: UUID
    template_name: str
    created: bool
    actor_display: str
    subject_display: str


class AgentUpdatedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    field_changes: dict[str, dict[str, Any]]
    actor_display: str
    subject_display: str


class AgentTemplateOverridePublishedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    override_version_id: UUID
    version: int
    template_name: str
    actor_display: str
    subject_display: str


class AgentDeletedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    agent_name: str
    runtime: str
    actor_display: str
    subject_display: str


class AgentRestorePointChangedPayload(BaseModel):
    """Identifiers only: the captured configuration manifest stays on the row.

    Putting it here would risk the registry's 16KB payload cap and its
    sensitive-key filter, and the manifest is display data rather than an
    audit fact.
    """

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    agent_name: str
    restore_point_id: UUID
    origin: str
    label: str | None = None
    actor_display: str | None = None
    subject_display: str | None = None
    backup_skipped: bool = False


class AgentManagedUpdateBackupSkippedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    agent_name: str
    actor_display: str
    subject_display: str


class AgentSecretChangedPayload(BaseModel):
    """Field names deliberately avoid "secret"/"credential" substrings — the
    registry's sensitive-key filter (api/domains/events/registry.py
    _is_sensitive_key) rejects any payload key containing those substrings,
    so this payload can never literally be keyed "secret_name" etc. even
    though it only ever carries the same safe fields as AgentSecretRead."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    record_id: UUID
    provider: str
    label: str
    shared_reference_id: UUID | None
    actor_display: str
    subject_display: str


class AgentWebhookCredentialChangedPayload(BaseModel):
    """An Agent Webhook's credential was issued, rotated or destroyed.

    Like AgentSecretChangedPayload, the keys avoid "secret", "credential" and
    "token" (the registry's sensitive-key filter), and the payload never
    carries the signing secret or bearer token itself."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    webhook_id: UUID
    display_name: str
    auth_mode: str
    actor_display: str
    subject_display: str


class AgentMemoryChangedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    actor_display: str
    subject_display: str


class AgentFileSyncChangedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    actor_display: str
    subject_display: str


class SharedTranscriptChangedPayload(BaseModel):
    """The Subject is the Agent whose Conversation Messages the Shared Transcript copies.

    Carries no message content: the title is the only text, and it is already
    visible to anyone holding the Share Link.
    """

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    shared_transcript_id: UUID
    title: str
    message_count: int
    actor_display: str
    subject_display: str


class AgentMemoryGrantPayload(BaseModel):
    """The Subject is the reading Agent, whose recall the grant widens.

    source_agent_id is None for an Organization Memory grant. source_display is a
    write-time snapshot of the source Agent's name, kept so the record still reads
    after that Agent is deleted.
    """

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    grant_id: UUID
    agent_id: UUID
    source_agent_id: UUID | None
    source_display: str
    # Absent in original combined grants; "write" preserves historical split-grant events.
    access: Literal["read", "read_write", "write"] | None = None
    actor_display: str
    subject_display: str


class PlatformPlaybookModelChangedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    previous: str
    current: str
    actor_display: str
    subject_display: str


class PlatformDefaultModelChangedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    previous: str
    current: str
    actor_display: str
    subject_display: str


class PlatformDecisionModelChangedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    previous: str
    current: str
    actor_display: str
    subject_display: str


class PlatformLlmProviderCreatedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: UUID
    slug: str
    provider_type: str
    base_url: str | None = None
    revived: bool
    actor_display: str
    subject_display: str


class PlatformLlmProviderChangedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: UUID
    slug: str
    replaced_existing: bool
    provider_type: str | None = None
    previous_base_url: str | None = None
    base_url: str | None = None
    actor_display: str
    subject_display: str


class PlatformLlmProviderDeletedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: UUID
    slug: str
    provider_type: str
    base_url: str | None = None
    key_purged: bool
    actor_display: str
    subject_display: str


class PlatformLlmProviderModelsChangedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: UUID
    slug: str
    provider_type: str
    added_count: int
    removed_count: int
    repriced_count: int
    added_model_ids: list[ModelId] = Field(max_length=MAX_LISTED_MODEL_IDS)
    removed_model_ids: list[ModelId] = Field(max_length=MAX_LISTED_MODEL_IDS)
    repriced_model_ids: list[ModelId] = Field(max_length=MAX_LISTED_MODEL_IDS)
    model_ids_truncated: bool
    actor_display: str
    subject_display: str


class PlatformLlmProviderOrganizationsChangedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: UUID
    slug: str
    previous_organization_access: OrganizationAccess
    organization_access: OrganizationAccess
    added_count: int
    removed_count: int
    added_organization_ids: list[UUID] = Field(max_length=MAX_LISTED_ORGANIZATION_IDS)
    removed_organization_ids: list[UUID] = Field(max_length=MAX_LISTED_ORGANIZATION_IDS)
    organization_ids_truncated: bool
    actor_display: str
    subject_display: str


class PlatformLlmProviderPlatformFeaturesChangedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: UUID
    slug: str
    platform_features: bool
    actor_display: str
    subject_display: str


class PlaybookExtractionRequestedPayload(BaseModel):
    """The Subject is the source Agent whose transcripts and memories the run reads.

    skill_id is None when the run creates a new playbook; skill_name is the target's
    name at request time. Never carries transcript or playbook content.
    """

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    extraction_id: UUID
    agent_id: UUID
    skill_id: UUID | None
    skill_name: str
    window_days: int
    max_sessions: int
    actor_display: str
    subject_display: str


class TemplateCreatedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    template_id: UUID
    template_key: str
    template_name: str
    version: int
    actor_display: str
    subject_display: str


class TemplateUpdatedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    template_id: UUID
    template_key: str
    previous_version: int
    new_version: int
    field_changes: dict[str, dict[str, Any]]
    actor_display: str
    subject_display: str


class TemplateDeletedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    template_key: str
    versions_deleted: list[int]
    actor_display: str
    subject_display: str


class OrganizationLlmBudgetPayload(BaseModel):
    """Spend against an Organization's model budget at the moment a threshold was
    first crossed. The figures are a snapshot, not a live reading — a notification
    built from them is informational and never gates anything."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    threshold_percent: int
    spend_usd: float
    limit_usd: float
    renews_at: str | None = None
    subject_display: str


class AgentAnomalyFlaggedPayload(BaseModel):
    """One check of one Agent started Anomalies. Identifiers only: the handler reads what
    the check flagged and how it was classified when it delivers, since classification
    finishes after the Event is recorded. It names the check, not each Anomaly, so a
    check that finds a lot still fits the payload limit."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    check_id: UUID


class AgentVolumeNearlyFullPayload(BaseModel):
    """How full an Agent's volume was when it first reached a level: "warning" (75%) or
    "critical" (90%), environment health's levels. Used and available as `df` counts them."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    level: Literal["warning", "critical"]
    used_bytes: int
    available_bytes: int
    used_ratio: float
    subject_display: str


class AgentLlmBudgetPayload(BaseModel):
    """Spend against one Agent's own limit when a threshold was first crossed. Same
    snapshot semantics as the Organization's: informational, never gating."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    threshold_percent: int
    spend_usd: float
    limit_usd: float
    renews_at: str | None = None
    subject_display: str


class OrganizationLlmBudgetChangedPayload(BaseModel):
    """The platform ceiling and the Organization's own limit, before and after.

    Both travel together because one can move the other: lowering the ceiling below
    the Organization's own limit pulls it down, and `reason` says so. `reason` is None
    for a change someone asked for directly.
    """

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    ceiling_usd: float
    previous_ceiling_usd: float
    own_limit_usd: float | None
    previous_own_limit_usd: float | None
    window: str
    reason: str | None = None
    actor_display: str
    subject_display: str


class OrganizationAgentLimitChangedPayload(BaseModel):
    """How many Agents an Organization may run, before and after; None follows the default."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_limit: int | None
    previous_agent_limit: int | None
    actor_display: str
    subject_display: str


class OrganizationBotLimitChangedPayload(BaseModel):
    """How many Bots each of an Organization's Parent Agents may hold, before and after;
    None follows its Tier's or the default."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    bot_limit: int | None
    previous_bot_limit: int | None
    actor_display: str
    subject_display: str


class OrganizationTierChangedPayload(BaseModel):
    """The Tier an Organization is on, before and after, by key; None is no Tier."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    tier_key: str | None
    previous_tier_key: str | None
    assigned_by_platform: bool
    actor_display: str
    subject_display: str


class OrganizationTierHoldsChangedPayload(BaseModel):
    """What a Tier change or an Owner's choice put on hold or released, by id."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    # "tier" when the Organization's Tier stopped covering it, "choice" when an Owner or Admin chose.
    reason: str
    held_agent_ids: list[UUID]
    released_agent_ids: list[UUID]
    held_connection_ids: list[UUID]
    held_webhook_ids: list[UUID]
    held_memory_agent_ids: list[UUID]
    actor_display: str
    subject_display: str


class OrganizationSubscriptionPayload(BaseModel):
    """A subscription as it stands after it started, changed, renewed or ended."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    subscription_id: UUID
    tier_id: UUID
    provider: str
    status: str
    current_period_end: datetime
    cancel_at_period_end: bool
    # What changed: "tier", "cancel_scheduled", "cancel_withdrawn", "downgrade_scheduled",
    # "downgrade_withdrawn", "tier_assigned"; None otherwise.
    change: str | None = None
    # The Tier a scheduled downgrade moves to at renewal. Optional in version 1, so events
    # recorded before it stay valid.
    scheduled_tier_id: UUID | None = None
    actor_display: str
    subject_display: str


class OrganizationAgentSizesChangedPayload(BaseModel):
    """The Agent Sizes an Organization may choose, before and after, set by the platform.

    The platform default is always choosable and never listed. Names travel with the ids so
    the record still reads after a size is renamed or deleted; an empty list means the
    Organization cannot choose.
    """

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_size_ids: list[UUID]
    agent_size_names: list[str]
    previous_agent_size_ids: list[UUID]
    previous_agent_size_names: list[str]
    actor_display: str
    subject_display: str


class AgentBrowserChangedPayload(BaseModel):
    """An Agent's Browser setting before and after. It applies at the Agent's next start."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    browser_enabled: bool
    previous_browser_enabled: bool
    actor_display: str
    subject_display: str


class AgentListenInToolsChangedPayload(BaseModel):
    """The tools an Agent's listen-in turns may use, before and after. None means all of the
    Agent's tools. It applies at the Agent's next start."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    allowed_tools: list[str] | None
    previous_allowed_tools: list[str] | None
    actor_display: str
    subject_display: str


class AgentAgentSizeChangedPayload(BaseModel):
    """An Agent's chosen size before and after. A None id (and name) means the Agent
    follows the platform default. The change applies at the Agent's next start.

    `by_platform` marks a Platform Administrator's override: setting a size locks it for
    the Organization, and None clears the override. It defaults to false so records
    written before overrides existed still read.
    """

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    agent_size_id: UUID | None
    agent_size_name: str | None
    previous_agent_size_id: UUID | None
    previous_agent_size_name: str | None
    by_platform: bool = False
    actor_display: str
    subject_display: str


class OrganizationAgentStorageSizesChangedPayload(BaseModel):
    """The Agent Storage Sizes an Organization may choose, before and after, set by the platform.

    The platform default is always choosable and never listed. Names travel with the ids so
    the record still reads after a size is renamed or deleted; an empty list means the
    Organization cannot choose.
    """

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_storage_size_ids: list[UUID]
    agent_storage_size_names: list[str]
    previous_agent_storage_size_ids: list[UUID]
    previous_agent_storage_size_names: list[str]
    actor_display: str
    subject_display: str


class AgentAgentStorageSizeChangedPayload(BaseModel):
    """An Agent's chosen storage size before and after. A None id (and name) means the Agent
    follows the platform default.

    `by_platform` marks a Platform Administrator's override: setting a size locks it for
    the Organization, and None clears the override.
    """

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    agent_storage_size_id: UUID | None
    agent_storage_size_name: str | None
    previous_agent_storage_size_id: UUID | None
    previous_agent_storage_size_name: str | None
    by_platform: bool = False
    actor_display: str
    subject_display: str


class AgentLlmBudgetChangedPayload(BaseModel):
    """An Agent's own limit before and after; None follows the Organization default.

    `reason` is set when the change was a consequence of a lower Organization limit
    rather than something anyone asked of this Agent.
    """

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    limit_usd: float | None
    previous_limit_usd: float | None
    reason: str | None = None
    actor_display: str
    subject_display: str


class OrganizationModelAllowlistChangedPayload(BaseModel):
    """Carries the diff (added/removed), not the full before/after lists — the
    allowlist is validated against the OpenRouter catalog (400+ models) with no
    length bound, so two full lists can exceed MAX_PAYLOAD_BYTES and make the
    allowlist permanently uneditable once it's grown large enough."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    added: list[str]
    removed: list[str]
    actor_display: str
    subject_display: str


class PlatformAnomalyDetectionChangedPayload(BaseModel):
    """Anomaly detection turned on or off for the platform."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool
    previous_enabled: bool
    actor_display: str
    subject_display: str


class PlatformVolumeNearlyFullPayload(BaseModel):
    """How full a platform volume, or the disk of a node whose volumes can't say, was when it
    first reached a level: "warning" (75%) or "critical" (90%), environment health's levels."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["volume", "node"]
    # The volume's claim, or the node.
    name: str
    level: Literal["warning", "critical"]
    used_bytes: int
    available_bytes: int
    used_ratio: float
    subject_display: str


class PlatformAgentLeftoversRemovedPayload(BaseModel):
    """The `agent-leftover-report` job's cleanup removed the objects a deleted Agent left in the
    cluster. Platform scope: the Agent, and maybe its Organization, no longer exists. Carries
    the kinds removed, never an object's name or contents."""

    model_config = ConfigDict(extra="forbid")

    agent_id: str
    kinds: list[Literal["deployment", "service", "volume", "config_map", "secret"]]
    actor_display: str
    subject_display: str


class PlatformIdleAutostopChangedPayload(BaseModel):
    """Idle autostop for the platform turned on or off, or its longest window changed."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool
    previous_enabled: bool
    max_idle_days: int
    previous_max_idle_days: int
    actor_display: str
    subject_display: str


class OrganizationAnomalyDetectionChangedPayload(BaseModel):
    """Anomaly detection turned on or off for an Organization."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    enabled: bool
    previous_enabled: bool
    actor_display: str
    subject_display: str


class OrganizationAnomalyAlertsChangedPayload(BaseModel):
    """Unusual activity emails turned on or off for an Organization."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    alerts_enabled: bool
    previous_alerts_enabled: bool
    actor_display: str
    subject_display: str


class OrganizationNetworkAccessChangedPayload(BaseModel):
    """An Organization's network access mode changed."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    mode: NetworkAccessMode
    previous_mode: NetworkAccessMode
    actor_display: str
    subject_display: str


class AgentAnomalyAcknowledgedPayload(BaseModel):
    """An Owner or Admin acknowledged an Agent's flagged activity."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    anomaly_id: UUID
    signal: str
    note: str | None
    actor_display: str
    subject_display: str


class AgentAnomalyResolvedPayload(AgentAnomalyAcknowledgedPayload):
    """An Owner or Admin resolved an Agent's flagged activity as expected or a problem."""

    outcome: str


class AgentQuarantinedPayload(BaseModel):
    """An Agent stopped for critical unusual activity until it is released."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    anomaly_id: UUID
    actor_display: str
    subject_display: str


class AgentQuarantineReleasedPayload(BaseModel):
    """An Owner or Admin released a quarantined Agent; it stays stopped until started."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    anomaly_id: UUID | None
    actor_display: str
    subject_display: str


class AgentAnomalyOverrideChangedPayload(BaseModel):
    """An Agent's sensitivity and hard caps before and after; a None cap is no cap.

    The LLM token cap is `max_llm_usage_per_hour`: payload keys naming tokens are
    refused as possible secrets.
    """

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    sensitivity: str
    previous_sensitivity: str
    max_llm_usage_per_hour: int | None
    previous_max_llm_usage_per_hour: int | None
    max_llm_calls_per_hour: int | None
    previous_max_llm_calls_per_hour: int | None
    actor_display: str
    subject_display: str


class OrganizationAgentSettingsChangedPayload(BaseModel):
    """One changed Agent Setting, named by `setting`, with its before/after values.

    Unlike the allowlist event this can safely carry both values: a setting holds a
    single bounded scalar (a model slug), not an unbounded list, so the payload
    cannot grow into MAX_PAYLOAD_BYTES. `previous`/`current` are None when the
    Organization was, or becomes, one that follows the platform default.
    """

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    setting: str
    # A model slug, an amount for the default Agent spend limit, or an idle autostop
    # switch or window in days. bool and int come first so neither is read as a float.
    previous: bool | int | str | float | None
    current: bool | int | str | float | None
    inheriting_agent_count: int
    # Set when the change followed from another one (a lower Organization limit
    # pulling the default Agent limit down) rather than being asked for directly.
    reason: str | None = None
    actor_display: str
    subject_display: str


class OrganizationValueSettingsChangedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    field_changes: dict[str, dict[str, str | None]]
    actor_display: str
    subject_display: str


class OrganizationCreatedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    created_by_user_id: UUID | None


class OrganizationUpdatedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    changed_fields: list[str]


class OrganizationDeletedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID


class OrganizationMemberChangedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    membership_id: UUID
    user_id: UUID | None
    role: str
    actor_display: str
    subject_display: str


class OrganizationOwnershipTransferredPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    previous_owner_membership_id: UUID
    previous_owner_user_id: UUID | None
    new_owner_membership_id: UUID
    new_owner_user_id: UUID | None
    actor_display: str
    subject_display: str


class AgentTemplateOverrideSelectedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    selection_type: str
    selected_id: UUID
    selected_version: int | None
    template_key: str | None
    actor_display: str
    subject_display: str


class PlatformUserPrivilegeChangedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor_user_id: UUID
    actor_display: str
    subject_user_id: UUID
    subject_display: str
    reason: str


class OrganizationTrialEndedPayload(BaseModel):
    """A trial became an ordinary Organization: a Platform Administrator ended it, or
    it bought credit."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    actor_display: str
    subject_display: str


class OrganizationTrialExpiredPayload(BaseModel):
    """A trial ran out of credit and no longer counts toward the cap on active trials."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    actor_display: str
    subject_display: str


class PlatformTrialSettingsChangedPayload(BaseModel):
    """One changed trial setting, named by `setting`, before and after. None is a removed
    cap on active trials."""

    model_config = ConfigDict(extra="forbid")

    actor_user_id: UUID
    actor_display: str
    subject_display: str
    setting: str
    previous: bool | float | None
    current: bool | float | None


class TrialSettingChangedPayload(PlatformTrialSettingsChangedPayload):
    """A trial setting's change: the billing and Organization settings Events keep the
    shape above. The sign-up domain mode is a string. A domain list can hold up to 1,000
    domains, too many for the payload, so it carries the diff instead: `previous` and
    `current` are None, the counts say how many domains were added and removed, and
    `added` and `removed` name at most MAX_LISTED_DOMAINS of each."""

    previous: bool | float | str | None
    current: bool | float | str | None
    added: list[str] | None = Field(default=None, max_length=MAX_LISTED_DOMAINS)
    removed: list[str] | None = Field(default=None, max_length=MAX_LISTED_DOMAINS)
    added_count: int | None = None
    removed_count: int | None = None


class PlatformCreditPurchaseUnappliedPayload(BaseModel):
    """A payment for credit arrived for an Organization that no longer runs on credit, so
    no credit was granted. Someone has to refund it or adjust the Organization by hand.
    Platform-scoped, so the Organization is named (`subject_display`), not referenced."""

    model_config = ConfigDict(extra="forbid")

    payment_reference: str
    credit_usd: float
    amount_paid_usd: float
    # Why nothing was granted.
    reason: str
    actor_display: str
    subject_display: str


class PlatformResourceLimitsChangedPayload(BaseModel):
    """One changed capacity limit, named by `setting`, with its before and after values.

    Each is a single bounded number, so both can be carried. `previous` is None when the
    limit was unset, and `current` is None when it was cleared.
    """

    model_config = ConfigDict(extra="forbid")

    actor_user_id: UUID
    actor_display: str
    subject_display: str
    setting: str
    previous: float | None
    current: float | None


class PlatformAgentSizePayload(BaseModel):
    """A size added to or removed from the Agent Size catalog, with every value it had.

    The subject is the size (`SYSTEM`, the size's id); `subject_display` is its name.
    """

    model_config = ConfigDict(extra="forbid")

    actor_user_id: UUID
    actor_display: str
    subject_display: str
    cpu_request_millicores: int
    cpu_limit_millicores: int
    memory_request_bytes: int
    memory_limit_bytes: int
    enabled: bool
    is_default: bool


class PlatformAgentStorageSizePayload(BaseModel):
    """A size added to or removed from the Agent Storage Size catalog, with every value it had.

    The subject is the size (`SYSTEM`, the size's id); `subject_display` is its name.
    """

    model_config = ConfigDict(extra="forbid")

    actor_user_id: UUID
    actor_display: str
    subject_display: str
    storage_bytes: int
    enabled: bool
    is_default: bool


class PlatformTierPayload(BaseModel):
    """A Tier added to or removed from the catalog, with every value it had.

    The subject is the Tier (`SYSTEM`, the Tier's id); `subject_display` is its name.
    Amounts are US dollars.
    """

    model_config = ConfigDict(extra="forbid")

    actor_user_id: UUID
    actor_display: str
    subject_display: str
    key: str
    activation: str
    tagline: str | None
    enabled: bool
    sort_order: int
    price_usd: float
    price_note: str | None
    monthly_usage_usd: float
    one_time_credit_usd: float
    agent_limit: int
    # Recorded since the Bot Limit; absent from earlier Events.
    bot_limit: int | None = None
    allowed_platform_keys: list[str] | None
    features: list[str]
    contact_url: str | None


class PlatformTierChangedPayload(BaseModel):
    """One changed setting of one Tier, named by `setting`, before and after. None is a
    removed value: no tagline, or every Platform allowed."""

    model_config = ConfigDict(extra="forbid")

    actor_user_id: UUID
    actor_display: str
    subject_display: str
    setting: str
    previous: bool | int | float | str | list[str] | None
    current: bool | int | float | str | list[str] | None


class PlatformAgentSizeChangedPayload(BaseModel):
    """One changed field of one size, named by `setting`, with its before and after values.

    Making a size the default changes two sizes, so it records two Events: `is_default`
    turning false on the old default and true on the new one.
    """

    model_config = ConfigDict(extra="forbid")

    actor_user_id: UUID
    actor_display: str
    subject_display: str
    setting: str
    previous: str | int | bool
    current: str | int | bool


class ApiKeyChangedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: UUID
    key_record_id: UUID
    access_mode: str
    actor_display: str
    subject_display: str


class ConnectedAppAuthorizedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: UUID
    request_id: UUID
    client_id: str
    client_name: str | None
    access_mode: str
    actor_display: str
    subject_display: str


class ConnectedAppRevokedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: UUID
    connected_app_id: UUID
    client_id: str
    client_name: str | None
    access_mode: str
    actor_display: str
    subject_display: str


class UserLoggedInPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: UUID
    method: str


class UserSignedUpPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: UUID
    method: Literal["invite", "google"] = "invite"


class UserOnboardingCompletedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: UUID


class TelegramAccountLinkedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    connection_id: UUID
    link_id: UUID


class TelegramFirstMessageReceivedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    connection_id: UUID
    link_id: UUID


class TelegramAccountUnlinkedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    connection_id: UUID
    link_id: UUID
    reason: Literal["user_removed", "relinked", "blocked_bot", "access_lost"]


class CommunicationConnectionCreatedPayload(BaseModel):
    """A member connected an Agent to a channel. Never the Connection's settings or
    credentials. `first_in_organization` is whether the Organization had no Connection
    before this one, Web Chat aside."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    connection_id: UUID
    platform_key: str
    runtime: str
    first_in_organization: bool
    subject_display: str


class CommunicationConnectionHealthChangedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    connection_id: UUID
    previous_status: str | None
    new_status: str
    error_code: str | None
    error_summary: str | None
    error_details: CommunicationErrorDetails | None = None
    actor_display: str
    subject_display: str


class CommunicationConnectionReconnectRequestedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    connection_id: UUID
    actor_display: str
    subject_display: str


class CommunicationDeliveryDeadLetteredPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    connection_id: UUID
    delivery_id: UUID
    direction: str
    attempt_number: int
    error_code: str | None
    error_summary: str | None
    actor_display: str
    subject_display: str


class CommunicationDeliveryRetryRequestedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    connection_id: UUID
    delivery_id: UUID
    direction: str
    attempt_number: int
    actor_display: str
    subject_display: str


class CommunicationDeliveryRecoveredPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    agent_id: UUID
    connection_id: UUID
    delivery_id: UUID
    direction: str
    attempt_number: int
    actor_display: str
    subject_display: str


class OrganizationMcpServerChangedPayload(BaseModel):
    """An MCP server created, changed or deleted, never with its credential.

    The URL is reduced to its host because some servers carry a key in the path.
    `changed_fields` names what an update changed (empty for a create or delete); the
    other fields describe the server after the change, or before it for a delete.
    `agent_id` is set for an Agent MCP Server, whose Event's subject is that Agent.
    """

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    mcp_server_id: UUID
    identifier: str
    url_host: str
    scope: str
    enabled: bool
    auth_type: str
    changed_fields: list[str]
    attachment_count: int
    restricted: bool = False
    agent_id: UUID | None = None
    actor_display: str
    subject_display: str


def build_default_event_registry() -> DomainEventRegistry:
    registry = DomainEventRegistry()
    registry.register(
        DomainEventDefinition(
            event_name=WORKFLOW_RUN_CHANGED,
            schema_version=1,
            payload_model=WorkflowRunChangedPayload,
            handler_names=(WORKFLOW_CONTROLLER_HANDLER, WORKFLOW_CHAT_NEWS_HANDLER, WORKFLOW_APPROVAL_NOTICE_HANDLER),
        )
    )
    for event_name, payload_model in (
        (AGENT_ACCESS_GRANTED, AgentAccessGrantedPayload),
        (AGENT_ACCESS_REVOKED, AgentAccessRevokedPayload),
        (AGENT_GENERAL_ACCESS_CHANGED, AgentGeneralAccessChangedPayload),
        (TEMPLATE_CREATED, TemplateCreatedPayload),
        (TEMPLATE_UPDATED, TemplateUpdatedPayload),
        (TEMPLATE_DELETED, TemplateDeletedPayload),
        (ORGANIZATION_MODEL_ALLOWLIST_CHANGED, OrganizationModelAllowlistChangedPayload),
        (ORGANIZATION_AGENT_SETTINGS_CHANGED, OrganizationAgentSettingsChangedPayload),
        (ORGANIZATION_ANOMALY_DETECTION_CHANGED, OrganizationAnomalyDetectionChangedPayload),
        (ORGANIZATION_ANOMALY_ALERTS_CHANGED, OrganizationAnomalyAlertsChangedPayload),
        (ORGANIZATION_NETWORK_ACCESS_CHANGED, OrganizationNetworkAccessChangedPayload),
        (AGENT_ANOMALY_OVERRIDE_CHANGED, AgentAnomalyOverrideChangedPayload),
        (AGENT_ANOMALY_ACKNOWLEDGED, AgentAnomalyAcknowledgedPayload),
        (AGENT_ANOMALY_RESOLVED, AgentAnomalyResolvedPayload),
        (AGENT_QUARANTINED, AgentQuarantinedPayload),
        (AGENT_QUARANTINE_RELEASED, AgentQuarantineReleasedPayload),
        (ORGANIZATION_VALUE_SETTINGS_CHANGED, OrganizationValueSettingsChangedPayload),
        (ORGANIZATION_LLM_BUDGET_CHANGED, OrganizationLlmBudgetChangedPayload),
        (AGENT_LLM_BUDGET_CHANGED, AgentLlmBudgetChangedPayload),
        (ORGANIZATION_TRIAL_ENDED, OrganizationTrialEndedPayload),
        (ORGANIZATION_AGENT_SIZES_CHANGED, OrganizationAgentSizesChangedPayload),
        (AGENT_AGENT_SIZE_CHANGED, AgentAgentSizeChangedPayload),
        (ORGANIZATION_AGENT_STORAGE_SIZES_CHANGED, OrganizationAgentStorageSizesChangedPayload),
        (AGENT_AGENT_STORAGE_SIZE_CHANGED, AgentAgentStorageSizeChangedPayload),
        (AGENT_BROWSER_CHANGED, AgentBrowserChangedPayload),
        (AGENT_LISTEN_IN_TOOLS_CHANGED, AgentListenInToolsChangedPayload),
        (ORGANIZATION_AGENT_LIMIT_CHANGED, OrganizationAgentLimitChangedPayload),
        (ORGANIZATION_BOT_LIMIT_CHANGED, OrganizationBotLimitChangedPayload),
        (ORGANIZATION_TIER_CHANGED, OrganizationTierChangedPayload),
        (ORGANIZATION_TIER_HOLDS_CHANGED, OrganizationTierHoldsChangedPayload),
        (ORGANIZATION_SUBSCRIPTION_STARTED, OrganizationSubscriptionPayload),
        (ORGANIZATION_SUBSCRIPTION_RENEWED, OrganizationSubscriptionPayload),
        (ORGANIZATION_SUBSCRIPTION_ENDED, OrganizationSubscriptionPayload),
        (ORGANIZATION_TRIAL_EXPIRED, OrganizationTrialExpiredPayload),
        (ORGANIZATION_MCP_SERVER_UPDATED, OrganizationMcpServerChangedPayload),
        (ORGANIZATION_MCP_SERVER_DELETED, OrganizationMcpServerChangedPayload),
    ):
        registry.register(
            DomainEventDefinition(
                event_name=event_name,
                schema_version=1,
                payload_model=payload_model,
                handler_names=(SECURITY_AUDIT_HANDLER,),
                event_scope=EventScope.ORGANIZATION,
            )
        )
    for event_name, payload_model in (
        (ORGANIZATION_ROLE_CHANGED, OrganizationRoleChangedPayload),
        (AGENT_UPDATED, AgentUpdatedPayload),
        (AGENT_DELETED, AgentDeletedPayload),
        (ORGANIZATION_OWNERSHIP_TRANSFERRED, OrganizationOwnershipTransferredPayload),
        (ORGANIZATION_SUBSCRIPTION_CHANGED, OrganizationSubscriptionPayload),
        (ORGANIZATION_MCP_SERVER_CREATED, OrganizationMcpServerChangedPayload),
        (AGENT_MEMORY_ENABLED, AgentMemoryChangedPayload),
        (AGENT_FILE_SYNC_ENABLED, AgentFileSyncChangedPayload),
        (SHARED_TRANSCRIPT_CREATED, SharedTranscriptChangedPayload),
        (PLAYBOOK_EXTRACTION_REQUESTED, PlaybookExtractionRequestedPayload),
    ):
        registry.register(
            DomainEventDefinition(
                event_name=event_name,
                schema_version=1,
                payload_model=payload_model,
                handler_names=(SECURITY_AUDIT_HANDLER, PRODUCT_ANALYTICS_HANDLER),
                event_scope=EventScope.ORGANIZATION,
            )
        )
    for event_name in (AGENT_SECRET_ADDED, AGENT_SECRET_UPDATED, AGENT_SECRET_REMOVED):
        registry.register(
            DomainEventDefinition(
                event_name=event_name,
                schema_version=1,
                payload_model=AgentSecretChangedPayload,
                handler_names=(SECURITY_AUDIT_HANDLER,),
                event_scope=EventScope.ORGANIZATION,
            )
        )
    for event_name in (AGENT_WEBHOOK_CREATED, AGENT_WEBHOOK_ROTATED, AGENT_WEBHOOK_RETIRED):
        registry.register(
            DomainEventDefinition(
                event_name=event_name,
                schema_version=1,
                payload_model=AgentWebhookCredentialChangedPayload,
                handler_names=(SECURITY_AUDIT_HANDLER,),
                event_scope=EventScope.ORGANIZATION,
            )
        )
    registry.register(
        DomainEventDefinition(
            event_name=ORGANIZATION_CREATED,
            schema_version=1,
            payload_model=OrganizationCreatedPayload,
            handler_names=(PRODUCT_ANALYTICS_HANDLER,),
            event_scope=EventScope.ORGANIZATION,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=ORGANIZATION_UPDATED,
            schema_version=1,
            payload_model=OrganizationUpdatedPayload,
            handler_names=(PRODUCT_ANALYTICS_HANDLER,),
            event_scope=EventScope.ORGANIZATION,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=ORGANIZATION_DELETED,
            schema_version=1,
            payload_model=OrganizationDeletedPayload,
            handler_names=(PRODUCT_ANALYTICS_HANDLER,),
            event_scope=EventScope.ORGANIZATION,
        )
    )
    for event_name, payload_model in (
        (AGENT_MEMORY_DISABLED, AgentMemoryChangedPayload),
        (AGENT_MEMORY_GRANT_CREATED, AgentMemoryGrantPayload),
        (AGENT_MEMORY_GRANT_REVOKED, AgentMemoryGrantPayload),
        (AGENT_FILE_SYNC_DISABLED, AgentFileSyncChangedPayload),
        (SHARED_TRANSCRIPT_REVOKED, SharedTranscriptChangedPayload),
        (SHARED_TRANSCRIPT_TAKEN_DOWN, SharedTranscriptChangedPayload),
        (SHARED_TRANSCRIPT_RESTORED, SharedTranscriptChangedPayload),
    ):
        registry.register(
            DomainEventDefinition(
                event_name=event_name,
                schema_version=1,
                payload_model=payload_model,
                handler_names=(SECURITY_AUDIT_HANDLER,),
                event_scope=EventScope.ORGANIZATION,
            )
        )
    for event_name in (ORGANIZATION_MEMBER_ADDED, ORGANIZATION_MEMBER_REMOVED):
        registry.register(
            DomainEventDefinition(
                event_name=event_name,
                schema_version=1,
                payload_model=OrganizationMemberChangedPayload,
                handler_names=(SECURITY_AUDIT_HANDLER, PRODUCT_ANALYTICS_HANDLER),
                event_scope=EventScope.ORGANIZATION,
            )
        )
    registry.register(
        DomainEventDefinition(
            event_name=AGENT_CREATED,
            schema_version=1,
            payload_model=AgentCreatedPayload,
            handler_names=(PRODUCT_ANALYTICS_HANDLER,),
            event_scope=EventScope.ORGANIZATION,
        )
    )
    for event_name, handler_names in (
        (ORGANIZATION_LLM_BUDGET_THRESHOLD_REACHED, (ORGANIZATION_LLM_BUDGET_EMAIL_HANDLER,)),
        # Running out is also what expires a trial.
        (
            ORGANIZATION_LLM_BUDGET_EXHAUSTED,
            (ORGANIZATION_LLM_BUDGET_EMAIL_HANDLER, ORGANIZATION_TRIAL_EXPIRY_HANDLER, PRODUCT_ANALYTICS_HANDLER),
        ),
    ):
        registry.register(
            DomainEventDefinition(
                event_name=event_name,
                schema_version=1,
                payload_model=OrganizationLlmBudgetPayload,
                handler_names=handler_names,
                event_scope=EventScope.ORGANIZATION,
            )
        )
    registry.register(
        DomainEventDefinition(
            event_name=AGENT_ANOMALY_FLAGGED,
            schema_version=1,
            payload_model=AgentAnomalyFlaggedPayload,
            handler_names=(AGENT_ANOMALY_ALERT_EMAIL_HANDLER, AGENT_ANOMALY_QUARANTINE_HANDLER),
            event_scope=EventScope.ORGANIZATION,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_AGENT_LEFTOVERS_REMOVED,
            schema_version=1,
            payload_model=PlatformAgentLeftoversRemovedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_VOLUME_NEARLY_FULL,
            schema_version=1,
            payload_model=PlatformVolumeNearlyFullPayload,
            handler_names=(PLATFORM_VOLUME_EMAIL_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=AGENT_VOLUME_NEARLY_FULL,
            schema_version=1,
            payload_model=AgentVolumeNearlyFullPayload,
            handler_names=(AGENT_VOLUME_EMAIL_HANDLER,),
            event_scope=EventScope.ORGANIZATION,
        )
    )
    for event_name in (AGENT_LLM_BUDGET_THRESHOLD_REACHED, AGENT_LLM_BUDGET_EXHAUSTED):
        registry.register(
            DomainEventDefinition(
                event_name=event_name,
                schema_version=1,
                payload_model=AgentLlmBudgetPayload,
                handler_names=(AGENT_LLM_BUDGET_EMAIL_HANDLER,),
                event_scope=EventScope.ORGANIZATION,
            )
        )
    for event_name in (AGENT_RESTORE_POINT_CREATED, AGENT_RESTORE_POINT_DELETED):
        registry.register(
            DomainEventDefinition(
                event_name=event_name,
                schema_version=1,
                payload_model=AgentRestorePointChangedPayload,
                handler_names=(SECURITY_AUDIT_HANDLER,),
                event_scope=EventScope.ORGANIZATION,
            )
        )
    registry.register(
        DomainEventDefinition(
            event_name=AGENT_RESTORE_POINT_RESTORED,
            schema_version=1,
            payload_model=AgentRestorePointChangedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.ORGANIZATION,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=AGENT_MANAGED_UPDATE_BACKUP_SKIPPED,
            schema_version=1,
            payload_model=AgentManagedUpdateBackupSkippedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.ORGANIZATION,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=AGENT_FAILED,
            schema_version=1,
            payload_model=AgentFailedPayload,
            handler_names=(AGENT_FAILURE_EMAIL_HANDLER,),
            event_scope=EventScope.ORGANIZATION,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=AGENT_CRASHED,
            schema_version=1,
            payload_model=AgentCrashedPayload,
            handler_names=(AGENT_FAILURE_EMAIL_HANDLER,),
            event_scope=EventScope.ORGANIZATION,
        )
    )
    for event_name in (AGENT_STARTED, AGENT_STOPPED):
        registry.register(
            DomainEventDefinition(
                event_name=event_name,
                schema_version=1,
                payload_model=AgentLifecyclePayload,
                handler_names=(AGENT_LIFECYCLE_EMAIL_HANDLER, PRODUCT_ANALYTICS_HANDLER),
                event_scope=EventScope.ORGANIZATION,
            )
        )
    for event_name, payload_model in (
        (AGENT_TEMPLATE_OVERRIDE_DRAFT_SAVED, AgentTemplateOverrideDraftSavedPayload),
        (AGENT_TEMPLATE_OVERRIDE_PUBLISHED, AgentTemplateOverridePublishedPayload),
        (AGENT_TEMPLATE_OVERRIDE_SELECTED, AgentTemplateOverrideSelectedPayload),
    ):
        registry.register(
            DomainEventDefinition(
                event_name=event_name,
                schema_version=1,
                payload_model=payload_model,
                handler_names=(SECURITY_AUDIT_HANDLER,),
                event_scope=EventScope.ORGANIZATION,
            )
        )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_MEMORY_MODEL_CHANGED,
            schema_version=1,
            payload_model=PlatformMemoryModelChangedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_PLAYBOOK_MODEL_CHANGED,
            schema_version=1,
            payload_model=PlatformPlaybookModelChangedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_DEFAULT_MODEL_CHANGED,
            schema_version=1,
            payload_model=PlatformDefaultModelChangedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_DECISION_MODEL_CHANGED,
            schema_version=1,
            payload_model=PlatformDecisionModelChangedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_LLM_PROVIDER_CREATED,
            schema_version=1,
            payload_model=PlatformLlmProviderCreatedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_LLM_PROVIDER_CHANGED,
            schema_version=1,
            payload_model=PlatformLlmProviderChangedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_LLM_PROVIDER_DELETED,
            schema_version=1,
            payload_model=PlatformLlmProviderDeletedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_LLM_PROVIDER_MODELS_CHANGED,
            schema_version=1,
            payload_model=PlatformLlmProviderModelsChangedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_LLM_PROVIDER_ORGANIZATIONS_CHANGED,
            schema_version=1,
            payload_model=PlatformLlmProviderOrganizationsChangedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_LLM_PROVIDER_PLATFORM_FEATURES_CHANGED,
            schema_version=1,
            payload_model=PlatformLlmProviderPlatformFeaturesChangedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_WORKFLOW_AUTHORING_CHANGED,
            schema_version=1,
            payload_model=PlatformWorkflowAuthoringChangedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    for event_name in (
        PLATFORM_USER_PRIVILEGE_GRANTED,
        PLATFORM_USER_PRIVILEGE_REVOKED,
        PLATFORM_USER_VIEWER_GRANTED,
        PLATFORM_USER_VIEWER_REVOKED,
    ):
        registry.register(
            DomainEventDefinition(
                event_name=event_name,
                schema_version=1,
                payload_model=PlatformUserPrivilegeChangedPayload,
                handler_names=(SECURITY_AUDIT_HANDLER,),
                event_scope=EventScope.PLATFORM,
            )
        )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_RESOURCE_LIMITS_CHANGED,
            schema_version=1,
            payload_model=PlatformResourceLimitsChangedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    for event_name in (PLATFORM_AGENT_SIZE_CREATED, PLATFORM_AGENT_SIZE_DELETED):
        registry.register(
            DomainEventDefinition(
                event_name=event_name,
                schema_version=1,
                payload_model=PlatformAgentSizePayload,
                handler_names=(SECURITY_AUDIT_HANDLER,),
                event_scope=EventScope.PLATFORM,
            )
        )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_AGENT_SIZE_CHANGED,
            schema_version=1,
            payload_model=PlatformAgentSizeChangedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    for event_name in (PLATFORM_AGENT_STORAGE_SIZE_CREATED, PLATFORM_AGENT_STORAGE_SIZE_DELETED):
        registry.register(
            DomainEventDefinition(
                event_name=event_name,
                schema_version=1,
                payload_model=PlatformAgentStorageSizePayload,
                handler_names=(SECURITY_AUDIT_HANDLER,),
                event_scope=EventScope.PLATFORM,
            )
        )
    # One changed field of one storage size, recorded as the Agent Size catalog records its own.
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_AGENT_STORAGE_SIZE_CHANGED,
            schema_version=1,
            payload_model=PlatformAgentSizeChangedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    for event_name in (PLATFORM_TIER_CREATED, PLATFORM_TIER_DELETED):
        registry.register(
            DomainEventDefinition(
                event_name=event_name,
                schema_version=1,
                payload_model=PlatformTierPayload,
                handler_names=(SECURITY_AUDIT_HANDLER,),
                event_scope=EventScope.PLATFORM,
            )
        )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_TIER_CHANGED,
            schema_version=1,
            payload_model=PlatformTierChangedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_ANOMALY_DETECTION_CHANGED,
            schema_version=1,
            payload_model=PlatformAnomalyDetectionChangedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_IDLE_AUTOSTOP_CHANGED,
            schema_version=1,
            payload_model=PlatformIdleAutostopChangedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_TRIAL_SETTINGS_CHANGED,
            schema_version=1,
            payload_model=TrialSettingChangedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    # Same shape: one changed setting, before and after.
    for event_name in (PLATFORM_BILLING_SETTINGS_CHANGED, PLATFORM_ORGANIZATION_SETTINGS_CHANGED):
        registry.register(
            DomainEventDefinition(
                event_name=event_name,
                schema_version=1,
                payload_model=PlatformTrialSettingsChangedPayload,
                handler_names=(SECURITY_AUDIT_HANDLER,),
                event_scope=EventScope.PLATFORM,
            )
        )
    registry.register(
        DomainEventDefinition(
            event_name=PLATFORM_CREDIT_PURCHASE_UNAPPLIED,
            schema_version=1,
            payload_model=PlatformCreditPurchaseUnappliedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    for event_name in (API_KEY_CREATED, API_KEY_REVOKED):
        registry.register(
            DomainEventDefinition(
                event_name=event_name,
                schema_version=1,
                payload_model=ApiKeyChangedPayload,
                handler_names=(SECURITY_AUDIT_HANDLER,),
                event_scope=EventScope.PLATFORM,
            )
        )
    registry.register(
        DomainEventDefinition(
            event_name=CONNECTED_APP_AUTHORIZED,
            schema_version=1,
            payload_model=ConnectedAppAuthorizedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.ORGANIZATION,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=CONNECTED_APP_REVOKED,
            schema_version=1,
            payload_model=ConnectedAppRevokedPayload,
            handler_names=(SECURITY_AUDIT_HANDLER,),
            event_scope=EventScope.ORGANIZATION,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=USER_LOGGED_IN,
            schema_version=1,
            payload_model=UserLoggedInPayload,
            handler_names=(PRODUCT_ANALYTICS_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=USER_SIGNED_UP,
            schema_version=1,
            payload_model=UserSignedUpPayload,
            handler_names=(PRODUCT_ANALYTICS_HANDLER,),
            event_scope=EventScope.PLATFORM,
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name=USER_ONBOARDING_COMPLETED,
            schema_version=1,
            payload_model=UserOnboardingCompletedPayload,
            handler_names=(PRODUCT_ANALYTICS_HANDLER,),
        )
    )
    for event_name, payload_model in (
        (COMMUNICATION_CONNECTION_CREATED, CommunicationConnectionCreatedPayload),
        (TELEGRAM_ACCOUNT_LINKED, TelegramAccountLinkedPayload),
        (TELEGRAM_ACCOUNT_UNLINKED, TelegramAccountUnlinkedPayload),
        (TELEGRAM_FIRST_MESSAGE_RECEIVED, TelegramFirstMessageReceivedPayload),
    ):
        registry.register(
            DomainEventDefinition(
                event_name=event_name,
                schema_version=1,
                payload_model=payload_model,
                handler_names=(PRODUCT_ANALYTICS_HANDLER,),
                event_scope=EventScope.ORGANIZATION,
            )
        )
    for event_name, payload_model in (
        (COMMUNICATION_CONNECTION_HEALTH_CHANGED, CommunicationConnectionHealthChangedPayload),
        (COMMUNICATION_CONNECTION_RECONNECT_REQUESTED, CommunicationConnectionReconnectRequestedPayload),
        (COMMUNICATION_DELIVERY_DEAD_LETTERED, CommunicationDeliveryDeadLetteredPayload),
        (COMMUNICATION_DELIVERY_RETRY_REQUESTED, CommunicationDeliveryRetryRequestedPayload),
        (COMMUNICATION_DELIVERY_RECOVERED, CommunicationDeliveryRecoveredPayload),
    ):
        registry.register(
            DomainEventDefinition(
                event_name=event_name,
                schema_version=1,
                payload_model=payload_model,
                handler_names=(SECURITY_AUDIT_HANDLER,),
                event_scope=EventScope.ORGANIZATION,
            )
        )
    return registry


EVENT_REGISTRY = build_default_event_registry()
