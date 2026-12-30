from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import ClassVar
from uuid import UUID

import sqlalchemy as sa
from injector import inject, singleton
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Column, Field, Session, select

from api.domains.events.catalog import (
    AGENT_ACCESS_GRANTED,
    AGENT_ACCESS_REVOKED,
    AGENT_AGENT_SIZE_CHANGED,
    AGENT_AGENT_STORAGE_SIZE_CHANGED,
    AGENT_ANOMALY_ACKNOWLEDGED,
    AGENT_ANOMALY_OVERRIDE_CHANGED,
    AGENT_ANOMALY_RESOLVED,
    AGENT_BROWSER_CHANGED,
    AGENT_DELETED,
    AGENT_FILE_SYNC_DISABLED,
    AGENT_FILE_SYNC_ENABLED,
    AGENT_GENERAL_ACCESS_CHANGED,
    AGENT_LISTEN_IN_TOOLS_CHANGED,
    AGENT_LLM_BUDGET_CHANGED,
    AGENT_MANAGED_UPDATE_BACKUP_SKIPPED,
    AGENT_MEMORY_DISABLED,
    AGENT_MEMORY_ENABLED,
    AGENT_MEMORY_GRANT_CREATED,
    AGENT_MEMORY_GRANT_REVOKED,
    AGENT_QUARANTINE_RELEASED,
    AGENT_QUARANTINED,
    AGENT_RESTORE_POINT_CREATED,
    AGENT_RESTORE_POINT_DELETED,
    AGENT_RESTORE_POINT_RESTORED,
    AGENT_SECRET_ADDED,
    AGENT_SECRET_REMOVED,
    AGENT_SECRET_UPDATED,
    AGENT_TEMPLATE_OVERRIDE_DRAFT_SAVED,
    AGENT_TEMPLATE_OVERRIDE_PUBLISHED,
    AGENT_TEMPLATE_OVERRIDE_SELECTED,
    AGENT_UPDATED,
    AGENT_WEBHOOK_CREATED,
    AGENT_WEBHOOK_RETIRED,
    AGENT_WEBHOOK_ROTATED,
    API_KEY_CREATED,
    API_KEY_REVOKED,
    COMMUNICATION_CONNECTION_HEALTH_CHANGED,
    COMMUNICATION_CONNECTION_RECONNECT_REQUESTED,
    COMMUNICATION_DELIVERY_DEAD_LETTERED,
    COMMUNICATION_DELIVERY_RECOVERED,
    COMMUNICATION_DELIVERY_RETRY_REQUESTED,
    CONNECTED_APP_AUTHORIZED,
    CONNECTED_APP_REVOKED,
    ORGANIZATION_AGENT_LIMIT_CHANGED,
    ORGANIZATION_AGENT_SETTINGS_CHANGED,
    ORGANIZATION_AGENT_SIZES_CHANGED,
    ORGANIZATION_AGENT_STORAGE_SIZES_CHANGED,
    ORGANIZATION_ANOMALY_ALERTS_CHANGED,
    ORGANIZATION_ANOMALY_DETECTION_CHANGED,
    ORGANIZATION_BOT_LIMIT_CHANGED,
    ORGANIZATION_LLM_BUDGET_CHANGED,
    ORGANIZATION_MCP_SERVER_CREATED,
    ORGANIZATION_MCP_SERVER_DELETED,
    ORGANIZATION_MCP_SERVER_UPDATED,
    ORGANIZATION_MEMBER_ADDED,
    ORGANIZATION_MEMBER_REMOVED,
    ORGANIZATION_MODEL_ALLOWLIST_CHANGED,
    ORGANIZATION_NETWORK_ACCESS_CHANGED,
    ORGANIZATION_OWNERSHIP_TRANSFERRED,
    ORGANIZATION_ROLE_CHANGED,
    ORGANIZATION_SUBSCRIPTION_CHANGED,
    ORGANIZATION_SUBSCRIPTION_ENDED,
    ORGANIZATION_SUBSCRIPTION_RENEWED,
    ORGANIZATION_SUBSCRIPTION_STARTED,
    ORGANIZATION_TIER_CHANGED,
    ORGANIZATION_TIER_HOLDS_CHANGED,
    ORGANIZATION_TRIAL_ENDED,
    ORGANIZATION_TRIAL_EXPIRED,
    ORGANIZATION_VALUE_SETTINGS_CHANGED,
    PLATFORM_AGENT_LEFTOVERS_REMOVED,
    PLATFORM_AGENT_SIZE_CHANGED,
    PLATFORM_AGENT_SIZE_CREATED,
    PLATFORM_AGENT_SIZE_DELETED,
    PLATFORM_AGENT_STORAGE_SIZE_CHANGED,
    PLATFORM_AGENT_STORAGE_SIZE_CREATED,
    PLATFORM_AGENT_STORAGE_SIZE_DELETED,
    PLATFORM_ANOMALY_DETECTION_CHANGED,
    PLATFORM_BILLING_SETTINGS_CHANGED,
    PLATFORM_CREDIT_PURCHASE_UNAPPLIED,
    PLATFORM_DECISION_MODEL_CHANGED,
    PLATFORM_DEFAULT_MODEL_CHANGED,
    PLATFORM_IDLE_AUTOSTOP_CHANGED,
    PLATFORM_LLM_PROVIDER_CHANGED,
    PLATFORM_LLM_PROVIDER_CREATED,
    PLATFORM_LLM_PROVIDER_DELETED,
    PLATFORM_LLM_PROVIDER_MODELS_CHANGED,
    PLATFORM_LLM_PROVIDER_ORGANIZATIONS_CHANGED,
    PLATFORM_LLM_PROVIDER_PLATFORM_FEATURES_CHANGED,
    PLATFORM_MEMORY_MODEL_CHANGED,
    PLATFORM_ORGANIZATION_SETTINGS_CHANGED,
    PLATFORM_PLAYBOOK_MODEL_CHANGED,
    PLATFORM_RESOURCE_LIMITS_CHANGED,
    PLATFORM_TIER_CHANGED,
    PLATFORM_TIER_CREATED,
    PLATFORM_TIER_DELETED,
    PLATFORM_TRIAL_SETTINGS_CHANGED,
    PLATFORM_USER_PRIVILEGE_GRANTED,
    PLATFORM_USER_PRIVILEGE_REVOKED,
    PLATFORM_USER_VIEWER_GRANTED,
    PLATFORM_USER_VIEWER_REVOKED,
    PLATFORM_WORKFLOW_AUTHORING_CHANGED,
    PLAYBOOK_EXTRACTION_REQUESTED,
    SECURITY_AUDIT_HANDLER,
    SHARED_TRANSCRIPT_CREATED,
    SHARED_TRANSCRIPT_RESTORED,
    SHARED_TRANSCRIPT_REVOKED,
    SHARED_TRANSCRIPT_TAKEN_DOWN,
    TEMPLATE_CREATED,
    TEMPLATE_DELETED,
    TEMPLATE_UPDATED,
)
from api.domains.events.handlers import EventDeliveryContext, SupportedEvent
from api.domains.events.models import DomainEventEnvelope, EventScope
from api.infrastructure.postgres.models import BaseModel
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate


