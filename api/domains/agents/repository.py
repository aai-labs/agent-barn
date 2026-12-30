from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar
from uuid import UUID, uuid4

import sqlalchemy as sa
from injector import inject, singleton
from sqlalchemy import exists, func, or_, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased
from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import Session, col, select

from api.domains.agent_memory.repository import stage_agent_memory_cleanup
from api.domains.agent_sizes.models import AgentSize, OrganizationAgentSize
from api.domains.agent_storage_sizes.models import AgentStorageSize, OrganizationAgentStorageSize
from api.domains.agent_tasks.cleanup import stage_agent_task_cleanup
from api.domains.agents.browser import size_holds_browser, storage_holds_browser
from api.domains.agents.exceptions import AgentLimitReached
from api.domains.agents.models import (
    MANAGED_UPDATE_STALE_SECONDS,
    STORAGE_MOVE_ABANDONED_SECONDS,
    STORAGE_MOVE_MAX_AUTOMATIC_RESUMES,
    STORAGE_MOVE_STALE_SECONDS,
    Agent,
    AgentAccess,
    AgentCreatorRead,
    AgentFilter,
    AgentLifecycleEmailReceipt,
    AgentLogSnapshot,
    AgentSecret,
    AgentSecretRead,
    AgentSkill,
    AgentStatus,
    ManagedUpdateOutcome,
    PlatformAgentIdentity,
    PlatformAgentRow,
    PlatformBotRow,
    PlatformFailedAgent,
    SecretProvider,
    StorageMoveOutcome,
    StorageMoveStep,
    takes_agent_limit_place,
)
from api.domains.artifacts.models import ArtifactBucket
from api.domains.communications.email_address_repository import release_agent_email_addresses
from api.domains.communications.models import (
    AgentEmailAddress,
    CommunicationConnection,
    CommunicationDelivery,
    CommunicationDeliveryStatus,
    CommunicationPlatform,
)
from api.domains.communications.transport import NATIVE_PLATFORM_KEYS
from api.domains.events import ActorIdentity, ActorIdentityType, EventDelivery, SubjectIdentity, SubjectIdentityType
from api.domains.events.catalog import (
    AGENT_ACCESS_GRANTED,
    AGENT_ACCESS_REVOKED,
    AGENT_AGENT_SIZE_CHANGED,
    AGENT_AGENT_STORAGE_SIZE_CHANGED,
    AGENT_BROWSER_CHANGED,
    AGENT_CRASHED,
    AGENT_CREATED,
    AGENT_DELETED,
    AGENT_FAILED,
    AGENT_GENERAL_ACCESS_CHANGED,
    AGENT_LISTEN_IN_TOOLS_CHANGED,
    AGENT_LLM_BUDGET_CHANGED,
    AGENT_MANAGED_UPDATE_BACKUP_SKIPPED,
    AGENT_MEMORY_ENABLED,
    AGENT_QUARANTINE_RELEASED,
    AGENT_QUARANTINED,
    AGENT_SECRET_ADDED,
    AGENT_SECRET_REMOVED,
    AGENT_STARTED,
    AGENT_UPDATED,
    EVENT_REGISTRY,
    PLATFORM_AGENT_LEFTOVERS_REMOVED,
)
from api.domains.events.models import DomainEventEnvelope
from api.domains.events.repository import OutboxMessageRepository
from api.domains.integrations.isolation import default_isolation, isolation_read
from api.domains.integrations.models import AgentIntegrationIsolation, AgentIntegrationRuntime
from api.domains.organizations.models import Organization
from api.domains.platform_admin.models import StatsGranularity
from api.domains.rbac.catalog import (
    AGENT_OWNER_ROLE_ID,
    PERMISSION_ID_BY_KEY,
    PermissionKey,
)
from api.domains.rbac.models import (
    AgentAccessRole,
    AgentAccessRolePermission,
    Permission,
)
from api.domains.rbac.policy import AuthorizationScope
from api.domains.users.models import User
from api.domains.users.organization_users.models import OrganizationUser
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.infrastructure.shared.models import Pagination

FAILURE_EMAIL_INTERVAL = timedelta(hours=1)
FAILURE_ACTOR = ActorIdentity(type=ActorIdentityType.SYSTEM, id="agent-failures")
_HEALTH_STATE_COLUMNS = frozenset({"exits_seen_until", "unready_since", "crashed_since"})


@dataclass(frozen=True)
class AgentLifecycleEventResult:
    agent: Agent
    delivery_ids: list[UUID]
    # False when no live row was there to write, so nothing was saved: the Agent was deleted.
    persisted: bool = True


class AgentSizeUnavailable(Exception):
    """The size being chosen was deleted, disabled or withdrawn after it was checked."""


class AgentSizeSetByPlatform(Exception):
    """The Organization tried to change a size a Platform Administrator set."""


class AgentSizeTooSmallForBrowser(Exception):
    """The Agent has Browser on, or is turning it on, and its size has too little memory."""

    def __init__(self, size_name: str, *, set_by_platform: bool = False) -> None:
        super().__init__(size_name)
        self.size_name = size_name
        self.set_by_platform = set_by_platform


class AgentStorageTooSmallForBrowser(Exception):
    """The Agent has Browser on, or is turning it on, and its storage size is too small."""

    def __init__(self, storage_size_name: str, *, set_by_platform: bool = False) -> None:
        super().__init__(storage_size_name)
        self.storage_size_name = storage_size_name
        self.set_by_platform = set_by_platform


class AgentStorageSizeUnavailable(Exception):
    """The storage size being chosen was deleted, disabled or withdrawn after it was checked."""


class AgentStorageSizeSetByPlatform(Exception):
    """The Organization tried to change a storage size a Platform Administrator set."""


class AgentStorageSizeTooSmall(Exception):
    """The storage size is smaller than the Agent's volume already is. A volume claim never
    shrinks, so the Agent's files have to move to a new volume first."""

    def __init__(self, agent_id: UUID, provisioned_storage_bytes: int, requested_storage_bytes: int) -> None:
        super().__init__(f"Agent {agent_id} already has {provisioned_storage_bytes} bytes of storage")
        self.provisioned_storage_bytes = provisioned_storage_bytes
        self.requested_storage_bytes = requested_storage_bytes


@dataclass(frozen=True)
class AgentLifecycleEmailRecipient:
    email: str
    full_name: str | None
    through_bot: bool = False


def agent_scope_predicates(authorization_scope: AuthorizationScope, *, include_deleted: bool = False):
    """SQL predicates for implicit Organization or explicit Agent visibility."""
    predicates = [
        col(Agent.organization_id) == authorization_scope.organization_id,
    ]
    if not include_deleted:
        predicates.append(col(Agent.deleted_at).is_(None))
    if authorization_scope.membership_id is not None:
        if authorization_scope.permission is None:
            raise ValueError("Explicit Agent visibility requires a Permission")
        permission_id = PERMISSION_ID_BY_KEY[authorization_scope.permission]
        read_permission_id = PERMISSION_ID_BY_KEY[PermissionKey.AGENT_READ]
        parent = aliased(Agent)
        parent_reads = [
            exists().where(
                col(AgentAccess.agent_id) == col(Agent.parent_agent_id),
                col(AgentAccess.organization_id) == authorization_scope.organization_id,
                col(AgentAccess.membership_id) == authorization_scope.membership_id,
                col(AgentAccessRolePermission.role_id) == col(AgentAccess.access_role_id),
                col(AgentAccessRolePermission.permission_id) == read_permission_id,
            )
        ]
        if authorization_scope.include_general_access:
            parent_reads.append(
                exists().where(
                    col(parent.id) == col(Agent.parent_agent_id),
                    col(AgentAccessRolePermission.role_id) == col(parent.general_access_role_id),
                    col(AgentAccessRolePermission.permission_id) == read_permission_id,
                )
            )
        predicates.append(or_(col(Agent.parent_agent_id).is_(None), *parent_reads))
        grants = [
            exists().where(
                col(AgentAccess.agent_id).in_([col(Agent.id), col(Agent.parent_agent_id)]),
                col(AgentAccess.organization_id) == authorization_scope.organization_id,
                col(AgentAccess.membership_id) == authorization_scope.membership_id,
                col(AgentAccessRolePermission.role_id) == col(AgentAccess.access_role_id),
                col(AgentAccessRolePermission.permission_id) == permission_id,
            )
        ]
        if authorization_scope.include_general_access:
            grants.append(
                exists().where(
                    col(AgentAccessRolePermission.role_id) == col(Agent.general_access_role_id),
                    col(AgentAccessRolePermission.permission_id) == permission_id,
                )
            )
            grants.append(
                exists().where(
                    col(parent.id) == col(Agent.parent_agent_id),
                    col(AgentAccessRolePermission.role_id) == col(parent.general_access_role_id),
                    col(AgentAccessRolePermission.permission_id) == permission_id,
                )
            )
        predicates.append(or_(*grants))
    return tuple(predicates)


