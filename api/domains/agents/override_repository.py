from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from injector import inject, singleton
from sqlalchemy import func
from sqlmodel import Session, col, delete, select

from api.domains.agents.models import (
    Agent,
    AgentRestorePoint,
    AgentSkill,
    AgentTemplateOverrideDraft,
    AgentTemplateOverrideDraftSkill,
    AgentTemplateOverrideSourceType,
    AgentTemplateOverrideVersion,
    AgentTemplateOverrideVersionSkill,
)
from api.domains.events import ActorIdentity, SubjectIdentity, SubjectIdentityType
from api.domains.events.catalog import (
    AGENT_TEMPLATE_OVERRIDE_DRAFT_SAVED,
    AGENT_TEMPLATE_OVERRIDE_PUBLISHED,
    AGENT_TEMPLATE_OVERRIDE_SELECTED,
    AGENT_UPDATED,
    EVENT_REGISTRY,
)
from api.domains.events.repository import OutboxMessageRepository
from api.domains.skills.models import Skill
from api.domains.templates.models import AgentTemplate, PlatformTemplate
from api.domains.users.models import User
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate

SNAPSHOT_FIELDS: tuple[str, ...] = (
    "source_type",
    "source_template_key",
    "source_template_version",
    "source_platform_template_id",
    "source_agent_template_id",
    "template_name",
    "description",
    "soul_md",
    "identity_md",
    "user_md",
    "tools_md",
    "agents_md",
    "boot_md",
    "bootstrap_md",
    "heartbeat_md",
)


class AgentOverrideConcurrencyError(RuntimeError):
    """Raised when a draft or Agent pin changed after the caller read it."""


@dataclass(frozen=True)
class AgentOverrideSource:
    source_type: AgentTemplateOverrideSourceType
    template_key: str
    version: int
    platform_template_id: UUID | None = None
    agent_template_id: UUID | None = None


@dataclass(frozen=True)
class AgentOverrideSnapshot:
    source: AgentOverrideSource
    template_name: str
    description: str | None
    soul_md: str
    identity_md: str
    user_md: str
    tools_md: str
    agents_md: str
    boot_md: str
    bootstrap_md: str
    heartbeat_md: str
    required_skill_map: Mapping[UUID, tuple[int, str | None]]

    @classmethod
    def from_template(
        cls,
        template: AgentTemplate | PlatformTemplate,
        required_skill_map: Mapping[UUID, tuple[int, str | None]],
    ) -> AgentOverrideSnapshot:
        if isinstance(template, PlatformTemplate):
            source = AgentOverrideSource(
                source_type=AgentTemplateOverrideSourceType.PLATFORM,
                template_key=template.template_key,
                version=template.version,
                platform_template_id=template.id,
            )
        else:
            source = AgentOverrideSource(
                source_type=AgentTemplateOverrideSourceType.ORGANIZATION,
                template_key=template.template_key,
                version=template.version,
                agent_template_id=template.id,
            )
        return cls(
            source=source,
            template_name=template.template_name,
            description=template.description,
            soul_md=template.soul_md,
            identity_md=template.identity_md,
            user_md=template.user_md,
            tools_md=template.tools_md,
            agents_md=template.agents_md,
            boot_md=template.boot_md,
            bootstrap_md=template.bootstrap_md,
            heartbeat_md=template.heartbeat_md,
            required_skill_map=required_skill_map,
        )

    @classmethod
    def from_override_version(
        cls,
        version: AgentTemplateOverrideVersion,
        required_skill_map: Mapping[UUID, tuple[int, str | None]],
    ) -> AgentOverrideSnapshot:
        return cls(
            source=AgentOverrideSource(
                source_type=version.source_type,
                template_key=version.source_template_key,
                version=version.source_template_version,
                platform_template_id=version.source_platform_template_id,
                agent_template_id=version.source_agent_template_id,
            ),
            template_name=version.template_name,
            description=version.description,
            soul_md=version.soul_md,
            identity_md=version.identity_md,
            user_md=version.user_md,
            tools_md=version.tools_md,
            agents_md=version.agents_md,
            boot_md=version.boot_md,
            bootstrap_md=version.bootstrap_md,
            heartbeat_md=version.heartbeat_md,
            required_skill_map=required_skill_map,
        )

    def model_values(self) -> dict[str, Any]:
        return {
            "source_type": self.source.source_type,
            "source_template_key": self.source.template_key,
            "source_template_version": self.source.version,
            "source_platform_template_id": self.source.platform_template_id,
            "source_agent_template_id": self.source.agent_template_id,
            "template_name": self.template_name,
            "description": self.description,
            "soul_md": self.soul_md,
            "identity_md": self.identity_md,
            "user_md": self.user_md,
            "tools_md": self.tools_md,
            "agents_md": self.agents_md,
            "boot_md": self.boot_md,
            "bootstrap_md": self.bootstrap_md,
            "heartbeat_md": self.heartbeat_md,
        }