class SecurityAuditRecord(BaseModel, table=True):
    __tablename__: str = "security_audit_record"
    __table_args__ = (
        sa.UniqueConstraint("event_id", name="uq_security_audit_record_event_id"),
        sa.Index("ix_security_audit_record_scope_occurred", "event_scope", "occurred_at"),
        sa.Index("ix_security_audit_record_organization_occurred", "organization_id", "occurred_at"),
        sa.Index("ix_security_audit_record_subject", "subject_type", "subject_id"),
    )

    # Identity references intentionally have no foreign keys. Audit evidence and
    # display snapshots must survive later deletion of product entities.
    event_id: UUID = Field(nullable=False)
    event_scope: EventScope = Field(sa_column=Column(sa.String(32), nullable=False))
    organization_id: UUID | None = Field(default=None, nullable=True)
    action: str = Field(nullable=False, max_length=255)
    occurred_at: datetime = Field(sa_type=sa.DateTime(timezone=True), nullable=False)  # type: ignore
    actor_type: str = Field(nullable=False, max_length=32)
    actor_id: str = Field(nullable=False, max_length=255)
    actor_display: str | None = Field(default=None, nullable=True, max_length=320)
    subject_type: str = Field(nullable=False, max_length=32)
    subject_id: str = Field(nullable=False, max_length=255)
    subject_display: str | None = Field(default=None, nullable=True, max_length=320)
    reason: str | None = Field(default=None, nullable=True, max_length=1000)
    details: dict = Field(sa_column=Column(JSONB, nullable=False))