@inject
@singleton
@dataclass
class AgentRepository:
    delegate: PostgresRepositoryDelegate
    outbox_repository: OutboxMessageRepository

    def list_llm_credentials(self, organization_id: UUID) -> list[tuple[UUID, str, str]]:
        """System-only credential projection for one Organization's live Agents.

        Soft-deleted Agents are excluded on purpose: their keys are already blocked,
        so they cannot spend against a team budget and counting them would only make
        an Organization look permanently under-covered.
        """
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(Agent.id, Agent.name, Agent.litellm_key_encrypted).where(
                    col(Agent.organization_id) == organization_id,
                    col(Agent.deleted_at).is_(None),
                    col(Agent.litellm_key_encrypted) != "",
                )
            ).all()
            return [(row[0], row[1], row[2]) for row in rows]

    def list_volume_alert_targets(self) -> list[Agent]:
        """Every live Agent, for the volume alerts pass (AF-543). Platform-wide by design: a
        system pass, never a request."""
        with Session(self.delegate.engine) as session:
            # Not bots: they share their Agent's volume and are never measured on their own.
            query = (
                select(Agent)
                .where(col(Agent.deleted_at).is_(None), col(Agent.parent_agent_id).is_(None))
                .order_by(col(Agent.created_at).asc())
            )
            return list(session.exec(query).all())

    def list_health_check_targets(self) -> list[Agent]:
        with Session(self.delegate.engine) as session:
            query = select(Agent).where(col(Agent.deleted_at).is_(None), col(Agent.status) == AgentStatus.RUNNING)
            return list(session.exec(query.order_by(col(Agent.created_at).asc())).all())

    def record_health_state(
        self, agent_id: UUID, values: dict[str, datetime | None], *, crash_reason: str | None
    ) -> list[UUID]:
        unknown = set(values) - _HEALTH_STATE_COLUMNS
        if unknown:
            raise ValueError(f"not health state columns: {sorted(unknown)}")
        with Session(self.delegate.engine) as session:
            persisted = self._lock_live_agent(session, agent_id)
            if persisted is None or persisted.status != AgentStatus.RUNNING:
                return []
            for name, value in values.items():
                setattr(persisted, name, value)
            flag_modified(persisted, "updated_at")
            session.add(persisted)
            delivery_ids = (
                self._stage_outage(session, persisted, AGENT_CRASHED, crash_reason=crash_reason) if crash_reason else []
            )
            session.commit()
            return delivery_ids

    # The only columns the volume alerts pass writes.
    _VOLUME_STATE_COLUMNS = frozenset(
        {
            "volume_used_bytes",
            "volume_available_bytes",
            "volume_measured_at",
            "volume_not_measured",
            "volume_alerted_level",
        }
    )

    def record_volume_state(
        self,
        agent_id: UUID,
        *,
        as_of: Agent | None = None,
        event: DomainEventEnvelope | None = None,
        **values: object,
    ) -> list[UUID] | None:
        """Write only the volume columns, and stage `event` in the same transaction, returning
        its deliveries to dispatch once committed.

        Only those columns, so the pass never overwrites a change made to the Agent while it
        ran; and not `updated_at`, which says when a person last changed the Agent and guards
        their saves against each other: a pass every 10 minutes must not look like an edit.

        With `as_of`, the Agent as the pass read it, nothing is written or staged, and None is
        returned, if its volume was replaced since: a storage move that finished meanwhile
        forgot the old volume, whose figures and alert must not come back.
        """
        unknown = set(values) - self._VOLUME_STATE_COLUMNS
        if unknown:
            raise ValueError(f"not volume state columns: {sorted(unknown)}")
        conditions = [col(Agent.id) == agent_id]
        if as_of is not None:
            conditions += [
                col(Agent.provisioned_storage_bytes).is_not_distinct_from(as_of.provisioned_storage_bytes),
                col(Agent.storage_move_step).is_not_distinct_from(as_of.storage_move_step),
            ]
        with Session(self.delegate.engine) as session:
            result = session.exec(
                sa.update(Agent).where(*conditions).values(**values, updated_at=col(Agent.updated_at))
            )
            if as_of is not None and result.rowcount == 0:
                session.rollback()
                return None
            delivery_ids: list[UUID] = []
            if event is not None:
                self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
                delivery_ids = self.outbox_repository.delivery_ids_for_event(session, event.event_id)
            session.commit()
        return delivery_ids

    def forget_volume_state(self, agent_id: UUID) -> None:
        """Forget how full the Agent's volume was and the alert it raised, as once the volume
        is replaced. Unmeasured until the next pass."""
        self.record_volume_state(
            agent_id,
            volume_used_bytes=None,
            volume_available_bytes=None,
            volume_measured_at=None,
            volume_not_measured=None,
            volume_alerted_level=None,
        )

    def list_llm_budget_targets(self, organization_id: UUID | None = None, *, with_key: bool = True) -> list[Agent]:
        """Live Agents for spend-limit work: by default only those holding a key a
        limit can be written onto, or every live Agent for an overview.

        One Organization's, or every Organization's for the scheduled passes. Same
        exclusions and reasoning as list_llm_credentials. Unscoped by Agent
        visibility: callers are system passes or hold Organization-wide `cost.read`.
        """
        with Session(self.delegate.engine) as session:
            query = select(Agent).where(col(Agent.deleted_at).is_(None))
            if with_key:
                query = query.where(col(Agent.litellm_key_encrypted) != "")
            if organization_id is not None:
                query = query.where(col(Agent.organization_id) == organization_id)
            return list(session.exec(query.order_by(col(Agent.created_at).asc())).all())

    def count_by_llm_budget_source(self, organization_id: UUID) -> tuple[int, int]:
        """(inheriting, own) Agent counts for the default Agent spend limit.

        Unscoped by Agent visibility for the same reason as count_by_model_source:
        the numbers state how far a default change reaches, naming no Agent.
        """
        with Session(self.delegate.engine) as session:
            inheriting, own = session.exec(
                select(
                    func.count().filter(col(Agent.llm_budget_usd).is_(None)),
                    func.count().filter(col(Agent.llm_budget_usd).is_not(None)),
                )
                .select_from(Agent)
                .where(col(Agent.organization_id) == organization_id)
                .where(col(Agent.deleted_at).is_(None))
            ).one()
            return int(inheriting or 0), int(own or 0)

    def set_llm_budget_with_event(
        self,
        agent_id: UUID,
        amount_usd: float | None,
        *,
        actor: ActorIdentity,
        actor_display: str,
    ) -> tuple[Agent, list[UUID]] | None:
        """An Agent's own spend limit and its change Event, atomically. None when the
        Agent is gone."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            agent = session.exec(
                select(Agent).where(col(Agent.id) == agent_id, col(Agent.deleted_at).is_(None)).with_for_update()
            ).first()
            if agent is None:
                return None
            delivery_ids = self._stage_llm_budget_change(session, agent, amount_usd, actor, actor_display, None)
            session.commit()
            return agent, delivery_ids

    def lower_llm_budgets_above(
        self,
        organization_id: UUID,
        limit_usd: float,
        *,
        actor: ActorIdentity,
        actor_display: str,
        reason: str,
    ) -> tuple[list[Agent], list[UUID]]:
        """Pull every live Agent limit above `limit_usd` down to it, one Event each.

        One transaction: an Organization limit either brings all its Agents within it
        or none, and each lowered Agent carries the reason in its audit record.
        """
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            agents = list(
                session.exec(
                    select(Agent)
                    .where(
                        col(Agent.organization_id) == organization_id,
                        col(Agent.deleted_at).is_(None),
                        col(Agent.llm_budget_usd) > limit_usd,
                    )
                    .with_for_update()
                ).all()
            )
            delivery_ids: list[UUID] = []
            for agent in agents:
                delivery_ids += self._stage_llm_budget_change(session, agent, limit_usd, actor, actor_display, reason)
            session.commit()
            return agents, delivery_ids

    def _stage_llm_budget_change(
        self,
        session: Session,
        agent: Agent,
        amount_usd: float | None,
        actor: ActorIdentity,
        actor_display: str,
        reason: str | None,
    ) -> list[UUID]:
        previous = agent.llm_budget_usd
        agent.llm_budget_usd = amount_usd
        agent.updated_at = datetime.now(UTC)
        session.add(agent)
        session.flush()
        event = EVENT_REGISTRY.build_event(
            event_name=AGENT_LLM_BUDGET_CHANGED,
            schema_version=1,
            occurred_at=datetime.now(UTC),
            organization_id=agent.organization_id,
            actor=actor,
            subject=SubjectIdentity(
                type=SubjectIdentityType.AGENT,
                id=agent.id,
                organization_id=agent.organization_id,
            ),
            correlation_id=uuid4(),
            payload={
                "organization_id": agent.organization_id,
                "agent_id": agent.id,
                "limit_usd": amount_usd,
                "previous_limit_usd": previous,
                "reason": reason,
                "actor_display": actor_display,
                "subject_display": agent.name,
            },
        )
        self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
        return list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event.event_id)))

    def get_by_id(self, agent_id: UUID) -> Agent | None:
        with Session(self.delegate.engine) as session:
            query = select(Agent).where(col(Agent.id) == agent_id).where(col(Agent.deleted_at).is_(None))
            return session.exec(query).first()

    @staticmethod
    def lock_key_models(session: Session, agent_id: UUID) -> None:
        session.connection().execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"), {"lock_key": f"agent-key-models:{agent_id}"}
        )

    def with_key_models_lock[T](self, agent_id: UUID, callback: Callable[[Agent | None], T]) -> T:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            self.lock_key_models(session, agent_id)
            agent = session.exec(
                select(Agent).where(col(Agent.id) == agent_id, col(Agent.deleted_at).is_(None))
            ).first()
            result = callback(agent)
            session.commit()
            return result

    def find_membership_with_user(self, membership_id: UUID) -> tuple[OrganizationUser, User | None] | None:
        with Session(self.delegate.engine) as session:
            row = session.exec(
                select(OrganizationUser, User)
                .join(User, col(User.id) == col(OrganizationUser.user_id), isouter=True)
                .where(col(OrganizationUser.id) == membership_id)
            ).first()
            return (row[0], row[1]) if row is not None else None

    def get_active_in_scope(self, agent_id: UUID, authorization_scope: AuthorizationScope) -> Agent | None:
        with Session(self.delegate.engine) as session:
            query = select(Agent).where(
                col(Agent.id) == agent_id,
                *agent_scope_predicates(authorization_scope),
            )
            return session.exec(query).first()

    def list_active_in_scope(self, agent_ids: Collection[UUID], authorization_scope: AuthorizationScope) -> list[Agent]:
        """The active Agents among ``agent_ids`` that the scope reaches; the rest are left out."""
        if not agent_ids:
            return []
        with Session(self.delegate.engine) as session:
            query = select(Agent).where(
                col(Agent.id).in_(list(agent_ids)),
                *agent_scope_predicates(authorization_scope),
            )
            return list(session.exec(query).all())

    def get_deleted_in_scope(self, agent_id: UUID, authorization_scope: AuthorizationScope) -> Agent | None:
        if not authorization_scope.has_organization_visibility:
            return None
        with Session(self.delegate.engine) as session:
            query = select(Agent).where(
                col(Agent.id) == agent_id,
                col(Agent.deleted_at).is_not(None),
                *agent_scope_predicates(authorization_scope, include_deleted=True),
            )
            return session.exec(query).first()

    def count_all_by_org(self, org_id: UUID) -> int:
        """Include soft-deleted Agents so deletion does not rewind naming."""
        with Session(self.delegate.engine) as session:
            return (
                session.scalar(select(func.count()).select_from(Agent).where(col(Agent.organization_id) == org_id)) or 0
            )

    def native_connection_suspended_since(self, agent_id: UUID, since: datetime) -> bool:
        """Whether one of the Agent's or its Bots' native Connections was suspended at or after `since`."""
        with Session(self.delegate.engine) as session:
            return (
                session.exec(
                    select(CommunicationConnection.id).where(
                        col(CommunicationConnection.agent_id).in_(
                            select(Agent.id).where(
                                or_(col(Agent.id) == agent_id, col(Agent.parent_agent_id) == agent_id)
                            )
                        ),
                        col(CommunicationConnection.platform_key).in_(NATIVE_PLATFORM_KEYS),
                        col(CommunicationConnection.suspended_at) >= since,
                    )
                ).first()
                is not None
            )

    def list_running_held(self) -> list[tuple[UUID, UUID]]:
        """(Agent, Organization) for every live Agent still running though it is held:
        suspended or quarantined."""
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(Agent.id, Agent.organization_id).where(
                    col(Agent.deleted_at).is_(None),
                    or_(col(Agent.suspended_at).is_not(None), col(Agent.quarantined_at).is_not(None)),
                    col(Agent.status) == AgentStatus.RUNNING,
                )
            ).all()
            return [(agent_id, organization_id) for agent_id, organization_id in rows]

    def list_running_for_idle_autostop(self) -> dict[UUID, list[UUID]]:
        """Organization -> its live, running, top-level Agents that are not held, for the idle
        autostop sweep. Bots are left out: stopping their parent stops them."""
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(Agent.organization_id, Agent.id)
                .where(
                    col(Agent.deleted_at).is_(None),
                    col(Agent.parent_agent_id).is_(None),
                    col(Agent.status) == AgentStatus.RUNNING,
                    col(Agent.suspended_at).is_(None),
                    col(Agent.quarantined_at).is_(None),
                )
                .order_by(col(Agent.organization_id), col(Agent.id))
            ).all()
        by_organization: dict[UUID, list[UUID]] = {}
        for organization_id, agent_id in rows:
            by_organization.setdefault(organization_id, []).append(agent_id)
        return by_organization

    def list_running_models(self) -> list[tuple[UUID, UUID | None, UUID, str, str]]:
        """(Agent, parent Agent, Organization, model, running model) for every live running Agent and
        Bot."""
        query = sa.select(
            col(Agent.id),
            col(Agent.parent_agent_id),
            col(Agent.organization_id),
            col(Agent.model),
            col(Agent.running_model),
        ).where(col(Agent.deleted_at).is_(None), col(Agent.status) == AgentStatus.RUNNING)
        with self.delegate.engine.connect() as connection:
            return [
                (agent_id, parent_id, organization_id, model, running_model)
                for agent_id, parent_id, organization_id, model, running_model in connection.execute(query).all()
            ]

    def count_toward_agent_limit(self, org_id: UUID) -> int:
        """Agents that take a place in the Agent Limit (`takes_agent_limit_place`)."""
        with Session(self.delegate.engine) as session:
            return session.scalar(select(func.count()).select_from(Agent).where(*takes_agent_limit_place(org_id))) or 0

    def find_live_ids_by_org(self, org_id: UUID) -> list[UUID]:
        """Ids of an Organization's non-deleted Agents, oldest first. Unscoped: for
        background work only."""
        with Session(self.delegate.engine) as session:
            query = (
                select(col(Agent.id))
                .where(col(Agent.organization_id) == org_id, col(Agent.deleted_at).is_(None))
                .order_by(col(Agent.created_at))
            )
            return list(session.exec(query).all())

    def find_live_names_by_org(self, org_id: UUID) -> dict[UUID, str]:
        """Names of an Organization's non-deleted Agents, by id. Unscoped: the caller
        checks the Organization Permission."""
        with Session(self.delegate.engine) as session:
            query = select(col(Agent.id), col(Agent.name)).where(
                col(Agent.organization_id) == org_id, col(Agent.deleted_at).is_(None)
            )
            return dict(session.exec(query).all())

    def count_active_by_org(self, org_id: UUID) -> int:
        with Session(self.delegate.engine) as session:
            count_query = (
                select(func.count())
                .select_from(Agent)
                .where(col(Agent.organization_id) == org_id)
                .where(col(Agent.deleted_at).is_(None))
            )
            return session.scalar(count_query) or 0

    def count_by_model_source(self, org_id: UUID) -> tuple[int, int]:
        """(inheriting, override) Agent counts for the Organization's Agent Settings.

        Deliberately unscoped by Agent visibility: the caller holds
        `organization.update`, and these two numbers state how far a default-model
        change reaches rather than naming any Agent the caller may not see.
        An empty `model` is the inherit sentinel.
        """
        with Session(self.delegate.engine) as session:
            inheriting, override = session.exec(
                select(
                    func.count().filter(col(Agent.model) == ""),
                    func.count().filter(col(Agent.model) != ""),
                )
                .select_from(Agent)
                .where(col(Agent.organization_id) == org_id)
                .where(col(Agent.deleted_at).is_(None))
            ).one()
            return int(inheriting or 0), int(override or 0)

    def list_pinned_models(self, org_id: UUID) -> list[tuple[str, str]]:
        """(name, model) for every Agent in the Organization holding an explicit model.

        Backs the allowlist guard: removing a model that an Agent names would not move
        that Agent, it would only make it unstartable, so the caller has to be told
        which Agents stand in the way. Unscoped by Agent visibility for the same reason
        as `count_by_model_source` — but this one names Agents, so callers must hold
        `organization.update`.
        """
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(col(Agent.name), col(Agent.model))
                .where(col(Agent.organization_id) == org_id)
                .where(col(Agent.deleted_at).is_(None))
                .where(col(Agent.model) != "")
                .order_by(col(Agent.name))
            ).all()
            return [(name, model) for name, model in rows]

    def count_agents_in_error(self) -> int:
        """All-orgs aggregate count for the /metrics probe (agents_in_error
        gauge). Deliberately unscoped and deliberately narrow: it returns a
        single number and must never back user-facing data — org-scoped
        queries go through AuthorizationScope like everything else."""
        with Session(self.delegate.engine) as session:
            count_query = (
                select(func.count())
                .select_from(Agent)
                .where(col(Agent.status) == AgentStatus.ERROR)
                .where(col(Agent.deleted_at).is_(None))
            )
            return session.scalar(count_query) or 0

    def _stats_predicates(
        self,
        organization_id: UUID | None,
        agent_id: UUID | None,
        created_by_user_id: UUID | None,
        platform: CommunicationPlatform | None,
        include_retired_connections: bool = False,
    ) -> list[Any]:
        """Shared narrowing for the stats aggregates (AF-256). Deliberately does
        not include a deleted_at predicate — callers decide that, since inventory
        over time has to see Agents that were later deleted."""
        predicates: list[Any] = []
        if organization_id is not None:
            predicates.append(col(Agent.organization_id) == organization_id)
        if agent_id is not None:
            predicates.append(col(Agent.id) == agent_id)
        if created_by_user_id is not None:
            predicates.append(col(Agent.created_by_user_id) == created_by_user_id)
        if platform is not None:
            connection_predicates = [
                col(CommunicationConnection.agent_id) == col(Agent.id),
                col(CommunicationConnection.platform_key) == platform.value,
            ]
            if not include_retired_connections:
                connection_predicates.append(col(CommunicationConnection.retired_at).is_(None))
            predicates.append(exists().where(*connection_predicates))
        return predicates

    def count_agents_for_stats(
        self,
        *,
        organization_id: UUID | None = None,
        agent_id: UUID | None = None,
        created_by_user_id: UUID | None = None,
        platform: CommunicationPlatform | None = None,
    ) -> tuple[int, int, int, int]:
        """(total, running, stopped, errored) Agent counts for the stats
        surfaces (AF-256).

        Unscoped by default and only ever reached through
        `require_platform_admin`, like `count_agents_in_error`; org-scoped reads
        keep using AuthorizationScope. `organization_id` narrows the same
        aggregate so a future Organization dashboard reuses this query.

        Every number composes with `deleted_at IS NULL`, so a soft-deleted Agent
        whose status was never transitioned cannot inflate any of them. The
        three status counts partition `total`, since AgentStatus has exactly
        these three values.
        """
        predicates = self._stats_predicates(organization_id, agent_id, created_by_user_id, platform)
        live = [col(Agent.deleted_at).is_(None), *predicates]
        with Session(self.delegate.engine) as session:
            total, running, stopped, errored = session.exec(
                select(
                    func.count(),
                    func.count().filter(col(Agent.status) == AgentStatus.RUNNING),
                    func.count().filter(col(Agent.status) == AgentStatus.STOPPED),
                    func.count().filter(col(Agent.status) == AgentStatus.ERROR),
                )
                .select_from(Agent)
                .where(*live)
            ).one()
            return int(total or 0), int(running or 0), int(stopped or 0), int(errored or 0)

    def agent_inventory_since(
        self,
        window_start: datetime,
        window_end: datetime,
        *,
        unit: StatsGranularity = StatsGranularity.DAY,
        organization_id: UUID | None = None,
        agent_id: UUID | None = None,
        created_by_user_id: UUID | None = None,
        platform: CommunicationPlatform | None = None,
    ) -> list[tuple[datetime, int, int]]:
        """(bucket_start, existing, created) Agent inventory for the stats
        surfaces (AF-256), reconstructed exactly from created_at/deleted_at.

        `existing` counts Agents live at the end of each bucket: created on or
        before it, and either never deleted or deleted after it. That is why the
        deleted_at predicate cannot live in `_stats_predicates` — an Agent
        deleted last week still existed in the buckets before.

        `unit` is a postgres date_trunc unit ('hour' | 'day' | 'week'), chosen
        from the window span so a one-day window is not a single bar and a
        two-year one is not seven hundred. It also drives the generate_series
        step, so the empty buckets are filled in at the same resolution.
        """
        predicates = self._stats_predicates(
            organization_id,
            agent_id,
            created_by_user_id,
            platform,
            include_retired_connections=True,
        )
        step = sa.text(f"interval '1 {unit.value}'")
        created_utc = sa.func.timezone("UTC", col(Agent.created_at))
        deleted_utc = sa.func.timezone("UTC", col(Agent.deleted_at))

        with Session(self.delegate.engine) as session:
            buckets = select(
                func.generate_series(
                    func.date_trunc(unit.value, sa.func.timezone("UTC", sa.literal(window_start))),
                    func.date_trunc(unit.value, sa.func.timezone("UTC", sa.literal(window_end))),
                    step,
                ).label("bucket")
            ).subquery()
            bucket_col = buckets.c.bucket

            # Inventory is a running total, not a per-bucket recount. Joining
            # every Agent to every bucket and counting the survivors is
            # O(buckets x agents) — 721 hourly buckets over 300 Agents already
            # materialises 200k rows, and it grows with both the window and the
            # fleet. Instead: how many were alive when the window opened, plus
            # creations minus deletions as we walk forward.
            alive_at_start = (
                select(func.count())
                .select_from(Agent)
                .where(
                    col(Agent.created_at) < window_start,
                    sa.or_(col(Agent.deleted_at).is_(None), col(Agent.deleted_at) >= window_start),
                    *predicates,
                )
                .scalar_subquery()
            )

            created_per_bucket = (
                select(
                    func.date_trunc(unit.value, created_utc).label("bucket"),
                    func.count().label("created"),
                )
                .where(
                    col(Agent.created_at) >= window_start,
                    col(Agent.created_at) < window_end,
                    *predicates,
                )
                .group_by(sa.text("1"))
                .subquery()
            )

            deleted_per_bucket = (
                select(
                    func.date_trunc(unit.value, deleted_utc).label("bucket"),
                    func.count().label("deleted"),
                )
                .where(
                    col(Agent.deleted_at).is_not(None),
                    col(Agent.deleted_at) >= window_start,
                    col(Agent.deleted_at) < window_end,
                    *predicates,
                )
                .group_by(sa.text("1"))
                .subquery()
            )

            created = func.coalesce(created_per_bucket.c.created, 0)
            deleted = func.coalesce(deleted_per_bucket.c.deleted, 0)
            running = func.sum(created - deleted).over(order_by=bucket_col)

            query = (
                select(
                    sa.func.timezone("UTC", bucket_col).label("bucket"),
                    (alive_at_start + running).label("existing"),
                    created.label("created"),
                )
                .select_from(buckets)
                .outerjoin(created_per_bucket, created_per_bucket.c.bucket == bucket_col)
                .outerjoin(deleted_per_bucket, deleted_per_bucket.c.bucket == bucket_col)
                .order_by(bucket_col)
            )
            rows = session.exec(query).all()  # type: ignore[call-overload]
            return [(row[0], int(row[1]), int(row[2])) for row in rows]

    def find_all_active(
        self,
        authorization_scope: AuthorizationScope,
        agent_filter: AgentFilter,
        pagination: Pagination | None,
    ) -> tuple[list[Agent], int]:
        """Agents the scope may read, oldest first, and how many there are in all.

        `pagination=None` returns every one of them, for a caller that has to rank before
        it cuts (the agents overview), where a page taken in creation order would drop the
        very Agents the ranking is meant to find.
        """
        with Session(self.delegate.engine) as session:
            if agent_filter.parent_agent_id is not None:
                parent_filter = (col(Agent.parent_agent_id) == agent_filter.parent_agent_id,)
            elif agent_filter.include_bots:
                parent_filter = ()
            else:
                parent_filter = (col(Agent.parent_agent_id).is_(None),)
            visibility = (*agent_scope_predicates(authorization_scope), *parent_filter)
            query = select(Agent).where(*visibility)
            count_query = select(func.count()).select_from(Agent).where(*visibility)

            if agent_filter.status is not None:
                status_filter = col(Agent.status) == agent_filter.status
                query = query.where(status_filter)
                count_query = count_query.where(status_filter)

            total = session.scalar(count_query) or 0
            query = query.order_by(col(Agent.bot_slot).asc().nulls_first(), col(Agent.created_at).asc())
            if pagination is not None:
                query = query.offset((pagination.page - 1) * pagination.size).limit(pagination.size)
            return list(session.exec(query).all()), total

    def get_creators_for_agents(
        self,
        agent_ids: list[UUID],
        authorization_scope: AuthorizationScope,
    ) -> dict[UUID, AgentCreatorRead]:
        if not agent_ids:
            return {}
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(Agent.id, User.id, User.full_name, User.email)
                .join(User, col(User.id) == col(Agent.created_by_user_id))
                .where(col(Agent.id).in_(agent_ids), *agent_scope_predicates(authorization_scope))
            ).all()
        return {
            agent_id: AgentCreatorRead(id=user_id, full_name=full_name, email=email)
            for agent_id, user_id, full_name, email in rows
        }

    def get_active_communication_platforms_for_agents(
        self,
        agent_ids: list[UUID],
        authorization_scope: AuthorizationScope,
    ) -> dict[UUID, list[str]]:
        """Return distinct active Connection platform keys for visible Agents.

        The visibility predicates remain in this repository query so the
        decorative Agent projection cannot disclose a hidden Connection.
        """
        if not agent_ids:
            return {}
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(CommunicationConnection.agent_id, CommunicationConnection.platform_key)
                .join(Agent, col(Agent.id) == col(CommunicationConnection.agent_id))
                .where(
                    col(CommunicationConnection.agent_id).in_(agent_ids),
                    col(CommunicationConnection.retired_at).is_(None),
                    *agent_scope_predicates(authorization_scope),
                )
                .distinct()
                .order_by(col(CommunicationConnection.agent_id), col(CommunicationConnection.platform_key))
            ).all()
        platforms: dict[UUID, list[str]] = {agent_id: [] for agent_id in agent_ids}
        for agent_id, platform_key in rows:
            platforms[agent_id].append(platform_key)
        return platforms

    def find_agent_permissions(
        self,
        membership_id: UUID,
        organization_id: UUID,
        agent_ids: list[UUID],
        *,
        include_general_access: bool = True,
    ) -> dict[UUID, set[PermissionKey]]:
        if not agent_ids:
            return {}
        with Session(self.delegate.engine) as session:
            direct_rows = session.exec(
                select(AgentAccess.agent_id, Permission.key)
                .join(
                    AgentAccessRolePermission,
                    col(AgentAccessRolePermission.role_id) == col(AgentAccess.access_role_id),
                )
                .join(
                    Permission,
                    col(Permission.id) == col(AgentAccessRolePermission.permission_id),
                )
                .where(
                    col(AgentAccess.membership_id) == membership_id,
                    col(AgentAccess.organization_id) == organization_id,
                    col(AgentAccess.agent_id).in_(agent_ids),
                )
            ).all()
            general_rows = []
            if include_general_access:
                general_rows = session.exec(
                    select(Agent.id, Permission.key)
                    .join(
                        AgentAccessRolePermission,
                        col(AgentAccessRolePermission.role_id) == col(Agent.general_access_role_id),
                    )
                    .join(
                        Permission,
                        col(Permission.id) == col(AgentAccessRolePermission.permission_id),
                    )
                    .where(
                        col(Agent.organization_id) == organization_id,
                        col(Agent.id).in_(agent_ids),
                        col(Agent.deleted_at).is_(None),
                        col(Agent.general_access_role_id).is_not(None),
                    )
                ).all()
            parents = dict(
                session.exec(
                    select(Agent.id, Agent.parent_agent_id).where(
                        col(Agent.id).in_(agent_ids),
                        col(Agent.parent_agent_id).is_not(None),
                    )
                ).all()
            )
        permissions: dict[UUID, set[PermissionKey]] = {}
        for agent_id, key in [*direct_rows, *general_rows]:
            permissions.setdefault(agent_id, set()).add(PermissionKey(key))
        if parents:
            inherited = self.find_agent_permissions(
                membership_id,
                organization_id,
                list(set(parents.values())),
                include_general_access=include_general_access,
            )
            for bot_id, parent_id in parents.items():
                parent_permissions = inherited.get(parent_id, set())
                if PermissionKey.AGENT_READ in parent_permissions:
                    permissions.setdefault(bot_id, set()).update(parent_permissions)
                else:
                    permissions.pop(bot_id, None)
        return permissions

    def replace_access_settings(
        self,
        agent_id: UUID,
        organization_id: UUID,
        *,
        general_access_role_id: UUID | None,
        assignment_roles: dict[UUID, UUID],
        actor: ActorIdentity | None = None,
        actor_display: str | None = None,
        correlation_id: UUID | None = None,
    ) -> list[UUID] | None:
        """Replace General Access and explicit assignments atomically. Returns the
        staged Event Deliveries' ids, or None if the agent/members were not found."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            agent = session.exec(
                select(Agent)
                .where(
                    col(Agent.id) == agent_id,
                    col(Agent.organization_id) == organization_id,
                    col(Agent.deleted_at).is_(None),
                )
                .with_for_update()
            ).first()
            if agent is None:
                return None

            desired_role_ids = set(assignment_roles.values())
            if general_access_role_id is not None:
                desired_role_ids.add(general_access_role_id)
            if desired_role_ids:
                existing_role_ids = set(
                    session.exec(
                        select(AgentAccessRole.id)
                        .where(
                            col(AgentAccessRole.id).in_(desired_role_ids),
                            or_(
                                col(AgentAccessRole.is_system).is_(True),
                                col(AgentAccessRole.organization_id) == organization_id,
                            ),
                        )
                        .with_for_update()
                    ).all()
                )
                if existing_role_ids != desired_role_ids:
                    return None

            if assignment_roles:
                existing_membership_ids = set(
                    session.exec(
                        select(OrganizationUser.id)
                        .where(
                            col(OrganizationUser.id).in_(set(assignment_roles)),
                            col(OrganizationUser.organization_id) == organization_id,
                        )
                        .with_for_update()
                    ).all()
                )
                if existing_membership_ids != set(assignment_roles):
                    return None

            previous_general_access_role_id = agent.general_access_role_id
            agent.general_access_role_id = general_access_role_id
            session.add(agent)

            existing_access = session.exec(
                select(AgentAccess)
                .where(
                    col(AgentAccess.agent_id) == agent_id,
                    col(AgentAccess.organization_id) == organization_id,
                )
                .with_for_update()
            ).all()
            existing_by_membership = {access.membership_id: access for access in existing_access}
            desired_membership_ids = set(assignment_roles)
            audit_actor = actor or ActorIdentity(type=ActorIdentityType.SYSTEM, id="system")
            audit_actor_display = actor_display or audit_actor.type.value
            audit_correlation_id = correlation_id or uuid4()
            staged_event_ids: list[UUID] = []

            # Snapshot each touched member's display name at write time — the same
            # pattern used for organization.member.*/ownership_transferred — so
            # `agent.access.granted`/`.revoked` remain readable after the membership
            # or user row is later deleted, without a live join at read time.
            touched_membership_ids = set(existing_by_membership) | set(assignment_roles)
            member_display_by_membership_id: dict[UUID, str] = {}
            if touched_membership_ids:
                for membership_id, full_name, email in session.exec(
                    select(OrganizationUser.id, User.full_name, User.email)
                    .join(User, col(User.id) == col(OrganizationUser.user_id))
                    .where(col(OrganizationUser.id).in_(touched_membership_ids))
                ).all():
                    member_display_by_membership_id[membership_id] = full_name or str(email)

            if previous_general_access_role_id != general_access_role_id:
                general_access_event = EVENT_REGISTRY.build_event(
                    event_name=AGENT_GENERAL_ACCESS_CHANGED,
                    schema_version=1,
                    occurred_at=datetime.now(UTC),
                    organization_id=organization_id,
                    actor=audit_actor,
                    subject=SubjectIdentity(
                        type=SubjectIdentityType.AGENT, id=agent_id, organization_id=organization_id
                    ),
                    correlation_id=audit_correlation_id,
                    payload={
                        "organization_id": organization_id,
                        "agent_id": agent_id,
                        "previous_access_role_id": previous_general_access_role_id,
                        "new_access_role_id": general_access_role_id,
                        "actor_display": audit_actor_display,
                        "subject_display": agent.name,
                    },
                )
                self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=general_access_event)
                staged_event_ids.append(general_access_event.event_id)

            for membership_id, access in existing_by_membership.items():
                if membership_id not in desired_membership_ids:
                    access_revoked_event = EVENT_REGISTRY.build_event(
                        event_name=AGENT_ACCESS_REVOKED,
                        schema_version=1,
                        occurred_at=datetime.now(UTC),
                        organization_id=organization_id,
                        actor=audit_actor,
                        subject=SubjectIdentity(
                            type=SubjectIdentityType.AGENT, id=agent_id, organization_id=organization_id
                        ),
                        correlation_id=audit_correlation_id,
                        payload={
                            "organization_id": organization_id,
                            "agent_id": agent_id,
                            "membership_id": membership_id,
                            "previous_access_role_id": access.access_role_id,
                            "actor_display": audit_actor_display,
                            "subject_display": agent.name,
                            "member_display": member_display_by_membership_id.get(membership_id, str(membership_id)),
                        },
                    )
                    self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=access_revoked_event)
                    staged_event_ids.append(access_revoked_event.event_id)
                    session.delete(access)

            for membership_id, access_role_id in assignment_roles.items():
                access = existing_by_membership.get(membership_id)
                if access is None:
                    session.add(
                        AgentAccess(
                            organization_id=organization_id,
                            membership_id=membership_id,
                            agent_id=agent_id,
                            access_role_id=access_role_id,
                        )
                    )
                    access_granted_event = EVENT_REGISTRY.build_event(
                        event_name=AGENT_ACCESS_GRANTED,
                        schema_version=1,
                        occurred_at=datetime.now(UTC),
                        organization_id=organization_id,
                        actor=audit_actor,
                        subject=SubjectIdentity(
                            type=SubjectIdentityType.AGENT, id=agent_id, organization_id=organization_id
                        ),
                        correlation_id=audit_correlation_id,
                        payload={
                            "organization_id": organization_id,
                            "agent_id": agent_id,
                            "membership_id": membership_id,
                            "access_role_id": access_role_id,
                            "actor_display": audit_actor_display,
                            "subject_display": agent.name,
                            "member_display": member_display_by_membership_id.get(membership_id, str(membership_id)),
                        },
                    )
                    self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=access_granted_event)
                    staged_event_ids.append(access_granted_event.event_id)
                elif access.access_role_id != access_role_id:
                    previous_access_role_id = access.access_role_id
                    access.access_role_id = access_role_id
                    session.add(access)
                    access_role_changed_event = EVENT_REGISTRY.build_event(
                        event_name=AGENT_ACCESS_GRANTED,
                        schema_version=1,
                        occurred_at=datetime.now(UTC),
                        organization_id=organization_id,
                        actor=audit_actor,
                        subject=SubjectIdentity(
                            type=SubjectIdentityType.AGENT, id=agent_id, organization_id=organization_id
                        ),
                        correlation_id=audit_correlation_id,
                        payload={
                            "organization_id": organization_id,
                            "agent_id": agent_id,
                            "membership_id": membership_id,
                            "access_role_id": access_role_id,
                            "previous_access_role_id": previous_access_role_id,
                            "actor_display": audit_actor_display,
                            "subject_display": agent.name,
                            "member_display": member_display_by_membership_id.get(membership_id, str(membership_id)),
                        },
                    )
                    self.outbox_repository.stage(
                        session=session, registry=EVENT_REGISTRY, event=access_role_changed_event
                    )
                    staged_event_ids.append(access_role_changed_event.event_id)

            delivery_ids = (
                list(session.exec(select(EventDelivery.id).where(col(EventDelivery.event_id).in_(staged_event_ids))))
                if staged_event_ids
                else []
            )
            session.commit()
            return delivery_ids

    def create_with_creator_access(
        self,
        agent: Agent,
        membership_id: UUID | None,
        *,
        actor: ActorIdentity,
        correlation_id: UUID | None = None,
        secrets: list[AgentSecret] | None = None,
        skills: list[AgentSkill] | None = None,
        actor_display: str | None = None,
        artifact_bucket: ArtifactBucket | None = None,
        agent_limit: int | None = None,
        in_transaction: Callable[[Session], None] | None = None,
    ) -> AgentLifecycleEventResult:
        """Create an Agent and its initial resources in one transaction.

        The LiteLLM key is allocated immediately before this method is called.
        Keeping the Agent, access row, initial secrets, skills, and their outbox
        deliveries in one transaction means a failure cannot leave a persisted
        Agent pointing at a key that create-agent compensation has deleted.

        With `agent_limit`, the Organization's live Agents are counted under a lock
        held to commit, so two concurrent creates cannot both fit under it.

        A size chosen on hire is re-checked under its locks, as a later choice is, and
        recorded as `agent.agent_size.changed` from the default. Raises AgentSizeUnavailable.
        A storage size likewise, as `agent.agent_storage_size.changed`; raises
        AgentStorageSizeUnavailable.

        `in_transaction` runs in that transaction after the Agent-limit check, so whatever it
        reads or locks holds until the commit; if it raises, nothing is created.
        """
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            if agent_limit is not None:
                session.scalar(
                    text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
                    {"lock_key": f"agent-limit:{agent.organization_id}"},
                )
                live = session.scalar(
                    select(func.count()).select_from(Agent).where(*takes_agent_limit_place(agent.organization_id))
                )
                if (live or 0) >= agent_limit:
                    raise AgentLimitReached(agent_limit)
            if in_transaction is not None:
                in_transaction(session)
            size = None
            if agent.agent_size_id is not None:
                size = self._lock_choosable_size(session, agent.organization_id, agent.agent_size_id, any_enabled=False)
                if size.is_default:
                    agent.agent_size_id, size = None, None
            storage_size = None
            if agent.agent_storage_size_id is not None:
                storage_size = self._lock_choosable_storage_size(
                    session, agent.organization_id, agent.agent_storage_size_id, any_enabled=False
                )
                if storage_size.is_default:
                    agent.agent_storage_size_id, storage_size = None, None
            if artifact_bucket is not None:
                if artifact_bucket.agent_id != agent.id or artifact_bucket.organization_id != agent.organization_id:
                    raise ValueError("Agent storage request owner mismatch")
                session.add(artifact_bucket)
            session.add(agent)
            session.flush()
            if membership_id is not None:
                session.add(
                    AgentAccess(
                        organization_id=agent.organization_id,
                        membership_id=membership_id,
                        agent_id=agent.id,
                        access_role_id=AGENT_OWNER_ROLE_ID,
                    )
                )
            event = EVENT_REGISTRY.build_event(
                event_name=AGENT_CREATED,
                schema_version=1,
                occurred_at=datetime.now(UTC),
                organization_id=agent.organization_id,
                actor=actor,
                subject=SubjectIdentity(
                    type=SubjectIdentityType.AGENT,
                    id=agent.id,
                    organization_id=agent.organization_id,
                ),
                correlation_id=correlation_id or uuid4(),
                payload={
                    "organization_id": agent.organization_id,
                    "agent_id": agent.id,
                    "agent_name": agent.name,
                    "runtime": agent.agent_type,
                    "created_by_user_id": agent.created_by_user_id,
                },
            )
            self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
            event_ids = [event.event_id]
            if agent.memory_enabled:
                # Memory on by default is still memory turned on: audit and adoption count it.
                memory_event = EVENT_REGISTRY.build_event(
                    event_name=AGENT_MEMORY_ENABLED,
                    schema_version=1,
                    occurred_at=event.occurred_at,
                    organization_id=agent.organization_id,
                    actor=actor,
                    subject=event.subject,
                    correlation_id=event.correlation_id,
                    payload={
                        "organization_id": agent.organization_id,
                        "agent_id": agent.id,
                        "actor_display": actor_display or "",
                        "subject_display": agent.name,
                    },
                )
                self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=memory_event)
                event_ids.append(memory_event.event_id)
            if size is not None:
                event_ids.append(
                    self._stage_agent_size_changed(
                        session,
                        agent,
                        size,
                        None,
                        by_platform=False,
                        actor=actor,
                        actor_display=actor_display,
                        correlation_id=event.correlation_id,
                    )
                )
            if storage_size is not None:
                event_ids.append(
                    self._stage_agent_storage_size_changed(
                        session,
                        agent,
                        storage_size,
                        None,
                        by_platform=False,
                        actor=actor,
                        actor_display=actor_display,
                        correlation_id=event.correlation_id,
                    )
                )
            delivery_ids = list(
                session.exec(select(EventDelivery.id).where(col(EventDelivery.event_id).in_(event_ids)))
            )

            for secret in secrets or []:
                delivery_ids.extend(
                    self._stage_secret_with_event(
                        session,
                        secret,
                        event_name=AGENT_SECRET_ADDED,
                        organization_id=agent.organization_id,
                        agent_name=agent.name,
                        actor=actor,
                        actor_display=actor_display,
                    )
                )

            if skills:
                session.add_all(skills)
                session.flush()

            # Refresh before commit so the returned object retains the same
            # behavior as the previous create method without doing fallible
            # database work after the transaction has committed.
            session.refresh(agent)
            session.commit()
            return AgentLifecycleEventResult(agent=agent, delivery_ids=delivery_ids)

    @contextmanager
    def lifecycle_lock(self, agent_id: UUID) -> Iterator[bool]:
        """Serialize lifecycle-mutating operations (start/stop/delete, and the
        maintenance rebuild path) for one Agent across API processes, so a competing
        request fails fast with 409 instead of racing this one through runtime
        provisioning or teardown.

        Uses a non-blocking, transaction-level Postgres advisory lock in a transaction
        held open on its own connection, so a transaction-pooling proxy (PgBouncer)
        keeps it on one server connection. The caller's own work runs in other
        sessions, so it may commit intermediate work while the lock is held. The lock
        is released when this context manager exits, or, as a crash safety net, by
        Postgres when the transaction ends with the connection. Callers must not
        release it (let the `with` block exit) until after their own writes have
        committed, or a losing request could still observe stale state once it
        acquires the lock.
        """
        with Session(self.delegate.engine) as session:
            parent_id = session.scalar(select(Agent.parent_agent_id).where(col(Agent.id) == agent_id))
        with self._try_advisory_lock(f"agent-lifecycle:{parent_id or agent_id}") as acquired:
            yield acquired

    @contextmanager
    def sharepoint_sign_in_lock(self, agent_id: UUID) -> Iterator[bool]:
        """Serialize finishing SharePoint sign-ins for one Agent, so two administrators'
        sign-ins can't each read the granted sites and overwrite the other's result. Same
        non-blocking advisory lock as ``lifecycle_lock``."""
        with self._try_advisory_lock(f"agent-sharepoint-sign-in:{agent_id}") as acquired:
            yield acquired

    @contextmanager
    def _try_advisory_lock(self, lock_key: str) -> Iterator[bool]:
        # Transaction-level, never session-level: behind a transaction-pooling proxy a
        # session lock taken outside a transaction stays on a server connection that
        # other clients then share. The session's transaction ends, and the lock with
        # it, when the block does.
        with Session(self.delegate.engine) as session:
            yield bool(
                session.scalar(text("SELECT pg_try_advisory_xact_lock(hashtext(:lock_key))"), {"lock_key": lock_key})
            )

    def claim_managed_update(self, agent_id: UUID) -> bool:
        """Mark a managed update as running, unless one already is.

        One conditional UPDATE, so two requests racing for the same Agent cannot
        both win. A heartbeat past MANAGED_UPDATE_STALE_SECONDS belongs to a
        process that died, so it can be claimed again. The last update's outcome
        is cleared in the same write: it no longer describes the Agent. Refused
        while a storage move is unfinished, in the same write, so the two cannot
        both take the Agent's volume.
        """
        now = datetime.now(UTC)
        stale_before = now - timedelta(seconds=MANAGED_UPDATE_STALE_SECONDS)
        with Session(self.delegate.engine) as session:
            result = session.exec(
                sa.update(Agent)
                .where(
                    col(Agent.id) == agent_id,
                    or_(
                        col(Agent.managed_update_heartbeat_at).is_(None),
                        col(Agent.managed_update_heartbeat_at) < stale_before,
                    ),
                    col(Agent.storage_move_step).is_(None),
                )
                .values(
                    managed_update_heartbeat_at=now,
                    managed_update_outcome=None,
                    managed_update_restore_point_id=None,
                    managed_update_failure_reason=None,
                )
            )
            session.commit()
            return result.rowcount == 1

    # The writes below are targeted UPDATEs, not save(): the orchestrator holds no
    # fresh copy of the row and must not write back columns other requests changed.

    def record_managed_update_backup_skipped(
        self, agent: Agent, *, actor: ActorIdentity, actor_display: str
    ) -> list[UUID]:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            event = EVENT_REGISTRY.build_event(
                event_name=AGENT_MANAGED_UPDATE_BACKUP_SKIPPED,
                schema_version=1,
                occurred_at=datetime.now(UTC),
                organization_id=agent.organization_id,
                actor=actor,
                subject=SubjectIdentity(
                    type=SubjectIdentityType.AGENT,
                    id=agent.id,
                    organization_id=agent.organization_id,
                ),
                correlation_id=uuid4(),
                payload={
                    "organization_id": agent.organization_id,
                    "agent_id": agent.id,
                    "agent_name": agent.name,
                    "actor_display": actor_display,
                    "subject_display": agent.name,
                },
            )
            self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
            delivery_ids = list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event.event_id)))
            session.commit()
            return delivery_ids

    def beat_managed_update(self, agent_id: UUID) -> None:
        """Refresh a running update's heartbeat. Never starts one: that is a claim."""
        self._update_agent(
            agent_id,
            {"managed_update_heartbeat_at": datetime.now(UTC)},
            col(Agent.managed_update_heartbeat_at).is_not(None),
        )

    def release_managed_update(self, agent_id: UUID) -> None:
        self._update_agent(
            agent_id,
            {"managed_update_heartbeat_at": None, "exits_seen_until": datetime.now(UTC), "unready_since": None},
        )

    def record_managed_update_outcome(
        self,
        agent_id: UUID,
        outcome: ManagedUpdateOutcome,
        *,
        restore_point_id: UUID | None,
        failure_reason: str | None = None,
        pinned_runtime_image: str | None = None,
    ) -> None:
        values: dict[str, Any] = {
            "managed_update_outcome": outcome,
            "managed_update_restore_point_id": restore_point_id,
            "managed_update_failure_reason": failure_reason[:500] if failure_reason else None,
        }
        if pinned_runtime_image is not None:
            values["pinned_runtime_image"] = pinned_runtime_image
        self._update_agent(agent_id, values)

    def clear_backup_failed_outcome(self, agent_id: UUID) -> None:
        """Withdraw a failed backup's outcome, and with it the offer to update without one."""
        self._update_agent(
            agent_id,
            {
                "managed_update_outcome": None,
                "managed_update_restore_point_id": None,
                "managed_update_failure_reason": None,
            },
            col(Agent.managed_update_outcome) == ManagedUpdateOutcome.BACKUP_FAILED,
        )

    def claim_storage_move(
        self,
        agent_id: UUID,
        *,
        target_size_id: UUID | None,
        by_platform: bool,
        restart: bool,
    ) -> bool:
        """Mark a storage move as running at its first step, unless the Agent's volume is taken.

        One conditional UPDATE, as `claim_managed_update`. Refused while another move is
        unfinished, running or interrupted: an interrupted move is resumed, never replaced,
        since its files may exist only in its backup. Refused while a managed update runs.
        The last move's outcome is cleared in the same write.
        """
        now = datetime.now(UTC)
        update_stale_before = now - timedelta(seconds=MANAGED_UPDATE_STALE_SECONDS)
        with Session(self.delegate.engine) as session:
            result = session.exec(
                sa.update(Agent)
                .where(
                    col(Agent.id) == agent_id,
                    col(Agent.storage_move_step).is_(None),
                    or_(
                        col(Agent.managed_update_heartbeat_at).is_(None),
                        col(Agent.managed_update_heartbeat_at) < update_stale_before,
                    ),
                )
                .values(
                    storage_move_heartbeat_at=now,
                    storage_move_step=StorageMoveStep.CAPTURING,
                    storage_move_target_size_id=target_size_id,
                    storage_move_by_platform=by_platform,
                    storage_move_restart=restart,
                    storage_move_outcome=None,
                    storage_move_restore_point_id=None,
                    storage_move_failure_reason=None,
                    storage_move_auto_resumes=0,
                )
            )
            session.commit()
            return result.rowcount == 1

    def resume_storage_move(self, agent_id: UUID, *, automatic: bool = False) -> bool:
        """Take over an interrupted move where it stopped. A running move is not taken over.

        Someone finishing it by hand takes it once its heartbeat is stale, and starts the resume
        sweep's count again. The sweep (`automatic`) takes it only once abandoned, and only while
        it has tries left, counting this one.
        """
        now = datetime.now(UTC)
        conditions = [col(Agent.id) == agent_id, col(Agent.storage_move_step).is_not(None)]
        if automatic:
            stale_before = now - timedelta(seconds=STORAGE_MOVE_ABANDONED_SECONDS)
            conditions.append(col(Agent.storage_move_auto_resumes) < STORAGE_MOVE_MAX_AUTOMATIC_RESUMES)
            values: dict[str, Any] = {
                "storage_move_heartbeat_at": now,
                "storage_move_auto_resumes": Agent.storage_move_auto_resumes + 1,
            }
        else:
            stale_before = now - timedelta(seconds=STORAGE_MOVE_STALE_SECONDS)
            values = {"storage_move_heartbeat_at": now, "storage_move_auto_resumes": 0}
        conditions.append(
            or_(
                col(Agent.storage_move_heartbeat_at).is_(None),
                col(Agent.storage_move_heartbeat_at) < stale_before,
            )
        )
        with Session(self.delegate.engine) as session:
            result = session.exec(sa.update(Agent).where(*conditions).values(**values))
            session.commit()
            return result.rowcount == 1

    def find_abandoned_storage_moves(self) -> list[tuple[UUID, UUID]]:
        """(Agent, Organization) of each move the resume sweep may take over: unfinished, its
        task gone or long silent, with tries left. Oldest heartbeat first, released ones first."""
        abandoned_before = datetime.now(UTC) - timedelta(seconds=STORAGE_MOVE_ABANDONED_SECONDS)
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(Agent.id, Agent.organization_id)
                .where(
                    col(Agent.storage_move_step).is_not(None),
                    col(Agent.deleted_at).is_(None),
                    col(Agent.storage_move_auto_resumes) < STORAGE_MOVE_MAX_AUTOMATIC_RESUMES,
                    or_(
                        col(Agent.storage_move_heartbeat_at).is_(None),
                        col(Agent.storage_move_heartbeat_at) < abandoned_before,
                    ),
                )
                .order_by(col(Agent.storage_move_heartbeat_at).asc().nulls_first())
            ).all()
            return [(agent_id, organization_id) for agent_id, organization_id in rows]

    def beat_storage_move(self, agent_id: UUID) -> None:
        """Refresh a running move's heartbeat. Never starts one: that is a claim."""
        self._update_agent(
            agent_id,
            {"storage_move_heartbeat_at": datetime.now(UTC)},
            col(Agent.storage_move_step).is_not(None),
            col(Agent.storage_move_heartbeat_at).is_not(None),
        )

    def record_storage_move_step(
        self,
        agent_id: UUID,
        step: StorageMoveStep,
        *,
        restore_point_id: UUID | None = None,
        failure_reason: str | None = None,
    ) -> None:
        """Record the step a running move is about to take, and beat. `restore_point_id`, once
        the backup exists, is kept for every later step; `failure_reason` says why a move is
        recovering, until it ends."""
        values: dict[str, Any] = {"storage_move_step": step, "storage_move_heartbeat_at": datetime.now(UTC)}
        if restore_point_id is not None:
            values["storage_move_restore_point_id"] = restore_point_id
        if failure_reason is not None:
            values["storage_move_failure_reason"] = failure_reason[:500]
        self._update_agent(agent_id, values, col(Agent.storage_move_step).is_not(None))

    def finish_storage_move(
        self,
        agent_id: UUID,
        outcome: StorageMoveOutcome,
        *,
        failure_reason: str | None = None,
        backup_removed: bool = False,
        start_failed: bool = False,
    ) -> list[UUID]:
        """End a move, saying how. It no longer holds its target size. The backup it took stays
        named, unless `backup_removed` says it is gone."""
        values: dict[str, Any] = {
            "storage_move_heartbeat_at": None,
            "storage_move_step": None,
            "storage_move_target_size_id": None,
            "storage_move_by_platform": False,
            "storage_move_restart": False,
            "storage_move_outcome": outcome,
            "storage_move_failure_reason": failure_reason[:500] if failure_reason else None,
            "exits_seen_until": datetime.now(UTC),
            "unready_since": None,
        }
        if backup_removed:
            values["storage_move_restore_point_id"] = None
        with Session(self.delegate.engine) as session:
            persisted = self._lock_live_agent(session, agent_id)
            session.exec(sa.update(Agent).where(col(Agent.id) == agent_id).values(**values))
            failed = start_failed and persisted is not None and persisted.status == AgentStatus.ERROR
            delivery_ids = self._stage_failure(session, persisted) if failed else []
            session.commit()
            return delivery_ids

    def forget_storage_move_backup(self, agent_id: UUID, restore_point_id: UUID) -> None:
        """Stop naming a finished move's backup once it is removed. Left alone once another move
        has started, or names another backup."""
        self._update_agent(
            agent_id,
            {"storage_move_restore_point_id": None},
            col(Agent.storage_move_step).is_(None),
            col(Agent.storage_move_restore_point_id) == restore_point_id,
        )

    def record_provisioned_storage(self, agent_id: UUID, storage_bytes: int) -> None:
        """Record what the Agent's volume asks for, as a move that replaced it knows."""
        self._update_agent(agent_id, {"provisioned_storage_bytes": storage_bytes})

    def release_storage_move(self, agent_id: UUID) -> None:
        """Stop beating for a move its task gave up on. A move that had not finished keeps its
        step, so it reads as interrupted at once rather than once its heartbeat goes stale."""
        self._update_agent(agent_id, {"storage_move_heartbeat_at": None}, col(Agent.storage_move_step).is_not(None))

    def _update_agent(self, agent_id: UUID, values: dict[str, Any], *conditions: Any) -> None:
        with Session(self.delegate.engine) as session:
            session.exec(sa.update(Agent).where(col(Agent.id) == agent_id, *conditions).values(**values))
            session.commit()

    def save_with_lifecycle_event(
        self,
        agent: Agent,
        *,
        event_name: str,
        actor: ActorIdentity,
        previous_status: str,
        new_status: str,
        correlation_id: UUID | None = None,
        in_transaction: Callable[[Session], None] | None = None,
        idle_days: int | None = None,
        requested: bool = False,
    ) -> AgentLifecycleEventResult:
        """`in_transaction` runs after the Agent row is locked, before the fields are copied; an
        exception from it rolls the write back. `idle_days` marks a stop made by idle autostop,
        `requested` a stop a person asked for with the Stop action."""
        return self._record_agent_event(
            agent,
            event_name=event_name,
            actor=actor,
            correlation_id=correlation_id,
            previous_status=previous_status,
            new_status=new_status,
            in_transaction=in_transaction,
            idle_days=idle_days,
            requested=requested,
        )

    def save_with_failure_event(self, agent: Agent, *, report: bool = True) -> list[UUID]:
        with Session(self.delegate.engine) as session:
            persisted = self._lock_live_agent(session, agent.id)
            if persisted is None:
                return []
            self._copy_lifecycle_fields(persisted, agent)
            persisted.pinned_runtime_image = agent.pinned_runtime_image
            delivery_ids = self._stage_failure(session, persisted) if report else []
            session.commit()
            return delivery_ids

    @staticmethod
    def _lock_live_agent(session: Session, agent_id: UUID) -> Agent | None:
        return session.exec(
            select(Agent).where(col(Agent.id) == agent_id, col(Agent.deleted_at).is_(None)).with_for_update()
        ).first()

    @staticmethod
    def _copy_lifecycle_fields(persisted: Agent, agent: Agent) -> None:
        # Only the fields a lifecycle transition owns are copied onto the locked row,
        # so a concurrent edit elsewhere is not clobbered by this caller's stale copy.
        # Anything start/stop writes has to be listed here or it is silently dropped.
        persisted.status = agent.status
        persisted.last_error = agent.last_error
        persisted.last_error_code = agent.last_error_code
        persisted.last_error_detail = agent.last_error_detail
        persisted.ingest_key_encrypted = agent.ingest_key_encrypted
        persisted.memory_key_hash = agent.memory_key_hash
        persisted.running_model = agent.running_model
        persisted.running_resources = agent.running_resources
        persisted.running_browser = agent.running_browser
        persisted.running_listen_in_tools = agent.running_listen_in_tools
        persisted.provisioned_storage_bytes = agent.provisioned_storage_bytes
        persisted.running_agents_md_chars = agent.running_agents_md_chars
        persisted.running_runtime_image = agent.running_runtime_image
        persisted.running_runtime_manifest = agent.running_runtime_manifest
        persisted.running_config_version = agent.running_config_version
        persisted.running_config_digest = agent.running_config_digest
        persisted.communication_key_encrypted = agent.communication_key_encrypted

    def _stage_failure(self, session: Session, persisted: Agent) -> list[UUID]:
        return self._stage_outage(session, persisted, AGENT_FAILED, failure_code=persisted.last_error_code)

    def _stage_outage(self, session: Session, persisted: Agent, event_name: str, **reason: str | None) -> list[UUID]:
        now = datetime.now(UTC)
        emailed_at = persisted.failure_emailed_at
        send_email = emailed_at is None or now - emailed_at >= FAILURE_EMAIL_INTERVAL
        if send_email:
            persisted.failure_emailed_at = now
        session.add(persisted)
        event = EVENT_REGISTRY.build_event(
            event_name=event_name,
            schema_version=1,
            occurred_at=now,
            organization_id=persisted.organization_id,
            actor=FAILURE_ACTOR,
            subject=SubjectIdentity(
                type=SubjectIdentityType.AGENT,
                id=persisted.id,
                organization_id=persisted.organization_id,
            ),
            correlation_id=uuid4(),
            payload={
                "organization_id": persisted.organization_id,
                "agent_id": persisted.id,
                "agent_name": persisted.name,
                "runtime": persisted.agent_type,
                "send_email": send_email,
                **reason,
            },
        )
        self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
        return self.outbox_repository.delivery_ids_for_event(session, event.event_id)

    def _record_agent_event(
        self,
        agent: Agent,
        *,
        event_name: str,
        actor: ActorIdentity,
        correlation_id: UUID | None,
        previous_status: str | None,
        new_status: str | None,
        in_transaction: Callable[[Session], None] | None = None,
        idle_days: int | None = None,
        requested: bool = False,
    ) -> AgentLifecycleEventResult:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            persisted = session.exec(
                select(Agent)
                .where(
                    col(Agent.id) == agent.id,
                    col(Agent.organization_id) == agent.organization_id,
                    col(Agent.deleted_at).is_(None),
                )
                .with_for_update()
            ).first()
            if persisted is None:
                return AgentLifecycleEventResult(agent=agent, delivery_ids=[], persisted=False)
            if in_transaction is not None:
                in_transaction(session)
            self._copy_lifecycle_fields(persisted, agent)
            if event_name == AGENT_STARTED:
                persisted.unready_since = None
                persisted.crashed_since = None
                persisted.failure_emailed_at = None
            session.add(persisted)
            session.flush()
            payload: dict[str, Any] = {
                "organization_id": persisted.organization_id,
                "agent_id": persisted.id,
                "agent_name": persisted.name,
                "runtime": persisted.agent_type,
            }
            if event_name == AGENT_CREATED:
                payload["created_by_user_id"] = persisted.created_by_user_id
            else:
                payload["previous_status"] = previous_status
                payload["new_status"] = new_status
            if idle_days is not None:
                payload["idle_days"] = idle_days
            if requested:
                payload["requested"] = True
            event = EVENT_REGISTRY.build_event(
                event_name=event_name,
                schema_version=1,
                occurred_at=datetime.now(UTC),
                organization_id=persisted.organization_id,
                actor=actor,
                subject=SubjectIdentity(
                    type=SubjectIdentityType.AGENT,
                    id=persisted.id,
                    organization_id=persisted.organization_id,
                ),
                correlation_id=correlation_id or uuid4(),
                payload=payload,
            )
            self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
            delivery_ids = list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event.event_id)))
            if persisted.status == AgentStatus.ERROR:
                delivery_ids += self._stage_failure(session, persisted)
            session.commit()
            return AgentLifecycleEventResult(agent=persisted, delivery_ids=delivery_ids)

    _UPDATE_TRACKED_FIELDS: ClassVar[tuple[str, ...]] = (
        "name",
        "model",
        "approval_mode",
        "verbose_mode",
        "max_turns",
        "agent_template_id",
        "platform_template_id",
    )

    def update_scalar_fields_with_event(
        self,
        agent: Agent,
        *,
        actor: ActorIdentity,
        actor_display: str | None = None,
        correlation_id: UUID | None = None,
        in_transaction: Callable[[Session], None] | None = None,
    ) -> AgentLifecycleEventResult:
        """Persist the scalar identity/config fields `update_agent` mutates directly
        on the Agent row (name, model, approval_mode, template pin), diffing against
        the currently-persisted row and staging an `agent.updated` event only when a
        tracked field actually changed. Skills, secrets, and nested platform config
        (Slack/Telegram/Discord) are covered by their own events elsewhere and are
        deliberately excluded from this diff."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            persisted = session.exec(
                select(Agent)
                .where(
                    col(Agent.id) == agent.id,
                    col(Agent.organization_id) == agent.organization_id,
                )
                .with_for_update()
            ).first()
            if persisted is None:
                return AgentLifecycleEventResult(agent=agent, delivery_ids=[])
            if in_transaction is not None:
                in_transaction(session)
            field_changes: dict[str, dict[str, Any]] = {}
            for field in self._UPDATE_TRACKED_FIELDS:
                previous_value = getattr(persisted, field)
                new_value = getattr(agent, field)
                if previous_value != new_value:
                    field_changes[field] = {"previous": previous_value, "new": new_value}
                    setattr(persisted, field, new_value)
            session.add(persisted)
            session.flush()
            if not field_changes:
                session.commit()
                return AgentLifecycleEventResult(agent=persisted, delivery_ids=[])
            event = EVENT_REGISTRY.build_event(
                event_name=AGENT_UPDATED,
                schema_version=1,
                occurred_at=datetime.now(UTC),
                organization_id=persisted.organization_id,
                actor=actor,
                subject=SubjectIdentity(
                    type=SubjectIdentityType.AGENT,
                    id=persisted.id,
                    organization_id=persisted.organization_id,
                ),
                correlation_id=correlation_id or uuid4(),
                payload={
                    "organization_id": persisted.organization_id,
                    "agent_id": persisted.id,
                    "field_changes": field_changes,
                    "actor_display": actor_display or actor.type.value,
                    "subject_display": persisted.name,
                },
            )
            self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
            delivery_ids = list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event.event_id)))
            session.commit()
            return AgentLifecycleEventResult(agent=persisted, delivery_ids=delivery_ids)

    def set_agent_size_with_event(
        self,
        agent: Agent,
        agent_size_id: UUID | None,
        *,
        actor: ActorIdentity,
        actor_display: str,
        by_platform: bool = False,
    ) -> AgentLifecycleEventResult | None:
        """Set the size an Agent starts on next and stage `agent.agent_size.changed`.

        Writes only the size columns on the locked row, so a concurrent edit is not
        clobbered, and re-checks under share locks that the size can still be chosen, so
        it cannot be deleted, disabled or withdrawn before this commits. No Event when
        nothing changed. None when the Agent is gone.

        `by_platform` is a Platform Administrator's override: a size locks it for the
        Organization, None clears the override and puts the Agent back on the default.
        Without it, a size the platform set is refused here, under the row lock, so an
        override cannot slip in between the caller's check and this write.
        Raises AgentSizeUnavailable and AgentSizeSetByPlatform.
        """
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            persisted = session.exec(
                select(Agent)
                .where(
                    col(Agent.id) == agent.id,
                    col(Agent.organization_id) == agent.organization_id,
                    col(Agent.deleted_at).is_(None),
                )
                .with_for_update()
            ).first()
            if persisted is None:
                return None
            if persisted.agent_size_set_by_platform and not by_platform:
                raise AgentSizeSetByPlatform(persisted.id)
            previous_id = persisted.agent_size_id
            set_by_platform = by_platform and agent_size_id is not None
            if previous_id == agent_size_id and persisted.agent_size_set_by_platform == set_by_platform:
                return AgentLifecycleEventResult(agent=persisted, delivery_ids=[])
            size = None
            if agent_size_id is not None:
                size = self._lock_choosable_size(
                    session, persisted.organization_id, agent_size_id, any_enabled=by_platform
                )
                if size.is_default and not by_platform:
                    # It became the default after the caller's check; the Agent follows it.
                    agent_size_id, size = None, None
                    if previous_id is None:
                        return AgentLifecycleEventResult(agent=persisted, delivery_ids=[])
            if persisted.browser_enabled and not by_platform:
                # Under the row lock, so Browser turned on meanwhile is seen. A Platform
                # Administrator's override may still go under it: the Agent then starts
                # without a browser (browser.py).
                starts_on = size if size is not None else self._lock_default_size(session)
                if not size_holds_browser(starts_on):
                    raise AgentSizeTooSmallForBrowser(starts_on.name)
            previous = session.get(AgentSize, previous_id) if previous_id is not None else None
            persisted.agent_size_id = agent_size_id
            persisted.agent_size_set_by_platform = set_by_platform
            persisted.updated_at = datetime.now(UTC)
            session.add(persisted)
            session.flush()
            event_id = self._stage_agent_size_changed(
                session,
                persisted,
                size,
                previous,
                by_platform=by_platform,
                actor=actor,
                actor_display=actor_display,
                correlation_id=uuid4(),
            )
            delivery_ids = list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event_id)))
            session.commit()
            return AgentLifecycleEventResult(agent=persisted, delivery_ids=delivery_ids)

    @staticmethod
    def _lock_default_size(session: Session) -> AgentSize:
        """Share-lock the default size, so a catalog edit cannot change it before commit."""
        return session.exec(
            select(AgentSize).where(col(AgentSize.is_default).is_(True)).with_for_update(read=True)
        ).one()

    def set_agent_browser_with_event(
        self,
        agent: Agent,
        enabled: bool,
        *,
        actor: ActorIdentity,
        actor_display: str,
    ) -> AgentLifecycleEventResult | None:
        """Turn Browser on or off for the Agent's next start and stage `agent.browser.changed`.

        Writes only `browser_enabled` on the locked row. Turning it on re-checks, under share
        locks on the size the Agent starts on and the storage size it gets, that both hold a
        browser, so a size chosen meanwhile cannot leave it on too little memory or storage. No
        Event when nothing changed. None when the Agent is gone. Raises
        AgentSizeTooSmallForBrowser and AgentStorageTooSmallForBrowser.
        """
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            persisted = session.exec(
                select(Agent)
                .where(
                    col(Agent.id) == agent.id,
                    col(Agent.organization_id) == agent.organization_id,
                    col(Agent.deleted_at).is_(None),
                )
                .with_for_update()
            ).first()
            if persisted is None:
                return None
            previous = persisted.browser_enabled
            if previous == enabled:
                return AgentLifecycleEventResult(agent=persisted, delivery_ids=[])
            if enabled:
                size = (
                    session.get(AgentSize, persisted.agent_size_id, with_for_update={"read": True})
                    if persisted.agent_size_id is not None
                    else self._lock_default_size(session)
                )
                if size is None or not size_holds_browser(size):
                    raise AgentSizeTooSmallForBrowser(
                        size.name if size is not None else "its size",
                        set_by_platform=persisted.agent_size_set_by_platform,
                    )
                storage_size = (
                    session.get(AgentStorageSize, persisted.agent_storage_size_id, with_for_update={"read": True})
                    if persisted.agent_storage_size_id is not None
                    else self._lock_default_storage_size(session)
                )
                if storage_size is None or not storage_holds_browser(persisted.agent_type, storage_size):
                    raise AgentStorageTooSmallForBrowser(
                        storage_size.name if storage_size is not None else "its storage size",
                        set_by_platform=persisted.agent_storage_size_set_by_platform,
                    )
            persisted.browser_enabled = enabled
            persisted.updated_at = datetime.now(UTC)
            session.add(persisted)
            session.flush()
            event = EVENT_REGISTRY.build_event(
                event_name=AGENT_BROWSER_CHANGED,
                schema_version=1,
                occurred_at=datetime.now(UTC),
                organization_id=persisted.organization_id,
                actor=actor,
                subject=SubjectIdentity(
                    type=SubjectIdentityType.AGENT,
                    id=persisted.id,
                    organization_id=persisted.organization_id,
                ),
                correlation_id=uuid4(),
                payload={
                    "organization_id": persisted.organization_id,
                    "agent_id": persisted.id,
                    "browser_enabled": enabled,
                    "previous_browser_enabled": previous,
                    "actor_display": actor_display,
                    "subject_display": persisted.name,
                },
            )
            self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
            delivery_ids = list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event.event_id)))
            session.commit()
            return AgentLifecycleEventResult(agent=persisted, delivery_ids=delivery_ids)

    def set_listen_in_tools_with_event(
        self,
        agent: Agent,
        allowed_tools: list[str] | None,
        *,
        actor: ActorIdentity,
        actor_display: str,
    ) -> AgentLifecycleEventResult | None:
        """Set the tools the Agent's listen-in turns may use from its next start, and stage
        `agent.listen_in_tools.changed`.

        Writes only `listen_in_allowed_tools` on the locked row. No Event when nothing changed.
        None when the Agent is gone.
        """
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            persisted = session.exec(
                select(Agent)
                .where(
                    col(Agent.id) == agent.id,
                    col(Agent.organization_id) == agent.organization_id,
                    col(Agent.deleted_at).is_(None),
                )
                .with_for_update()
            ).first()
            if persisted is None:
                return None
            previous = persisted.listen_in_allowed_tools
            if previous == allowed_tools:
                return AgentLifecycleEventResult(agent=persisted, delivery_ids=[])
            persisted.listen_in_allowed_tools = None if allowed_tools is None else list(allowed_tools)
            persisted.updated_at = datetime.now(UTC)
            session.add(persisted)
            session.flush()
            event = EVENT_REGISTRY.build_event(
                event_name=AGENT_LISTEN_IN_TOOLS_CHANGED,
                schema_version=1,
                occurred_at=datetime.now(UTC),
                organization_id=persisted.organization_id,
                actor=actor,
                subject=SubjectIdentity(
                    type=SubjectIdentityType.AGENT,
                    id=persisted.id,
                    organization_id=persisted.organization_id,
                ),
                correlation_id=uuid4(),
                payload={
                    "organization_id": persisted.organization_id,
                    "agent_id": persisted.id,
                    "allowed_tools": persisted.listen_in_allowed_tools,
                    "previous_allowed_tools": previous,
                    "actor_display": actor_display,
                    "subject_display": persisted.name,
                },
            )
            self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
            delivery_ids = list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event.event_id)))
            session.commit()
            return AgentLifecycleEventResult(agent=persisted, delivery_ids=delivery_ids)

    @staticmethod
    def _lock_choosable_size(
        session: Session, organization_id: UUID, agent_size_id: UUID, *, any_enabled: bool
    ) -> AgentSize:
        """Share-lock a size and check, under that lock, that it can still be chosen.

        The size row's lock waits out a catalog edit that disables it, and the allowed-set
        row's lock waits out a withdrawal, so the caller's earlier check cannot go stale
        before this commits. `any_enabled` is the platform's override, which may name any
        enabled size; otherwise it must be the default or an enabled size the Organization
        is allowed. Raises AgentSizeUnavailable.
        """
        size = session.get(AgentSize, agent_size_id, with_for_update={"read": True})
        if size is None or not size.enabled:
            raise AgentSizeUnavailable(agent_size_id)
        if any_enabled or size.is_default:
            return size
        allowed = session.exec(
            select(OrganizationAgentSize.agent_size_id)
            .where(
                col(OrganizationAgentSize.organization_id) == organization_id,
                col(OrganizationAgentSize.agent_size_id) == agent_size_id,
            )
            .with_for_update(read=True)
        ).first()
        if allowed is None:
            raise AgentSizeUnavailable(agent_size_id)
        return size

    def quarantine_with_event(
        self, agent_id: UUID, *, actor: ActorIdentity, choose: Callable[[], UUID | None]
    ) -> list[UUID] | None:
        """Mark a live Agent quarantined and stage its audit Event, atomically, returning the
        Event's deliveries. `choose` is asked once the Agent is locked for the activity to
        quarantine it for, so what it reads can't change before the quarantine is decided.

        None when it is deleted or `choose` finds nothing that still applies: nothing to stop.
        Empty when it is already quarantined: the first quarantine stands, and its stop may
        still be owed."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            agent = session.exec(
                select(Agent).where(col(Agent.id) == agent_id, col(Agent.deleted_at).is_(None)).with_for_update()
            ).one_or_none()
            anomaly_id = choose() if agent is not None else None
            if agent is None or anomaly_id is None:
                return None
            if agent.quarantined_at is not None:
                return []
            agent.quarantined_at = datetime.now(UTC)
            agent.quarantined_by_anomaly_id = anomaly_id
            session.add(agent)
            session.flush()
            event_id = self._stage_quarantine_event(
                session,
                AGENT_QUARANTINED,
                agent,
                actor=actor,
                payload={"anomaly_id": anomaly_id, "actor_display": "Unusual activity checks"},
            )
            delivery_ids = self.outbox_repository.delivery_ids_for_event(session, event_id)
            session.commit()
            return delivery_ids

    def release_quarantine_with_event(
        self, agent_id: UUID, *, actor: ActorIdentity, actor_display: str, ensure_releasable: Callable[[], None]
    ) -> list[UUID] | None:
        """Lift a live Agent's quarantine and stage its audit Event, atomically. None when it
        is deleted or not quarantined. `ensure_releasable` is called once the Agent is locked
        and raises to refuse: a quarantine for activity flagged after it looked waits for the
        lock and lands after the release instead of being lost to it."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            agent = session.exec(
                select(Agent).where(col(Agent.id) == agent_id, col(Agent.deleted_at).is_(None)).with_for_update()
            ).one_or_none()
            if agent is None or agent.quarantined_at is None:
                return None
            ensure_releasable()
            anomaly_id = agent.quarantined_by_anomaly_id
            agent.quarantined_at = None
            agent.quarantined_by_anomaly_id = None
            session.add(agent)
            session.flush()
            event_id = self._stage_quarantine_event(
                session,
                AGENT_QUARANTINE_RELEASED,
                agent,
                actor=actor,
                payload={"anomaly_id": anomaly_id, "actor_display": actor_display},
            )
            delivery_ids = self.outbox_repository.delivery_ids_for_event(session, event_id)
            session.commit()
            return delivery_ids

    def _stage_quarantine_event(
        self, session: Session, event_name: str, agent: Agent, *, actor: ActorIdentity, payload: dict
    ) -> UUID:
        event = EVENT_REGISTRY.build_event(
            event_name=event_name,
            schema_version=1,
            occurred_at=datetime.now(UTC),
            organization_id=agent.organization_id,
            actor=actor,
            subject=SubjectIdentity(type=SubjectIdentityType.AGENT, id=agent.id, organization_id=agent.organization_id),
            correlation_id=uuid4(),
            payload={
                "organization_id": agent.organization_id,
                "agent_id": agent.id,
                "subject_display": agent.name,
                **payload,
            },
        )
        self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
        return event.event_id

    def _stage_agent_size_changed(
        self,
        session: Session,
        agent: Agent,
        size: AgentSize | None,
        previous: AgentSize | None,
        *,
        by_platform: bool,
        actor: ActorIdentity,
        actor_display: str | None,
        correlation_id: UUID,
    ) -> UUID:
        event = EVENT_REGISTRY.build_event(
            event_name=AGENT_AGENT_SIZE_CHANGED,
            schema_version=1,
            occurred_at=datetime.now(UTC),
            organization_id=agent.organization_id,
            actor=actor,
            subject=SubjectIdentity(
                type=SubjectIdentityType.AGENT,
                id=agent.id,
                organization_id=agent.organization_id,
            ),
            correlation_id=correlation_id,
            payload={
                "organization_id": agent.organization_id,
                "agent_id": agent.id,
                "agent_size_id": size.id if size is not None else None,
                "agent_size_name": size.name if size is not None else None,
                "previous_agent_size_id": previous.id if previous is not None else None,
                "previous_agent_size_name": previous.name if previous is not None else None,
                "by_platform": by_platform,
                "actor_display": actor_display,
                "subject_display": agent.name,
            },
        )
        self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
        return event.event_id

    def set_agent_storage_size_with_event(
        self,
        agent: Agent,
        agent_storage_size_id: UUID | None,
        *,
        actor: ActorIdentity,
        actor_display: str,
        by_platform: bool = False,
        chosen_earlier: bool = False,
    ) -> AgentLifecycleEventResult | None:
        """Set the storage size an Agent gets and stage `agent.agent_storage_size.changed`.

        `chosen_earlier` applies a size a storage move was asked for, once the Agent's files
        are on it. Whether it could be chosen was settled then: one withdrawn, disabled or
        made smaller since is still applied, as it would be to an Agent already on it.

        As `set_agent_size_with_event`, with one rule of its own, checked under the row
        lock: a size smaller than the Agent's volume already is, the default it would
        follow included, is refused, since a volume claim never shrinks: the Agent's files
        have to move first (see storage_move.py). Except when the platform clears its
        override, which only lifts the lock. And, for the Organization, a storage size too
        small for a browser while Browser is on. Raises AgentStorageSizeUnavailable,
        AgentStorageSizeSetByPlatform, AgentStorageTooSmallForBrowser and AgentStorageSizeTooSmall.
        """
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            persisted = session.exec(
                select(Agent)
                .where(
                    col(Agent.id) == agent.id,
                    col(Agent.organization_id) == agent.organization_id,
                    col(Agent.deleted_at).is_(None),
                )
                .with_for_update()
            ).first()
            if persisted is None:
                return None
            if persisted.agent_storage_size_set_by_platform and not by_platform:
                raise AgentStorageSizeSetByPlatform(persisted.id)
            previous_id = persisted.agent_storage_size_id
            set_by_platform = by_platform and agent_storage_size_id is not None
            if previous_id == agent_storage_size_id and persisted.agent_storage_size_set_by_platform == set_by_platform:
                return AgentLifecycleEventResult(agent=persisted, delivery_ids=[])
            if by_platform and agent_storage_size_id is None and not persisted.agent_storage_size_set_by_platform:
                # No override to clear: the size is the Organization's choice, so it stays.
                return AgentLifecycleEventResult(agent=persisted, delivery_ids=[])
            size = None
            if agent_storage_size_id is not None and chosen_earlier:
                size = session.get(AgentStorageSize, agent_storage_size_id, with_for_update={"read": True})
                if size is None:
                    raise AgentStorageSizeUnavailable(agent_storage_size_id)
            elif agent_storage_size_id is not None:
                size = self._lock_choosable_storage_size(
                    session, persisted.organization_id, agent_storage_size_id, any_enabled=by_platform
                )
            # The size the Agent would get: the one named, else the default it follows.
            resulting = size or self._lock_default_storage_size(session)
            # Under the row lock, so Browser turned on meanwhile is seen. As with the size, a
            # Platform Administrator may still go under it, and a move's size was checked when it
            # was asked for: the Agent then starts without a browser (browser.py).
            if (
                persisted.browser_enabled
                and not by_platform
                and not chosen_earlier
                and not storage_holds_browser(persisted.agent_type, resulting)
            ):
                raise AgentStorageTooSmallForBrowser(resulting.name)
            provisioned = persisted.provisioned_storage_bytes
            # Clearing an override only lifts the lock: the Agent follows the default but keeps
            # the volume it has, since a volume never shrinks. Checking it would leave an Agent
            # that grew past the default locked for good.
            clears_override = by_platform and agent_storage_size_id is None
            # A move's files are already on their volume: a size edited smaller since leaves the
            # Agent with more than its size, as an edit does any Agent on it.
            if (
                provisioned is not None
                and resulting.storage_bytes < provisioned
                and not clears_override
                and not chosen_earlier
            ):
                raise AgentStorageSizeTooSmall(persisted.id, provisioned, resulting.storage_bytes)
            if size is not None and size.is_default and not by_platform:
                # It became the default after the caller's check; the Agent follows it.
                agent_storage_size_id, size = None, None
                if previous_id is None:
                    return AgentLifecycleEventResult(agent=persisted, delivery_ids=[])
            previous = session.get(AgentStorageSize, previous_id) if previous_id is not None else None
            persisted.agent_storage_size_id = agent_storage_size_id
            persisted.agent_storage_size_set_by_platform = set_by_platform
            persisted.updated_at = datetime.now(UTC)
            session.add(persisted)
            session.flush()
            event_id = self._stage_agent_storage_size_changed(
                session,
                persisted,
                size,
                previous,
                by_platform=by_platform,
                actor=actor,
                actor_display=actor_display,
                correlation_id=uuid4(),
            )
            delivery_ids = list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event_id)))
            session.commit()
            return AgentLifecycleEventResult(agent=persisted, delivery_ids=delivery_ids)

    @staticmethod
    def _lock_default_storage_size(session: Session) -> AgentStorageSize:
        """Share-lock the default storage size, so a catalog edit cannot change it before commit."""
        return session.exec(
            select(AgentStorageSize).where(col(AgentStorageSize.is_default)).with_for_update(read=True)
        ).one()

    @staticmethod
    def _lock_choosable_storage_size(
        session: Session, organization_id: UUID, agent_storage_size_id: UUID, *, any_enabled: bool
    ) -> AgentStorageSize:
        """Share-lock a storage size and check, under that lock, that it can still be chosen.

        As `_lock_choosable_size`. Raises AgentStorageSizeUnavailable.
        """
        size = session.get(AgentStorageSize, agent_storage_size_id, with_for_update={"read": True})
        if size is None or not size.enabled:
            raise AgentStorageSizeUnavailable(agent_storage_size_id)
        if any_enabled or size.is_default:
            return size
        allowed = session.exec(
            select(OrganizationAgentStorageSize.agent_storage_size_id)
            .where(
                col(OrganizationAgentStorageSize.organization_id) == organization_id,
                col(OrganizationAgentStorageSize.agent_storage_size_id) == agent_storage_size_id,
            )
            .with_for_update(read=True)
        ).first()
        if allowed is None:
            raise AgentStorageSizeUnavailable(agent_storage_size_id)
        return size

    def _stage_agent_storage_size_changed(
        self,
        session: Session,
        agent: Agent,
        size: AgentStorageSize | None,
        previous: AgentStorageSize | None,
        *,
        by_platform: bool,
        actor: ActorIdentity,
        actor_display: str | None,
        correlation_id: UUID,
    ) -> UUID:
        event = EVENT_REGISTRY.build_event(
            event_name=AGENT_AGENT_STORAGE_SIZE_CHANGED,
            schema_version=1,
            occurred_at=datetime.now(UTC),
            organization_id=agent.organization_id,
            actor=actor,
            subject=SubjectIdentity(
                type=SubjectIdentityType.AGENT,
                id=agent.id,
                organization_id=agent.organization_id,
            ),
            correlation_id=correlation_id,
            payload={
                "organization_id": agent.organization_id,
                "agent_id": agent.id,
                "agent_storage_size_id": size.id if size is not None else None,
                "agent_storage_size_name": size.name if size is not None else None,
                "previous_agent_storage_size_id": previous.id if previous is not None else None,
                "previous_agent_storage_size_name": previous.name if previous is not None else None,
                "by_platform": by_platform,
                "actor_display": actor_display,
                "subject_display": agent.name,
            },
        )
        self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
        return event.event_id

    def soft_delete_with_event(
        self,
        agent: Agent,
        *,
        actor: ActorIdentity,
        actor_display: str | None = None,
        correlation_id: UUID | None = None,
    ) -> AgentLifecycleEventResult:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            persisted = session.exec(select(Agent).where(col(Agent.id) == agent.id).with_for_update()).first()
            if persisted is None:
                return AgentLifecycleEventResult(agent=agent, delivery_ids=[])
            now = datetime.now(UTC)
            persisted.deleted_at = now
            persisted.memory_key_hash = None
            session.add(persisted)
            session.flush()
            stage_agent_memory_cleanup(session, persisted.id, persisted.organization_id, now)
            stage_agent_task_cleanup(session, persisted.id, persisted.organization_id)
            # Agent deletion is a soft delete, so the database FK cascade does
            # not retire the Agent-owned Communication Connections. Release
            # their provider credentials in this same transaction so retired
            # Agents cannot keep global platform identities reserved.
            session.exec(
                sa.update(CommunicationConnection)
                .where(
                    col(CommunicationConnection.agent_id) == persisted.id,
                    col(CommunicationConnection.organization_id) == persisted.organization_id,
                    col(CommunicationConnection.retired_at).is_(None),
                )
                .values(
                    enabled=False,
                    observed_status=None,
                    credentials_encrypted="",
                    credential_fingerprint=None,
                    credential_scope_key=None,
                    retired_at=now,
                    updated_at=now,
                    revision=col(CommunicationConnection.revision) + 1,
                )
            )
            session.exec(
                sa.update(CommunicationDelivery)
                .where(
                    col(CommunicationDelivery.agent_id) == persisted.id,
                    col(CommunicationDelivery.organization_id) == persisted.organization_id,
                    col(CommunicationDelivery.status).in_(
                        [CommunicationDeliveryStatus.PENDING, CommunicationDeliveryStatus.PROCESSING]
                    ),
                )
                .values(
                    status=CommunicationDeliveryStatus.CANCELLED,
                    completed_at=now,
                    lease_expires_at=None,
                    last_error_code="CONNECTION_RETIRED",
                    last_error_message="Communication Connection was retired",
                )
            )
            session.exec(release_agent_email_addresses(now).where(col(AgentEmailAddress.agent_id) == persisted.id))
            event = EVENT_REGISTRY.build_event(
                event_name=AGENT_DELETED,
                schema_version=1,
                occurred_at=datetime.now(UTC),
                organization_id=persisted.organization_id,
                actor=actor,
                subject=SubjectIdentity(
                    type=SubjectIdentityType.AGENT,
                    id=persisted.id,
                    organization_id=persisted.organization_id,
                ),
                correlation_id=correlation_id or uuid4(),
                payload={
                    "organization_id": persisted.organization_id,
                    "agent_id": persisted.id,
                    "agent_name": persisted.name,
                    "runtime": persisted.agent_type,
                    "actor_display": actor_display or actor.type.value,
                    "subject_display": persisted.name,
                },
            )
            self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
            delivery_ids = list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event.event_id)))
            session.commit()
            return AgentLifecycleEventResult(agent=persisted, delivery_ids=delivery_ids)

    def _stage_secret_with_event(
        self,
        session: Session,
        secret: AgentSecret,
        *,
        event_name: str,
        organization_id: UUID,
        agent_name: str,
        actor: ActorIdentity,
        actor_display: str | None = None,
        correlation_id: UUID | None = None,
    ) -> list[UUID]:
        """Stage one AgentSecret and its audit event in an existing transaction."""
        if secret.provider == SecretProvider.SHAREPOINT:
            # Reconnect clears its warning atomically. Preserve broker lock order:
            # runtime first, then credential, so an in-flight handoff cannot deadlock.
            runtime = session.exec(
                select(AgentIntegrationRuntime)
                .where(AgentIntegrationRuntime.agent_id == secret.agent_id)
                .with_for_update()
            ).first()
            if runtime and runtime.bindings.get("sharepoint", {}).get("binding_id") == str(secret.id):
                runtime.bindings = {
                    **runtime.bindings,
                    "sharepoint": {**runtime.bindings["sharepoint"], "reconnect_required": False},
                }
                session.add(runtime)
        session.add(secret)
        session.flush()
        policy = session.exec(
            select(AgentIntegrationIsolation).where(
                col(AgentIntegrationIsolation.agent_id) == secret.agent_id,
                col(AgentIntegrationIsolation.provider) == secret.provider,
                col(AgentIntegrationIsolation.source) == "agent_secret",
            )
        ).first()
        if policy is None:
            session.add(
                AgentIntegrationIsolation(
                    agent_id=secret.agent_id,
                    provider=SecretProvider(secret.provider),
                    isolated=default_isolation(SecretProvider(secret.provider)),
                )
            )
        event = EVENT_REGISTRY.build_event(
            event_name=event_name,
            schema_version=1,
            occurred_at=datetime.now(UTC),
            organization_id=organization_id,
            actor=actor,
            subject=SubjectIdentity(
                type=SubjectIdentityType.AGENT,
                id=secret.agent_id,
                organization_id=organization_id,
            ),
            correlation_id=correlation_id or uuid4(),
            payload={
                "organization_id": organization_id,
                "agent_id": secret.agent_id,
                "record_id": secret.id,
                "provider": SecretProvider(secret.provider).value,
                "label": secret.secret_name,
                "shared_reference_id": secret.shared_credential_id,
                "actor_display": actor_display or actor.type.value,
                "subject_display": agent_name,
            },
        )
        self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
        return list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event.event_id)))

    def save_secret_with_event(
        self,
        secret: AgentSecret,
        *,
        event_name: str,
        organization_id: UUID,
        agent_name: str,
        actor: ActorIdentity,
        actor_display: str | None = None,
        correlation_id: UUID | None = None,
    ) -> list[UUID]:
        """Save an AgentSecret row and stage its audit event in one transaction.

        `organization_id`/`agent_name` are required explicitly since AgentSecret
        carries neither. The payload never includes `secret.content`. `secret`
        is the same object the caller holds, so it picks up DB-assigned fields
        (e.g. `id`) in place; no need to return it.
        """
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            delivery_ids = self._stage_secret_with_event(
                session,
                secret,
                event_name=event_name,
                organization_id=organization_id,
                agent_name=agent_name,
                actor=actor,
                actor_display=actor_display,
                correlation_id=correlation_id,
            )
            session.commit()
            return delivery_ids

    def delete_secret_with_event(
        self,
        agent_id: UUID,
        provider: SecretProvider,
        *,
        organization_id: UUID,
        agent_name: str,
        actor: ActorIdentity,
        actor_display: str | None = None,
        correlation_id: UUID | None = None,
    ) -> list[UUID]:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            query = (
                select(AgentSecret)
                .where(col(AgentSecret.agent_id) == agent_id)
                .where(col(AgentSecret.provider) == provider)
            )
            secret = session.exec(query).first()
            if secret is None:
                return []
            record_id, label, shared_reference_id = secret.id, secret.secret_name, secret.shared_credential_id
            session.delete(secret)
            session.exec(
                sa.delete(AgentIntegrationIsolation).where(
                    col(AgentIntegrationIsolation.agent_id) == agent_id,
                    col(AgentIntegrationIsolation.provider) == provider,
                    col(AgentIntegrationIsolation.source) == "agent_secret",
                )
            )
            session.flush()
            event = EVENT_REGISTRY.build_event(
                event_name=AGENT_SECRET_REMOVED,
                schema_version=1,
                occurred_at=datetime.now(UTC),
                organization_id=organization_id,
                actor=actor,
                subject=SubjectIdentity(
                    type=SubjectIdentityType.AGENT,
                    id=agent_id,
                    organization_id=organization_id,
                ),
                correlation_id=correlation_id or uuid4(),
                payload={
                    "organization_id": organization_id,
                    "agent_id": agent_id,
                    "record_id": record_id,
                    "provider": SecretProvider(provider).value,
                    "label": label,
                    "shared_reference_id": shared_reference_id,
                    "actor_display": actor_display or actor.type.value,
                    "subject_display": agent_name,
                },
            )
            self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
            delivery_ids = list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event.event_id)))
            session.commit()
            return delivery_ids

    def find_lifecycle_email_recipients(
        self, agent_id: UUID, organization_id: UUID, *, can_read: Callable[[UUID, UUID], bool] | None = None
    ) -> list[AgentLifecycleEmailRecipient]:
        with Session(self.delegate.engine) as session:
            agent = session.exec(
                select(Agent).where(
                    col(Agent.id) == agent_id,
                    col(Agent.organization_id) == organization_id,
                    col(Agent.deleted_at).is_(None),
                )
            ).first()
            if agent is None:
                return []
            recipients: dict[str, AgentLifecycleEmailRecipient] = {}
            for owned in [agent, *(self._live_bots(session, agent_id) if can_read is not None else [])]:
                for user in self._creator_and_owners(session, owned, can_read):
                    recipients.setdefault(
                        str(user.email).lower(),
                        AgentLifecycleEmailRecipient(
                            email=str(user.email), full_name=user.full_name, through_bot=owned.id != agent_id
                        ),
                    )
            return list(recipients.values())

    @staticmethod
    def _creator_and_owners(
        session: Session, agent: Agent, can_read: Callable[[UUID, UUID], bool] | None
    ) -> list[User]:
        creators = (
            select(User, OrganizationUser.id)
            .outerjoin(
                OrganizationUser,
                sa.and_(
                    col(OrganizationUser.user_id) == col(User.id),
                    col(OrganizationUser.organization_id) == agent.organization_id,
                ),
            )
            .where(col(User.id) == agent.created_by_user_id)
        )
        owners = (
            select(User, OrganizationUser.id)
            .join(OrganizationUser, col(OrganizationUser.user_id) == col(User.id))
            .join(AgentAccess, col(AgentAccess.membership_id) == col(OrganizationUser.id))
            .where(
                col(AgentAccess.agent_id) == agent.id,
                col(AgentAccess.organization_id) == agent.organization_id,
                col(AgentAccess.access_role_id) == AGENT_OWNER_ROLE_ID,
            )
        )
        return [
            user
            for user, membership_id in [*session.exec(creators), *session.exec(owners)]
            if can_read is None or (membership_id is not None and can_read(membership_id, agent.id))
        ]

    def find_notified_lifecycle_email_recipients(self, delivery_id: UUID) -> set[str]:
        with Session(self.delegate.engine) as session:
            return set(
                session.exec(
                    select(AgentLifecycleEmailReceipt.recipient_email).where(
                        col(AgentLifecycleEmailReceipt.delivery_id) == delivery_id
                    )
                ).all()
            )

    def record_lifecycle_email_recipient_notified(self, delivery_id: UUID, recipient_email: str) -> None:
        with Session(self.delegate.engine) as session:
            session.add(AgentLifecycleEmailReceipt(delivery_id=delivery_id, recipient_email=recipient_email))
            try:
                session.commit()
            except IntegrityError:
                # Concurrent/duplicate delivery of the same handler execution; the
                # receipt already exists, which is exactly the idempotency this records.
                session.rollback()

    def find_access_assignments(self, agent_id: UUID, organization_id: UUID) -> list[AgentAccess]:
        with Session(self.delegate.engine) as session:
            return list(
                session.exec(
                    select(AgentAccess).where(
                        col(AgentAccess.agent_id) == agent_id,
                        col(AgentAccess.organization_id) == organization_id,
                    )
                ).all()
            )

    def find_access_membership_ids(self, agent_id: UUID, organization_id: UUID) -> set[UUID]:
        return {access.membership_id for access in self.find_access_assignments(agent_id, organization_id)}

    def find_all_active_for_org(self, org_id: UUID) -> list[Agent]:
        with Session(self.delegate.engine) as session:
            query = (
                select(Agent)
                .where(col(Agent.organization_id) == org_id)
                .where(col(Agent.deleted_at).is_(None))
                .order_by(col(Agent.created_at).asc())
            )
            return list(session.exec(query).all())

    def find_live_bots(self, parent_id: UUID) -> list[Agent]:
        with Session(self.delegate.engine) as session:
            return self._live_bots(session, parent_id)

    @staticmethod
    def _live_bots(session: Session, parent_id: UUID) -> list[Agent]:
        return list(
            session.exec(
                select(Agent)
                .where(col(Agent.parent_agent_id) == parent_id, col(Agent.deleted_at).is_(None))
                .order_by(col(Agent.bot_slot).asc())
            ).all()
        )

    def find_deleted_bots(self, parent_id: UUID) -> list[Agent]:
        with Session(self.delegate.engine) as session:
            return list(
                session.exec(
                    select(Agent).where(col(Agent.parent_agent_id) == parent_id, col(Agent.deleted_at).is_not(None))
                ).all()
            )

    def find_including_deleted(self, agent_ids: Collection[UUID]) -> list[Agent]:
        """The Agents with these ids, deleted ones included. Only for the leftover report and the
        environment health page's leftovers, Platform Oversight Data: no authorization scope."""
        if not agent_ids:
            return []
        with Session(self.delegate.engine) as session:
            return list(session.exec(select(Agent).where(col(Agent.id).in_(list(agent_ids)))).all())

    def find_deleted_since(self, since: datetime) -> list[Agent]:
        """Agents and Bots deleted at or after `since`. Background work only (the leftover
        report): no authorization scope."""
        with Session(self.delegate.engine) as session:
            return list(session.exec(select(Agent).where(col(Agent.deleted_at) >= since)).all())

    def find_all_deleted_bots(self) -> list[Agent]:
        """Every deleted Bot, however long ago. Background work only (the leftover report): no
        authorization scope."""
        with Session(self.delegate.engine) as session:
            return list(
                session.exec(
                    select(Agent).where(col(Agent.parent_agent_id).is_not(None), col(Agent.deleted_at).is_not(None))
                ).all()
            )

    def deletion_events(self, agent_ids: Collection[UUID]) -> dict[UUID, datetime]:
        """When `agent.deleted` was first recorded for each of these Agents; one without it is
        left out. The event outlives the Agent's row."""
        occurred = self.outbox_repository.first_occurrences(AGENT_DELETED, [str(agent_id) for agent_id in agent_ids])
        return {UUID(subject_id): occurred_at for subject_id, occurred_at in occurred.items()}

    def record_leftovers_removed(self, agent_id: UUID, kinds: list[str]) -> None:
        """Audit that the leftover cleanup removed these kinds of a deleted Agent's objects. Background
        work only: Platform scope, since the Agent, and maybe its Organization, is gone. The
        delivery is left for reconciliation to enqueue: the job has no dispatcher."""
        self.outbox_repository.create(
            EVENT_REGISTRY.build_event(
                event_name=PLATFORM_AGENT_LEFTOVERS_REMOVED,
                schema_version=1,
                occurred_at=datetime.now(UTC),
                organization_id=None,
                actor=ActorIdentity(type=ActorIdentityType.SYSTEM, id="leftover-cleanup"),
                subject=SubjectIdentity(type=SubjectIdentityType.SYSTEM, id=f"agent-{agent_id}"),
                correlation_id=uuid4(),
                payload={
                    "agent_id": str(agent_id),
                    "kinds": kinds,
                    "actor_display": "Leftover cleanup",
                    "subject_display": f"agent-{agent_id}",
                },
            ),
            EVENT_REGISTRY,
        )

    def find_all_running(self) -> list[Agent]:
        """Live Agents currently eligible for an operator lifecycle cutover."""
        with Session(self.delegate.engine) as session:
            query = (
                select(Agent)
                .where(col(Agent.deleted_at).is_(None))
                .where(col(Agent.parent_agent_id).is_(None))
                .where(col(Agent.status) == AgentStatus.RUNNING)
                .order_by(col(Agent.organization_id), col(Agent.created_at))
            )
            return list(session.exec(query).all())

    def find_live_for_platform_usage(self) -> list[PlatformAgentIdentity]:
        """Every live Agent on the platform, with its Organization's name.

        Platform-wide by design, for the Platform resource usage page behind
        `require_platform_admin`. Only identity and lifecycle columns are read.
        """
        query = (
            sa.select(
                col(Agent.id),
                col(Agent.name),
                col(Agent.status),
                col(Agent.organization_id),
                col(Organization.name),
                col(Agent.created_at),
            )
            .join(Organization, col(Organization.id) == col(Agent.organization_id))
            .where(col(Agent.deleted_at).is_(None))
            .where(col(Agent.parent_agent_id).is_(None))
        )
        with self.delegate.engine.connect() as connection:
            return [PlatformAgentIdentity(*row) for row in connection.execute(query).all()]

    def find_failed_for_platform(self) -> list[PlatformFailedAgent]:
        """Every live Agent in ERROR on the platform, most recently changed first.

        Platform-wide by design, for the environment health page behind
        `require_platform_admin`. Only identity and the stored failure are read.
        """
        query = (
            sa.select(
                col(Agent.id),
                col(Agent.name),
                col(Agent.organization_id),
                col(Organization.name),
                col(Agent.last_error_code),
                col(Agent.last_error_detail),
                col(Agent.last_error),
                col(Agent.updated_at),
            )
            .join(Organization, col(Organization.id) == col(Agent.organization_id))
            .where(col(Agent.deleted_at).is_(None))
            .where(col(Agent.status) == AgentStatus.ERROR)
            .order_by(col(Agent.updated_at).desc())
        )
        with self.delegate.engine.connect() as connection:
            return [PlatformFailedAgent(*row) for row in connection.execute(query).all()]

    def find_platform_agents(
        self,
        *,
        organization_id: UUID | None,
        search: str | None,
        pagination: Pagination,
    ) -> tuple[list[PlatformAgentRow], int]:
        """A page of live Parent Agents across every Organization, and how many there are in all.

        Platform-wide by design, for the Platform Agents page behind `require_platform_admin`.
        Bots are left out: they run in their Parent Agent's pod, whose size, storage and
        restart are the Parent Agent's (`find_platform_bots` reads them for its row).
        Ordered by Organization name, then Agent name, so a page reads as consecutive
        Organization groups. `search` matches the Agent's, one of its live Bots', or the
        Organization's name.
        """
        query = self._platform_agent_rows().where(col(Agent.parent_agent_id).is_(None))
        if organization_id is not None:
            query = query.where(col(Agent.organization_id) == organization_id)
        if search:
            pattern = f"%{search}%"
            bot = aliased(Agent)
            a_bot_matches = exists().where(
                col(bot.parent_agent_id) == col(Agent.id),
                col(bot.deleted_at).is_(None),
                col(bot.name).ilike(pattern),
            )
            query = query.where(
                or_(col(Agent.name).ilike(pattern), col(Organization.name).ilike(pattern), a_bot_matches)
            )
        total_query = sa.select(func.count()).select_from(query.order_by(None).subquery())
        page_query = (
            query.order_by(
                func.lower(col(Organization.name)),
                col(Organization.id),
                func.lower(col(Agent.name)),
                col(Agent.id),
            )
            .offset((pagination.page - 1) * pagination.size)
            .limit(pagination.size)
        )
        with self.delegate.engine.connect() as connection:
            total = connection.execute(total_query).scalar_one()
            rows = [PlatformAgentRow(*row) for row in connection.execute(page_query).all()]
        return rows, total

    def find_platform_bots(self, parent_ids: Collection[UUID]) -> list[PlatformBotRow]:
        """The live Bots of these Parent Agents, each with its parent, in slot order."""
        if not parent_ids:
            return []
        query = (
            sa.select(col(Agent.id), col(Agent.name), col(Agent.status), col(Agent.parent_agent_id))
            .where(col(Agent.parent_agent_id).in_(list(parent_ids)), col(Agent.deleted_at).is_(None))
            .order_by(col(Agent.parent_agent_id), col(Agent.bot_slot))
        )
        with self.delegate.engine.connect() as connection:
            return [PlatformBotRow(*row) for row in connection.execute(query).all()]

    def get_platform_agent(self, agent_id: UUID) -> PlatformAgentRow | None:
        """One live Agent as the Platform Agents page reads it; None when absent or deleted."""
        query = self._platform_agent_rows().where(col(Agent.id) == agent_id)
        with self.delegate.engine.connect() as connection:
            row = connection.execute(query).first()
        return PlatformAgentRow(*row) if row is not None else None

    @staticmethod
    def _platform_agent_rows():
        # The column list is the allowlist: see PlatformAgentRow.
        return (
            sa.select(
                col(Agent.id),
                col(Agent.name),
                col(Agent.status),
                col(Agent.agent_type),
                col(Agent.created_at),
                col(Agent.organization_id),
                col(Organization.name),
                col(Agent.agent_size_id),
                col(Agent.agent_size_set_by_platform),
                col(Agent.running_resources),
                col(Agent.agent_storage_size_id),
                col(Agent.agent_storage_size_set_by_platform),
                col(Agent.provisioned_storage_bytes),
                col(Agent.storage_move_step),
                col(Agent.storage_move_heartbeat_at),
                col(Agent.storage_move_target_size_id),
                col(Agent.storage_move_outcome),
                col(Agent.storage_move_restore_point_id),
                col(Agent.storage_move_failure_reason),
            )
            .join(Organization, col(Organization.id) == col(Agent.organization_id))
            .where(col(Agent.deleted_at).is_(None))
        )

    def find_all_for_org(self, org_id: UUID) -> list[Agent]:
        """Return all agents for an org — both live and deleted."""
        with Session(self.delegate.engine) as session:
            query = select(Agent).where(col(Agent.organization_id) == org_id).order_by(col(Agent.created_at).asc())
            return list(session.exec(query).all())

    def find_all_with_litellm_keys(self) -> list[Agent]:
        """Every agent that has ever held a LiteLLM key, across all organizations.

        Deleted agents are included on purpose: their keys still appear in historical
        spend logs, and dropping them would push real cost into the unattributed
        bucket. Platform-wide by design — the cost sync builds one key-hash map per
        run rather than querying per organization.
        """
        with Session(self.delegate.engine) as session:
            query = select(Agent).where(col(Agent.litellm_key_encrypted) != "").order_by(col(Agent.created_at).asc())
            return list(session.exec(query).all())

    # --- Integration secrets ---

    def get_secret(self, agent_id: UUID, provider: SecretProvider) -> AgentSecret | None:
        with Session(self.delegate.engine) as session:
            query = (
                select(AgentSecret)
                .where(col(AgentSecret.agent_id) == agent_id)
                .where(col(AgentSecret.provider) == provider)
            )
            return session.exec(query).first()

    def list_secrets_for_organization(self, organization_id: UUID, provider: SecretProvider) -> list[AgentSecret]:
        """Every Agent Secret of ``provider`` in the Organization, soft-deleted Agents included:
        deleting an Agent keeps its secrets, and a SharePoint grant recorded there is still live."""
        with Session(self.delegate.engine) as session:
            query = (
                select(AgentSecret)
                .join(Agent, col(Agent.id) == col(AgentSecret.agent_id))
                .where(col(Agent.organization_id) == organization_id)
                .where(col(AgentSecret.provider) == provider)
            )
            return list(session.exec(query).all())

    def get_secrets_for_agent(self, agent_id: UUID) -> list[AgentSecret]:
        with Session(self.delegate.engine) as session:
            query = select(AgentSecret).where(col(AgentSecret.agent_id) == agent_id)
            return list(session.exec(query).all())

    def get_secret_summaries_for_agents(
        self, agent_ids: list[UUID], authorization_scope: AuthorizationScope
    ) -> dict[UUID, list[AgentSecretRead]]:
        if not agent_ids:
            return {}
        with Session(self.delegate.engine) as session:
            query = (
                sa.select(
                    col(AgentSecret.agent_id),
                    col(AgentSecret.provider),
                    col(AgentSecret.secret_name),
                    col(AgentSecret.shared_credential_id),
                    col(AgentIntegrationIsolation.isolated),
                    col(AgentIntegrationRuntime.bindings),
                    col(AgentIntegrationRuntime.previous_bindings),
                    col(AgentIntegrationRuntime.generation),
                    col(AgentIntegrationRuntime.state),
                    col(Agent.status),
                    col(AgentSecret.id),
                )
                .join(Agent, col(Agent.id) == col(AgentSecret.agent_id))
                .outerjoin(
                    AgentIntegrationIsolation,
                    (col(AgentIntegrationIsolation.agent_id) == col(AgentSecret.agent_id))
                    & (col(AgentIntegrationIsolation.provider) == col(AgentSecret.provider))
                    & (col(AgentIntegrationIsolation.source) == "agent_secret"),
                )
                .where(col(AgentSecret.agent_id).in_(agent_ids), *agent_scope_predicates(authorization_scope))
                .outerjoin(AgentIntegrationRuntime, col(AgentIntegrationRuntime.agent_id) == col(Agent.id))
            )
            result: dict[UUID, list[AgentSecretRead]] = {}
            for (
                agent_id,
                provider,
                name,
                credential_id,
                isolated,
                bindings,
                previous_bindings,
                generation,
                state,
                agent_status,
                binding_id,
            ) in session.connection().execute(query).all():
                metadata = isolation_read(SecretProvider(provider), isolated)
                verified = (previous_bindings or {}).get(provider, {})
                if (
                    verified.get("binding_id") == str(binding_id)
                    and verified.get("source", "agent_secret") == "agent_secret"
                ):
                    metadata.last_verified = verified.get("isolated")
                applied = (bindings or {}).get(provider)
                if applied and applied.get("binding_id") == str(binding_id):
                    metadata.reconnect_required = bool(applied.get("reconnect_required"))
                    metadata.generation = generation
                if (
                    state == "ready"
                    and agent_status == AgentStatus.RUNNING
                    and applied
                    and applied["binding_id"] == str(binding_id)
                ):
                    metadata.applied = applied["isolated"]
                    metadata.generation = generation
                    metadata.pending = metadata.desired != metadata.applied
                result.setdefault(agent_id, []).append(
                    AgentSecretRead(
                        provider=SecretProvider(provider),
                        secret_name=name,
                        shared_credential_id=credential_id,
                        isolation=metadata,
                        source="shared_credential" if credential_id else "agent_secret",
                    )
                )
            return result

    # --- Skills ---

    def save_skills(self, skills: list[AgentSkill]) -> None:
        self.delegate.save_all(skills)

    def add_skill(self, agent_id: UUID, skill_id: UUID, *, pinned_version: int) -> None:
        with Session(self.delegate.engine) as session:
            existing = session.exec(
                select(AgentSkill)
                .where(col(AgentSkill.agent_id) == agent_id)
                .where(col(AgentSkill.skill_id) == skill_id)
            ).first()
            if existing is None:
                session.add(AgentSkill(agent_id=agent_id, skill_id=skill_id, pinned_version=pinned_version))
                session.commit()

    def re_pin_skill(self, agent_id: UUID, skill_id: UUID, pinned_version: int) -> None:
        """Point an existing assignment at a different skill version."""
        with Session(self.delegate.engine) as session:
            row = session.exec(
                select(AgentSkill)
                .where(col(AgentSkill.agent_id) == agent_id)
                .where(col(AgentSkill.skill_id) == skill_id)
            ).first()
            if row is not None:
                row.pinned_version = pinned_version
                session.add(row)
                session.commit()

    def remove_skill(self, agent_id: UUID, skill_id: UUID) -> None:
        with Session(self.delegate.engine) as session:
            row = session.exec(
                select(AgentSkill)
                .where(col(AgentSkill.agent_id) == agent_id)
                .where(col(AgentSkill.skill_id) == skill_id)
            ).first()
            if row is not None:
                session.delete(row)
                session.commit()

    def get_skills_for_agent(self, agent_id: UUID) -> list[AgentSkill]:
        with Session(self.delegate.engine) as session:
            query = select(AgentSkill).where(col(AgentSkill.agent_id) == agent_id)
            return list(session.exec(query).all())

    # --- Log snapshots ---

    def save_log_snapshot(self, snapshot: AgentLogSnapshot) -> AgentLogSnapshot:
        self.delegate.save(snapshot)
        return snapshot

    def get_latest_log_snapshot(self, agent_id: UUID) -> AgentLogSnapshot | None:
        with Session(self.delegate.engine) as session:
            query = (
                select(AgentLogSnapshot)
                .where(col(AgentLogSnapshot.agent_id) == agent_id)
                .order_by(col(AgentLogSnapshot.session_ended_at).desc())
                .limit(1)
            )
            return session.exec(query).first()

    def get_snapshot_by_id(self, agent_id: UUID, snapshot_id: UUID) -> AgentLogSnapshot | None:
        with Session(self.delegate.engine) as session:
            query = select(AgentLogSnapshot).where(
                col(AgentLogSnapshot.agent_id) == agent_id,
                col(AgentLogSnapshot.id) == snapshot_id,
            )
            return session.exec(query).first()

    def get_previous_snapshot(self, agent_id: UUID, before: datetime) -> AgentLogSnapshot | None:
        with Session(self.delegate.engine) as session:
            query = (
                select(AgentLogSnapshot)
                .where(
                    col(AgentLogSnapshot.agent_id) == agent_id,
                    col(AgentLogSnapshot.session_ended_at) < before,
                )
                .order_by(col(AgentLogSnapshot.session_ended_at).desc())
                .limit(1)
            )
            return session.exec(query).first()

    def delete_old_snapshots(self, agent_id: UUID, keep: int) -> None:
        with Session(self.delegate.engine) as session:
            keep_ids_query = (
                select(AgentLogSnapshot.id)
                .where(col(AgentLogSnapshot.agent_id) == agent_id)
                .order_by(col(AgentLogSnapshot.session_ended_at).desc())
                .limit(keep)
            )
            keep_ids = list(session.exec(keep_ids_query).all())
            if not keep_ids:
                return
            old_query = select(AgentLogSnapshot).where(
                col(AgentLogSnapshot.agent_id) == agent_id,
                col(AgentLogSnapshot.id).notin_(keep_ids),
            )
            old_snapshots = list(session.exec(old_query).all())
            for snap in old_snapshots:
                session.delete(snap)
            if old_snapshots:
                session.commit()

    def save(self, agent: Agent) -> Agent:
        self.delegate.save(agent)
        return agent

    def hard_delete(self, agent_id: UUID) -> None:
        self.delegate.delete_one(Agent, agent_id)