@inject
@singleton
class AgentOverrideRepository:
    def __init__(self, delegate: PostgresRepositoryDelegate, outbox_repository: OutboxMessageRepository):
        self.delegate = delegate
        self.outbox_repository = outbox_repository

    def get_draft(self, agent_id: UUID, organization_id: UUID) -> AgentTemplateOverrideDraft | None:
        with Session(self.delegate.engine) as session:
            return session.exec(
                select(AgentTemplateOverrideDraft).where(
                    col(AgentTemplateOverrideDraft.agent_id) == agent_id,
                    col(AgentTemplateOverrideDraft.organization_id) == organization_id,
                )
            ).first()

    def get_versions(self, agent_id: UUID, organization_id: UUID) -> list[AgentTemplateOverrideVersion]:
        with Session(self.delegate.engine) as session:
            return list(
                session.exec(
                    select(AgentTemplateOverrideVersion)
                    .where(
                        col(AgentTemplateOverrideVersion.agent_id) == agent_id,
                        col(AgentTemplateOverrideVersion.organization_id) == organization_id,
                    )
                    .order_by(col(AgentTemplateOverrideVersion.version).desc())
                ).all()
            )

    def get_version(self, agent_id: UUID, organization_id: UUID, version: int) -> AgentTemplateOverrideVersion | None:
        with Session(self.delegate.engine) as session:
            return session.exec(
                select(AgentTemplateOverrideVersion).where(
                    col(AgentTemplateOverrideVersion.agent_id) == agent_id,
                    col(AgentTemplateOverrideVersion.organization_id) == organization_id,
                    col(AgentTemplateOverrideVersion.version) == version,
                )
            ).first()

    def get_version_by_id(
        self,
        agent_id: UUID,
        organization_id: UUID,
        version_id: UUID,
    ) -> AgentTemplateOverrideVersion | None:
        with Session(self.delegate.engine) as session:
            return session.exec(
                select(AgentTemplateOverrideVersion).where(
                    col(AgentTemplateOverrideVersion.id) == version_id,
                    col(AgentTemplateOverrideVersion.agent_id) == agent_id,
                    col(AgentTemplateOverrideVersion.organization_id) == organization_id,
                )
            ).first()

    def get_draft_skill_map(self, draft_id: UUID) -> dict[UUID, tuple[int, str | None]]:
        with Session(self.delegate.engine) as session:
            return {
                skill_id: (skill_version, group_key)
                for skill_id, skill_version, group_key in session.exec(
                    select(
                        AgentTemplateOverrideDraftSkill.skill_id,
                        AgentTemplateOverrideDraftSkill.skill_version,
                        AgentTemplateOverrideDraftSkill.group_key,
                    ).where(col(AgentTemplateOverrideDraftSkill.draft_id) == draft_id)
                ).all()
            }

    def get_draft_skill_map_for_agent(
        self,
        agent_id: UUID,
        organization_id: UUID,
    ) -> dict[UUID, tuple[int, str | None]]:
        with Session(self.delegate.engine) as session:
            draft_id = session.exec(
                select(AgentTemplateOverrideDraft.id).where(
                    col(AgentTemplateOverrideDraft.agent_id) == agent_id,
                    col(AgentTemplateOverrideDraft.organization_id) == organization_id,
                )
            ).first()
        return self.get_draft_skill_map(draft_id) if draft_id is not None else {}

    def get_version_skill_map(self, version_id: UUID) -> dict[UUID, tuple[int, str | None]]:
        with Session(self.delegate.engine) as session:
            return {
                skill_id: (skill_version, group_key)
                for skill_id, skill_version, group_key in session.exec(
                    select(
                        AgentTemplateOverrideVersionSkill.skill_id,
                        AgentTemplateOverrideVersionSkill.skill_version,
                        AgentTemplateOverrideVersionSkill.group_key,
                    ).where(col(AgentTemplateOverrideVersionSkill.version_id) == version_id)
                ).all()
            }

    def get_skills_for_draft(self, draft_id: UUID) -> list[tuple[Skill, int, str | None]]:
        with Session(self.delegate.engine) as session:
            return list(
                session.exec(
                    select(
                        Skill, AgentTemplateOverrideDraftSkill.skill_version, AgentTemplateOverrideDraftSkill.group_key
                    )
                    .join(
                        AgentTemplateOverrideDraftSkill,
                        col(AgentTemplateOverrideDraftSkill.skill_id) == col(Skill.id),
                    )
                    .where(col(AgentTemplateOverrideDraftSkill.draft_id) == draft_id)
                    .order_by(col(AgentTemplateOverrideDraftSkill.group_key).nulls_first(), col(Skill.name))
                ).all()
            )

    def get_skills_for_version(self, version_id: UUID) -> list[tuple[Skill, int, str | None]]:
        return self.get_skills_for_versions([version_id]).get(version_id, [])

    def get_skills_for_versions(
        self,
        version_ids: Collection[UUID],
    ) -> dict[UUID, list[tuple[Skill, int, str | None]]]:
        ids = list(version_ids)
        result: dict[UUID, list[tuple[Skill, int, str | None]]] = {version_id: [] for version_id in ids}
        if not ids:
            return result
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(AgentTemplateOverrideVersionSkill, Skill)
                .join(Skill, col(AgentTemplateOverrideVersionSkill.skill_id) == col(Skill.id))
                .where(col(AgentTemplateOverrideVersionSkill.version_id).in_(ids))
                .order_by(
                    col(AgentTemplateOverrideVersionSkill.version_id),
                    col(AgentTemplateOverrideVersionSkill.group_key).nulls_first(),
                    col(Skill.name),
                )
            ).all()
            for link, skill in rows:
                result[link.version_id].append((skill, link.skill_version, link.group_key))
        return result

    def get_author(self, user_id: UUID | None) -> User | None:
        if user_id is None:
            return None
        return self.get_authors([user_id]).get(user_id)

    def get_authors(self, user_ids: Collection[UUID]) -> dict[UUID, User]:
        ids = list(user_ids)
        if not ids:
            return {}
        with Session(self.delegate.engine) as session:
            users = session.exec(select(User).where(col(User.id).in_(ids))).all()
        return {user.id: user for user in users}

    def create_draft(
        self,
        draft: AgentTemplateOverrideDraft,
        snapshot: AgentOverrideSnapshot,
        *,
        expected_pin_type: str,
        expected_pin_id: UUID,
        actor: ActorIdentity,
        actor_display: str,
        correlation_id: UUID | None = None,
    ) -> AgentTemplateOverrideDraft:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            agent = self._lock_agent(session, draft.agent_id, draft.organization_id)
            if agent is None:
                raise ValueError("Agent not found")
            existing = session.exec(
                select(AgentTemplateOverrideDraft)
                .where(
                    col(AgentTemplateOverrideDraft.agent_id) == draft.agent_id,
                    col(AgentTemplateOverrideDraft.organization_id) == draft.organization_id,
                )
                .with_for_update()
            ).first()
            if existing is not None:
                return existing
            if not self._pin_matches(agent, expected_pin_type, expected_pin_id):
                raise AgentOverrideConcurrencyError("The Agent's active Template changed; reload and try again")

            session.add(draft)
            session.flush()
            self._replace_draft_skills(session, draft.id, snapshot.required_skill_map)
            self._stage_draft_saved_event(
                session,
                draft,
                agent,
                created=True,
                actor=actor,
                actor_display=actor_display,
                correlation_id=correlation_id,
            )
            session.commit()
            session.refresh(draft)
            return draft

    def update_draft(
        self,
        agent_id: UUID,
        organization_id: UUID,
        updates: Mapping[str, object],
        skill_map: Mapping[UUID, tuple[int, str | None]] | None,
        *,
        expected_updated_at: datetime,
        actor: ActorIdentity,
        actor_display: str,
        correlation_id: UUID | None = None,
    ) -> AgentTemplateOverrideDraft:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            agent = self._lock_agent(session, agent_id, organization_id)
            if agent is None:
                raise ValueError("Agent not found")
            draft = session.exec(
                select(AgentTemplateOverrideDraft)
                .where(
                    col(AgentTemplateOverrideDraft.agent_id) == agent_id,
                    col(AgentTemplateOverrideDraft.organization_id) == organization_id,
                )
                .with_for_update()
            ).first()
            if draft is None:
                raise ValueError("Draft not found")
            self._check_timestamp(draft.updated_at, expected_updated_at)
            for field, value in updates.items():
                if field in SNAPSHOT_FIELDS:
                    setattr(draft, field, value)
            session.add(draft)
            if skill_map is not None:
                self._replace_draft_skills(session, draft.id, skill_map)
            self._stage_draft_saved_event(
                session,
                draft,
                agent,
                created=False,
                actor=actor,
                actor_display=actor_display,
                correlation_id=correlation_id,
            )
            session.commit()
            session.refresh(draft)
            return draft

    def publish_draft(
        self,
        agent_id: UUID,
        organization_id: UUID,
        *,
        actor_user_id: UUID,
        expected_updated_at: datetime,
        actor: ActorIdentity,
        actor_display: str,
        correlation_id: UUID | None = None,
    ) -> AgentTemplateOverrideVersion:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            agent = self._lock_agent(session, agent_id, organization_id)
            if agent is None:
                raise ValueError("Agent not found")
            draft = session.exec(
                select(AgentTemplateOverrideDraft)
                .where(
                    col(AgentTemplateOverrideDraft.agent_id) == agent_id,
                    col(AgentTemplateOverrideDraft.organization_id) == organization_id,
                )
                .with_for_update()
            ).first()
            if draft is None:
                raise ValueError("Draft not found")
            self._check_timestamp(draft.updated_at, expected_updated_at)
            next_version = (
                session.exec(
                    select(func.max(col(AgentTemplateOverrideVersion.version))).where(
                        col(AgentTemplateOverrideVersion.agent_id) == agent_id,
                        col(AgentTemplateOverrideVersion.organization_id) == organization_id,
                    )
                ).one()
                or 0
            ) + 1
            published = AgentTemplateOverrideVersion(
                organization_id=organization_id,
                agent_id=agent_id,
                version=next_version,
                created_by_user_id=actor_user_id,
                **{field: getattr(draft, field) for field in SNAPSHOT_FIELDS},
            )
            session.add(published)
            session.flush()
            draft_skills = session.exec(
                select(AgentTemplateOverrideDraftSkill).where(col(AgentTemplateOverrideDraftSkill.draft_id) == draft.id)
            ).all()
            session.add_all(
                [
                    AgentTemplateOverrideVersionSkill(
                        version_id=published.id,
                        skill_id=row.skill_id,
                        skill_version=row.skill_version,
                        group_key=row.group_key,
                    )
                    for row in draft_skills
                ]
            )
            session.delete(draft)
            self.outbox_repository.stage(
                session=session,
                registry=EVENT_REGISTRY,
                event=EVENT_REGISTRY.build_event(
                    event_name=AGENT_TEMPLATE_OVERRIDE_PUBLISHED,
                    schema_version=1,
                    occurred_at=datetime.now(UTC),
                    organization_id=organization_id,
                    actor=actor,
                    subject=SubjectIdentity(
                        type=SubjectIdentityType.AGENT, id=agent_id, organization_id=organization_id
                    ),
                    correlation_id=correlation_id or uuid4(),
                    payload={
                        "organization_id": organization_id,
                        "agent_id": agent_id,
                        "override_version_id": published.id,
                        "version": published.version,
                        "template_name": published.template_name,
                        "actor_display": actor_display,
                        "subject_display": agent.name,
                    },
                ),
            )
            session.commit()
            session.refresh(published)
            return published

    def select_pin(
        self,
        agent_id: UUID,
        organization_id: UUID,
        *,
        selection_type: str,
        selected_id: UUID,
        expected_agent_updated_at: datetime,
        actor: ActorIdentity,
        actor_display: str,
        template_key: str | None = None,
        selected_version: int | None = None,
        correlation_id: UUID | None = None,
        skill_pins: Collection[tuple[UUID, int]] = (),
        removed_skill_ids: Collection[UUID] = (),
        scalar_updates: Mapping[str, Any] | None = None,
        restored_configuration_id: UUID | None = None,
        in_transaction: Callable[[Session], None] | None = None,
    ) -> Agent:
        """Move the template pin, and any skill pins and settings that go with it,
        in one transaction: a commit between them would leave the Agent pinned to a
        template its skills do not satisfy."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            agent = self._lock_agent(session, agent_id, organization_id)
            if agent is None:
                raise ValueError("Agent not found")
            self._check_timestamp(agent.updated_at, expected_agent_updated_at)
            if in_transaction is not None:
                in_transaction(session)
            if restored_configuration_id is not None:
                restore_point = session.exec(
                    select(AgentRestorePoint)
                    .where(
                        col(AgentRestorePoint.id) == restored_configuration_id,
                        col(AgentRestorePoint.agent_id) == agent_id,
                    )
                    .with_for_update()
                ).first()
                if restore_point is None:
                    raise AgentOverrideConcurrencyError("Restore point no longer exists")
                # Persist completion with the pins and their audit events. An
                # interrupted transaction leaves the replay discoverable.
                restore_point.reapply_configuration = False
                restore_point.configuration_error = None
                session.add(restore_point)
            agent.platform_template_id = selected_id if selection_type == "platform" else None
            agent.agent_template_id = selected_id if selection_type == "organization" else None
            agent.agent_template_override_version_id = selected_id if selection_type == "override" else None

            field_changes: dict[str, dict[str, Any]] = {}
            for field, new_value in (scalar_updates or {}).items():
                previous_value = getattr(agent, field)
                if previous_value != new_value:
                    field_changes[field] = {"previous": previous_value, "new": new_value}
                    setattr(agent, field, new_value)
            session.add(agent)

            if removed_skill_ids:
                session.exec(
                    delete(AgentSkill)
                    .where(col(AgentSkill.agent_id) == agent_id)
                    .where(col(AgentSkill.skill_id).in_(list(removed_skill_ids)))
                )
            for skill_id, pinned_version in skill_pins:
                row = session.exec(
                    select(AgentSkill)
                    .where(col(AgentSkill.agent_id) == agent_id)
                    .where(col(AgentSkill.skill_id) == skill_id)
                ).first()
                if row is None:
                    session.add(AgentSkill(agent_id=agent_id, skill_id=skill_id, pinned_version=pinned_version))
                else:
                    row.pinned_version = pinned_version
                    session.add(row)

            # Explicit because `onupdate` fires only when the Agent row is dirty: a
            # skill-only selection would otherwise keep a stale
            # `expected_agent_updated_at` acceptable, and that check — above, under
            # the row lock — is what serializes concurrent selections.
            agent.updated_at = datetime.now(UTC)

            if field_changes:
                # The pin change has its own event below.
                self.outbox_repository.stage(
                    session=session,
                    registry=EVENT_REGISTRY,
                    event=EVENT_REGISTRY.build_event(
                        event_name=AGENT_UPDATED,
                        schema_version=1,
                        occurred_at=datetime.now(UTC),
                        organization_id=organization_id,
                        actor=actor,
                        subject=SubjectIdentity(
                            type=SubjectIdentityType.AGENT, id=agent_id, organization_id=organization_id
                        ),
                        correlation_id=correlation_id or uuid4(),
                        payload={
                            "organization_id": organization_id,
                            "agent_id": agent_id,
                            "field_changes": field_changes,
                            "actor_display": actor_display or actor.type.value,
                            "subject_display": agent.name,
                        },
                    ),
                )
            self.outbox_repository.stage(
                session=session,
                registry=EVENT_REGISTRY,
                event=EVENT_REGISTRY.build_event(
                    event_name=AGENT_TEMPLATE_OVERRIDE_SELECTED,
                    schema_version=1,
                    occurred_at=datetime.now(UTC),
                    organization_id=organization_id,
                    actor=actor,
                    subject=SubjectIdentity(
                        type=SubjectIdentityType.AGENT, id=agent_id, organization_id=organization_id
                    ),
                    correlation_id=correlation_id or uuid4(),
                    payload={
                        "organization_id": organization_id,
                        "agent_id": agent_id,
                        "selection_type": selection_type,
                        "selected_id": selected_id,
                        "selected_version": selected_version,
                        "template_key": template_key,
                        "actor_display": actor_display,
                        "subject_display": agent.name,
                    },
                ),
            )
            session.commit()
            session.refresh(agent)
            return agent

    def _stage_draft_saved_event(
        self,
        session: Session,
        draft: AgentTemplateOverrideDraft,
        agent: Agent,
        *,
        created: bool,
        actor: ActorIdentity,
        actor_display: str,
        correlation_id: UUID | None,
    ) -> None:
        self.outbox_repository.stage(
            session=session,
            registry=EVENT_REGISTRY,
            event=EVENT_REGISTRY.build_event(
                event_name=AGENT_TEMPLATE_OVERRIDE_DRAFT_SAVED,
                schema_version=1,
                occurred_at=datetime.now(UTC),
                organization_id=draft.organization_id,
                actor=actor,
                subject=SubjectIdentity(
                    type=SubjectIdentityType.AGENT, id=draft.agent_id, organization_id=draft.organization_id
                ),
                correlation_id=correlation_id or uuid4(),
                payload={
                    "organization_id": draft.organization_id,
                    "agent_id": draft.agent_id,
                    "draft_id": draft.id,
                    "template_name": draft.template_name,
                    "created": created,
                    "actor_display": actor_display,
                    "subject_display": agent.name,
                },
            ),
        )

    @staticmethod
    def _lock_agent(session: Session, agent_id: UUID, organization_id: UUID) -> Agent | None:
        return session.exec(
            select(Agent)
            .where(
                col(Agent.id) == agent_id,
                col(Agent.organization_id) == organization_id,
                col(Agent.deleted_at).is_(None),
            )
            .with_for_update()
        ).first()

    @staticmethod
    def _pin_matches(agent: Agent, pin_type: str, pin_id: UUID) -> bool:
        if pin_type == "platform":
            return agent.platform_template_id == pin_id
        if pin_type == "organization":
            return agent.agent_template_id == pin_id
        if pin_type == "override":
            return agent.agent_template_override_version_id == pin_id
        return False

    @staticmethod
    def _check_timestamp(actual: datetime, expected: datetime) -> None:
        if actual != expected:
            raise AgentOverrideConcurrencyError("The resource changed; reload and try again")

    @staticmethod
    def _replace_draft_skills(
        session: Session,
        draft_id: UUID,
        skill_map: Mapping[UUID, tuple[int, str | None]],
    ) -> None:
        session.exec(
            delete(AgentTemplateOverrideDraftSkill).where(col(AgentTemplateOverrideDraftSkill.draft_id) == draft_id)
        )
        session.add_all(
            [
                AgentTemplateOverrideDraftSkill(
                    draft_id=draft_id,
                    skill_id=skill_id,
                    skill_version=skill_version,
                    group_key=group_key,
                )
                for skill_id, (skill_version, group_key) in skill_map.items()
            ]
        )