@inject
@singleton
@dataclass
class SecurityAuditRepository:
    delegate: PostgresRepositoryDelegate

    def get_by_event_id(self, event_id: UUID) -> SecurityAuditRecord | None:
        with Session(self.delegate.engine) as session:
            return session.exec(
                select(SecurityAuditRecord).where(SecurityAuditRecord.event_id == event_id)
            ).one_or_none()

    def save_if_absent(self, record: SecurityAuditRecord) -> SecurityAuditRecord:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            existing = session.exec(
                select(SecurityAuditRecord).where(SecurityAuditRecord.event_id == record.event_id)
            ).one_or_none()
            if existing is not None:
                return existing
            session.add(record)
            session.commit()
            return record


@inject
@dataclass
class SecurityAuditProjection:
    repository: SecurityAuditRepository

    name: ClassVar[str] = SECURITY_AUDIT_HANDLER
    supported_events: ClassVar[Sequence[SupportedEvent]] = (
        SupportedEvent(API_KEY_CREATED, 1),
        SupportedEvent(API_KEY_REVOKED, 1),
        SupportedEvent(CONNECTED_APP_AUTHORIZED, 1),
        SupportedEvent(CONNECTED_APP_REVOKED, 1),
        SupportedEvent(ORGANIZATION_ROLE_CHANGED, 1),
        SupportedEvent(AGENT_ACCESS_GRANTED, 1),
        SupportedEvent(AGENT_ACCESS_REVOKED, 1),
        SupportedEvent(AGENT_GENERAL_ACCESS_CHANGED, 1),
        SupportedEvent(AGENT_TEMPLATE_OVERRIDE_DRAFT_SAVED, 1),
        SupportedEvent(AGENT_TEMPLATE_OVERRIDE_PUBLISHED, 1),
        SupportedEvent(AGENT_TEMPLATE_OVERRIDE_SELECTED, 1),
        SupportedEvent(PLATFORM_MEMORY_MODEL_CHANGED, 1),
        SupportedEvent(PLATFORM_PLAYBOOK_MODEL_CHANGED, 1),
        SupportedEvent(PLATFORM_DECISION_MODEL_CHANGED, 1),
        SupportedEvent(PLATFORM_ANOMALY_DETECTION_CHANGED, 1),
        SupportedEvent(PLATFORM_DEFAULT_MODEL_CHANGED, 1),
        SupportedEvent(PLATFORM_IDLE_AUTOSTOP_CHANGED, 1),
        SupportedEvent(PLATFORM_AGENT_LEFTOVERS_REMOVED, 1),
        SupportedEvent(PLATFORM_LLM_PROVIDER_CREATED, 1),
        SupportedEvent(PLATFORM_LLM_PROVIDER_CHANGED, 1),
        SupportedEvent(PLATFORM_LLM_PROVIDER_DELETED, 1),
        SupportedEvent(PLATFORM_LLM_PROVIDER_MODELS_CHANGED, 1),
        SupportedEvent(PLATFORM_LLM_PROVIDER_ORGANIZATIONS_CHANGED, 1),
        SupportedEvent(PLATFORM_LLM_PROVIDER_PLATFORM_FEATURES_CHANGED, 1),
        SupportedEvent(PLATFORM_WORKFLOW_AUTHORING_CHANGED, 1),
        SupportedEvent(PLATFORM_USER_PRIVILEGE_GRANTED, 1),
        SupportedEvent(PLATFORM_USER_PRIVILEGE_REVOKED, 1),
        SupportedEvent(PLATFORM_USER_VIEWER_GRANTED, 1),
        SupportedEvent(PLATFORM_USER_VIEWER_REVOKED, 1),
        SupportedEvent(PLATFORM_RESOURCE_LIMITS_CHANGED, 1),
        SupportedEvent(PLATFORM_AGENT_SIZE_CREATED, 1),
        SupportedEvent(PLATFORM_AGENT_SIZE_CHANGED, 1),
        SupportedEvent(PLATFORM_AGENT_SIZE_DELETED, 1),
        SupportedEvent(PLATFORM_AGENT_STORAGE_SIZE_CREATED, 1),
        SupportedEvent(PLATFORM_AGENT_STORAGE_SIZE_CHANGED, 1),
        SupportedEvent(PLATFORM_AGENT_STORAGE_SIZE_DELETED, 1),
        SupportedEvent(PLATFORM_TIER_CREATED, 1),
        SupportedEvent(PLATFORM_TIER_CHANGED, 1),
        SupportedEvent(PLATFORM_TIER_DELETED, 1),
        SupportedEvent(PLATFORM_TRIAL_SETTINGS_CHANGED, 1),
        SupportedEvent(PLATFORM_BILLING_SETTINGS_CHANGED, 1),
        SupportedEvent(PLATFORM_CREDIT_PURCHASE_UNAPPLIED, 1),
        SupportedEvent(PLATFORM_ORGANIZATION_SETTINGS_CHANGED, 1),
        SupportedEvent(AGENT_UPDATED, 1),
        SupportedEvent(AGENT_DELETED, 1),
        SupportedEvent(AGENT_RESTORE_POINT_CREATED, 1),
        SupportedEvent(AGENT_RESTORE_POINT_RESTORED, 1),
        SupportedEvent(AGENT_RESTORE_POINT_DELETED, 1),
        SupportedEvent(AGENT_MANAGED_UPDATE_BACKUP_SKIPPED, 1),
        SupportedEvent(AGENT_SECRET_ADDED, 1),
        SupportedEvent(AGENT_SECRET_UPDATED, 1),
        SupportedEvent(AGENT_SECRET_REMOVED, 1),
        SupportedEvent(AGENT_WEBHOOK_CREATED, 1),
        SupportedEvent(AGENT_WEBHOOK_ROTATED, 1),
        SupportedEvent(AGENT_WEBHOOK_RETIRED, 1),
        SupportedEvent(AGENT_MEMORY_ENABLED, 1),
        SupportedEvent(AGENT_MEMORY_DISABLED, 1),
        SupportedEvent(AGENT_FILE_SYNC_ENABLED, 1),
        SupportedEvent(AGENT_FILE_SYNC_DISABLED, 1),
        SupportedEvent(SHARED_TRANSCRIPT_CREATED, 1),
        SupportedEvent(SHARED_TRANSCRIPT_REVOKED, 1),
        SupportedEvent(SHARED_TRANSCRIPT_TAKEN_DOWN, 1),
        SupportedEvent(SHARED_TRANSCRIPT_RESTORED, 1),
        SupportedEvent(AGENT_MEMORY_GRANT_CREATED, 1),
        SupportedEvent(AGENT_MEMORY_GRANT_REVOKED, 1),
        SupportedEvent(PLAYBOOK_EXTRACTION_REQUESTED, 1),
        SupportedEvent(TEMPLATE_CREATED, 1),
        SupportedEvent(TEMPLATE_UPDATED, 1),
        SupportedEvent(TEMPLATE_DELETED, 1),
        SupportedEvent(ORGANIZATION_MODEL_ALLOWLIST_CHANGED, 1),
        SupportedEvent(ORGANIZATION_AGENT_SETTINGS_CHANGED, 1),
        SupportedEvent(ORGANIZATION_ANOMALY_DETECTION_CHANGED, 1),
        SupportedEvent(ORGANIZATION_ANOMALY_ALERTS_CHANGED, 1),
        SupportedEvent(ORGANIZATION_NETWORK_ACCESS_CHANGED, 1),
        SupportedEvent(AGENT_ANOMALY_OVERRIDE_CHANGED, 1),
        SupportedEvent(AGENT_ANOMALY_ACKNOWLEDGED, 1),
        SupportedEvent(AGENT_ANOMALY_RESOLVED, 1),
        SupportedEvent(AGENT_QUARANTINED, 1),
        SupportedEvent(AGENT_QUARANTINE_RELEASED, 1),
        SupportedEvent(ORGANIZATION_LLM_BUDGET_CHANGED, 1),
        SupportedEvent(ORGANIZATION_TRIAL_ENDED, 1),
        SupportedEvent(ORGANIZATION_AGENT_SIZES_CHANGED, 1),
        SupportedEvent(AGENT_AGENT_SIZE_CHANGED, 1),
        SupportedEvent(ORGANIZATION_AGENT_STORAGE_SIZES_CHANGED, 1),
        SupportedEvent(AGENT_AGENT_STORAGE_SIZE_CHANGED, 1),
        SupportedEvent(AGENT_BROWSER_CHANGED, 1),
        SupportedEvent(AGENT_LISTEN_IN_TOOLS_CHANGED, 1),
        SupportedEvent(ORGANIZATION_TRIAL_EXPIRED, 1),
        SupportedEvent(ORGANIZATION_AGENT_LIMIT_CHANGED, 1),
        SupportedEvent(ORGANIZATION_BOT_LIMIT_CHANGED, 1),
        SupportedEvent(ORGANIZATION_TIER_CHANGED, 1),
        SupportedEvent(ORGANIZATION_TIER_HOLDS_CHANGED, 1),
        SupportedEvent(ORGANIZATION_SUBSCRIPTION_STARTED, 1),
        SupportedEvent(ORGANIZATION_SUBSCRIPTION_CHANGED, 1),
        SupportedEvent(ORGANIZATION_SUBSCRIPTION_RENEWED, 1),
        SupportedEvent(ORGANIZATION_SUBSCRIPTION_ENDED, 1),
        SupportedEvent(AGENT_LLM_BUDGET_CHANGED, 1),
        SupportedEvent(ORGANIZATION_VALUE_SETTINGS_CHANGED, 1),
        SupportedEvent(ORGANIZATION_MCP_SERVER_CREATED, 1),
        SupportedEvent(ORGANIZATION_MCP_SERVER_UPDATED, 1),
        SupportedEvent(ORGANIZATION_MCP_SERVER_DELETED, 1),
        SupportedEvent(ORGANIZATION_MEMBER_ADDED, 1),
        SupportedEvent(ORGANIZATION_MEMBER_REMOVED, 1),
        SupportedEvent(ORGANIZATION_OWNERSHIP_TRANSFERRED, 1),
        SupportedEvent(COMMUNICATION_CONNECTION_HEALTH_CHANGED, 1),
        SupportedEvent(COMMUNICATION_CONNECTION_RECONNECT_REQUESTED, 1),
        SupportedEvent(COMMUNICATION_DELIVERY_DEAD_LETTERED, 1),
        SupportedEvent(COMMUNICATION_DELIVERY_RETRY_REQUESTED, 1),
        SupportedEvent(COMMUNICATION_DELIVERY_RECOVERED, 1),
    )

    def handle(self, event: DomainEventEnvelope, context: EventDeliveryContext) -> None:
        del context
        self.repository.save_if_absent(
            SecurityAuditRecord(
                event_id=event.event_id,
                event_scope=event.event_scope,
                organization_id=event.organization_id,
                action=event.event_name,
                occurred_at=event.occurred_at,
                actor_type=event.actor.type.value,
                actor_id=str(event.actor.id),
                actor_display=event.payload.get("actor_display"),
                subject_type=event.subject.type.value,
                subject_id=str(event.subject.id),
                subject_display=event.payload.get("subject_display"),
                reason=event.payload.get("reason"),
                details=event.payload,
            )
        )
