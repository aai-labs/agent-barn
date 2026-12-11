import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from threading import Lock
from typing import Any, ClassVar
from uuid import UUID, uuid5

from injector import inject, singleton

from api.core.config import Config
from api.domains.analytics.repository import InstallationRepository
from api.domains.events.catalog import (
    AGENT_CREATED,
    AGENT_DELETED,
    AGENT_FILE_SYNC_ENABLED,
    AGENT_MEMORY_ENABLED,
    AGENT_STARTED,
    AGENT_STOPPED,
    AGENT_UPDATED,
    COMMUNICATION_CONNECTION_CREATED,
    ORGANIZATION_CREATED,
    ORGANIZATION_DELETED,
    ORGANIZATION_LLM_BUDGET_EXHAUSTED,
    ORGANIZATION_MCP_SERVER_CREATED,
    ORGANIZATION_MEMBER_ADDED,
    ORGANIZATION_MEMBER_REMOVED,
    ORGANIZATION_OWNERSHIP_TRANSFERRED,
    ORGANIZATION_ROLE_CHANGED,
    ORGANIZATION_SUBSCRIPTION_CHANGED,
    ORGANIZATION_UPDATED,
    PLAYBOOK_EXTRACTION_REQUESTED,
    PRODUCT_ANALYTICS_HANDLER,
    SHARED_TRANSCRIPT_CREATED,
    TELEGRAM_ACCOUNT_LINKED,
    TELEGRAM_ACCOUNT_UNLINKED,
    TELEGRAM_FIRST_MESSAGE_RECEIVED,
    USER_LOGGED_IN,
    USER_ONBOARDING_COMPLETED,
    USER_SIGNED_UP,
)
from api.domains.events.handlers import (
    EventDeliveryContext,
    RetryableEventHandlerError,
    SupportedEvent,
    TerminalEventHandlerError,
)
from api.domains.events.models import ActorIdentityType, DomainEventEnvelope
from api.domains.organizations.models import Organization
from api.domains.organizations.repository import OrganizationRepository
from api.domains.users.models import User
from api.domains.users.organization_users.repository import OrganizationUserRepository
from api.domains.users.repository import UserRepository
from api.infrastructure.posthog.client import PostHogClient
from api.infrastructure.posthog.exceptions import RetryablePostHogException, TerminalPostHogException

logger = logging.getLogger(__name__)

SOURCE = "agentbarn-api"
MAX_DELIVERY_ATTEMPTS = 3
INSTALLATION_GROUP = "installation"
ORGANIZATION_GROUP = "organization"
LOCAL_ENVIRONMENT = "local"
REMOTE_ENVIRONMENT = "remote"
LOCAL_NAME_ID_LENGTH = 8
_AGENT_LIFECYCLE_FIELDS = ("agent_id", "runtime", "previous_status", "new_status")
_EVENT_FIELDS: dict[str, tuple[str, ...]] = {
    AGENT_CREATED: ("agent_id", "runtime"),
    AGENT_UPDATED: ("agent_id",),
    AGENT_STARTED: _AGENT_LIFECYCLE_FIELDS,
    AGENT_STOPPED: _AGENT_LIFECYCLE_FIELDS,
    AGENT_DELETED: ("agent_id", "runtime"),
    ORGANIZATION_CREATED: (),
    ORGANIZATION_UPDATED: ("changed_fields",),
    ORGANIZATION_DELETED: (),
    ORGANIZATION_LLM_BUDGET_EXHAUSTED: ("limit_usd",),
    USER_LOGGED_IN: ("method",),
    USER_SIGNED_UP: ("method",),
    USER_ONBOARDING_COMPLETED: (),
    TELEGRAM_ACCOUNT_LINKED: ("agent_id", "connection_id"),
    TELEGRAM_ACCOUNT_UNLINKED: ("agent_id", "connection_id", "reason"),
    TELEGRAM_FIRST_MESSAGE_RECEIVED: ("agent_id", "connection_id"),
    ORGANIZATION_MEMBER_ADDED: ("membership_id", "role"),
    ORGANIZATION_MEMBER_REMOVED: ("membership_id", "role"),
    ORGANIZATION_ROLE_CHANGED: ("membership_id", "previous_role", "new_role"),
    ORGANIZATION_OWNERSHIP_TRANSFERRED: ("previous_owner_membership_id", "new_owner_membership_id"),
}

# PostHog events derived from a Domain Event rather than named after it.
AGENT_CONFIGURED = "agent.configured"
AGENT_PAUSED = "agent.paused"
AGENT_DEPLOYED = "agent.deployed"
INTEGRATION_CONNECTED = "integration.connected"
SUBSCRIPTION_CANCELLED = "subscription.cancelled"
SUBSCRIPTION_DOWNGRADED = "subscription.downgraded"
FEATURE_USED = "feature.used"


@dataclass(frozen=True)
class _Capture:
    """One PostHog event a Domain Event sends: allowlisted payload `fields`, payload keys
    sent under another name (`renamed`, property -> payload key), fixed `properties`, and
    `when`, a test on the payload that must pass for it to be sent."""

    name: str
    fields: tuple[str, ...] = ()
    renamed: Mapping[str, str] = field(default_factory=dict)
    properties: Mapping[str, Any] = field(default_factory=dict)
    when: Callable[[Mapping[str, Any]], bool] | None = None


def _subscription_change(change: str) -> Callable[[Mapping[str, Any]], bool]:
    return lambda payload: payload.get("change") == change


def _feature(feature_name: str) -> tuple[_Capture]:
    return (_Capture(FEATURE_USED, ("agent_id",), properties={"feature_name": feature_name}),)


_SUBSCRIPTION_FIELDS = ("subscription_id", "tier_id", "provider")
_CONNECTION_FIELDS = ("agent_id", "connection_id", "runtime")
_CHANNEL = {"channel": "platform_key"}
# What each Domain Event sends. An event not listed sends itself with no extra fields.
_CAPTURES: dict[str, tuple[_Capture, ...]] = {
    **{name: (_Capture(name, fields),) for name, fields in _EVENT_FIELDS.items()},
    AGENT_UPDATED: (_Capture(AGENT_UPDATED, ("agent_id",)), _Capture(AGENT_CONFIGURED, ("agent_id",))),
    # A pause is a stop a person asked for with the Stop action, not one made to restart,
    # update or move the Agent under their name.
    AGENT_STOPPED: (
        _Capture(AGENT_STOPPED, _AGENT_LIFECYCLE_FIELDS),
        _Capture(AGENT_PAUSED, ("agent_id", "runtime"), when=lambda payload: payload.get("requested") is True),
    ),
    ORGANIZATION_SUBSCRIPTION_CHANGED: (
        _Capture(SUBSCRIPTION_CANCELLED, _SUBSCRIPTION_FIELDS, when=_subscription_change("cancel_scheduled")),
        _Capture(
            SUBSCRIPTION_DOWNGRADED,
            (*_SUBSCRIPTION_FIELDS, "scheduled_tier_id"),
            when=_subscription_change("downgrade_scheduled"),
        ),
    ),
    COMMUNICATION_CONNECTION_CREATED: (
        _Capture(AGENT_DEPLOYED, _CONNECTION_FIELDS, renamed=_CHANNEL),
        _Capture(
            INTEGRATION_CONNECTED,
            _CONNECTION_FIELDS,
            renamed=_CHANNEL,
            when=lambda payload: payload.get("first_in_organization") is True,
        ),
    ),
    AGENT_MEMORY_ENABLED: _feature("agent_memory"),
    AGENT_FILE_SYNC_ENABLED: _feature("file_sync"),
    SHARED_TRANSCRIPT_CREATED: _feature("shared_transcript"),
    PLAYBOOK_EXTRACTION_REQUESTED: _feature("playbook_extraction"),
    ORGANIZATION_MCP_SERVER_CREATED: _feature("mcp_server"),
}
_HUMAN_ACTORS = frozenset({ActorIdentityType.MEMBERSHIP, ActorIdentityType.USER})
_ORGANIZATION_CREATOR_EVENTS = frozenset({ORGANIZATION_LLM_BUDGET_EXHAUSTED})


def installation_name(config: Config, installation_id: UUID | str) -> str:
    if config.is_local_installation:
        return f"{LOCAL_ENVIRONMENT}-{str(installation_id)[:LOCAL_NAME_ID_LENGTH]}"
    return config.web_app_host


def installation_environment(config: Config) -> str:
    return LOCAL_ENVIRONMENT if config.is_local_installation else REMOTE_ENVIRONMENT


def _as_uuid(value: object) -> UUID | None:
    try:
        return value if isinstance(value, UUID) else UUID(str(value))
    except ValueError:
        return None


@inject
@singleton
@dataclass
class ProductAnalyticsHandler:
    config: Config
    installation_repository: InstallationRepository
    organization_user_repository: OrganizationUserRepository
    organization_repository: OrganizationRepository
    user_repository: UserRepository
    posthog_client: PostHogClient
    _identified_installation_name: str | None = field(default=None, init=False)
    _installation_naming_lock: Lock = field(default_factory=Lock, init=False, repr=False, compare=False)
    _identified_organization_trials: dict[UUID, bool] = field(default_factory=dict, init=False, repr=False)
    _organization_trials_lock: Lock = field(default_factory=Lock, init=False, repr=False, compare=False)

    name: ClassVar[str] = PRODUCT_ANALYTICS_HANDLER
    supported_events: ClassVar[Sequence[SupportedEvent]] = tuple(
        SupportedEvent(event_name, 1) for event_name in _CAPTURES
    )

    def handle(self, event: DomainEventEnvelope, context: EventDeliveryContext) -> None:
        if not self.config.is_analytics_enabled:
            return
        if event.actor.type not in _HUMAN_ACTORS and not self._is_organization_creator_event(event):
            return
        captures = _captures(event)
        if not captures:
            return
        organization = (
            self.organization_repository.get(event.organization_id) if event.organization_id is not None else None
        )
        user = self._resolve_user(event, organization)
        if user is None:
            logger.info(
                "Product analytics skipped: event_id=%s event_name=%s reason=actor_not_found",
                event.event_id,
                event.event_name,
            )
            return

        try:
            self._send_messages(event, captures, user, organization)
        except RetryablePostHogException as exc:
            if context.attempt_count < MAX_DELIVERY_ATTEMPTS:
                raise RetryableEventHandlerError(str(exc)) from exc
            logger.warning(
                "Product analytics dropped: event_id=%s event_name=%s attempt_count=%s error=%s",
                event.event_id,
                event.event_name,
                context.attempt_count,
                exc,
            )
        except TerminalPostHogException as exc:
            raise TerminalEventHandlerError(str(exc)) from exc

    def _send_messages(
        self,
        event: DomainEventEnvelope,
        captures: Sequence[_Capture],
        user: User,
        organization: Organization | None,
    ) -> None:
        is_trial = organization.is_trial if organization is not None else None
        identify_organization = is_trial is not None and self._organization_needs_identify(
            event.organization_id, is_trial
        )
        # The singleton is shared by worker threads. Hold the lock through a
        # naming send so another delivery cannot name the same Installation too.
        with self._installation_naming_lock:
            name = self._installation_name()
            if name != self._identified_installation_name:
                self.posthog_client.send_batch(
                    self._messages(
                        event, captures, user, is_trial, identify=True, identify_organization=identify_organization
                    )
                )
                self._identified_installation_name = name
                self._remember_organization_trial(event.organization_id, is_trial, identify_organization)
                return
        self.posthog_client.send_batch(
            self._messages(event, captures, user, is_trial, identify=False, identify_organization=identify_organization)
        )
        self._remember_organization_trial(event.organization_id, is_trial, identify_organization)

    def _organization_needs_identify(self, organization_id: UUID | None, is_trial: bool) -> bool:
        with self._organization_trials_lock:
            return self._identified_organization_trials.get(organization_id) != is_trial

    def _remember_organization_trial(
        self, organization_id: UUID | None, is_trial: bool | None, identified: bool
    ) -> None:
        if not identified or organization_id is None or is_trial is None:
            return
        with self._organization_trials_lock:
            self._identified_organization_trials[organization_id] = is_trial

    def _installation_name(self) -> str:
        return installation_name(self.config, self.installation_repository.get_id())

    @staticmethod
    def _is_organization_creator_event(event: DomainEventEnvelope) -> bool:
        return event.actor.type == ActorIdentityType.SYSTEM and event.event_name in _ORGANIZATION_CREATOR_EVENTS

    def _resolve_user(self, event: DomainEventEnvelope, organization: Organization | None) -> User | None:
        if self._is_organization_creator_event(event):
            creator_id = organization.created_by_user_id if organization is not None else None
            return self.user_repository.get(creator_id) if creator_id is not None else None
        actor_id = _as_uuid(event.actor.id)
        if actor_id is None:
            return None
        if event.actor.type == ActorIdentityType.USER:
            return self.user_repository.get(actor_id)
        if event.event_name == ORGANIZATION_MEMBER_REMOVED and actor_id == _as_uuid(event.payload.get("membership_id")):
            leaver_id = _as_uuid(event.payload.get("user_id"))
            return self.user_repository.get(leaver_id) if leaver_id is not None else None
        if event.organization_id is None:
            return None
        member = self.organization_user_repository.get_member_with_user_by_membership_id(
            actor_id, event.organization_id
        )
        return member[1] if member is not None else None

    def _messages(
        self,
        event: DomainEventEnvelope,
        captures: Sequence[_Capture],
        user: User,
        is_trial: bool | None,
        identify: bool,
        identify_organization: bool,
    ) -> list[dict[str, Any]]:
        organization_id = event.organization_id
        installation_id = str(self.installation_repository.get_id())
        common = {"source": SOURCE, "$geoip_disable": True, "$lib": SOURCE}
        groups = {INSTALLATION_GROUP: installation_id}
        name = installation_name(self.config, installation_id)
        properties: dict[str, Any] = {
            **common,
            "installation_id": installation_id,
            "installation_name": name,
            "installation_environment": installation_environment(self.config),
        }
        if organization_id is not None:
            groups[ORGANIZATION_GROUP] = str(organization_id)
            properties["organization_id"] = str(organization_id)
        if is_trial is not None:
            properties["is_trial"] = is_trial
        properties["$groups"] = groups
        envelope = {"distinct_id": str(user.id), "timestamp": event.occurred_at.isoformat()}
        messages = [
            {
                **envelope,
                "event": capture.name,
                # The Domain Event's own capture keeps its id; a derived one gets its own, stable
                # across redeliveries.
                "uuid": str(
                    event.event_id if capture.name == event.event_name else uuid5(event.event_id, capture.name)
                ),
                "properties": {**self._event_fields(event, capture), **capture.properties, **properties},
            }
            for capture in captures
        ]
        if identify:
            messages.append(
                self._group_identify(event, envelope, common, INSTALLATION_GROUP, installation_id, {"name": name})
            )
        if identify_organization and organization_id is not None:
            messages.append(
                self._group_identify(
                    event, envelope, common, ORGANIZATION_GROUP, str(organization_id), {"is_trial": is_trial}
                )
            )
        return messages

    @staticmethod
    def _group_identify(
        event: DomainEventEnvelope,
        envelope: dict[str, Any],
        common: dict[str, Any],
        group_type: str,
        group_key: str,
        group_set: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            **envelope,
            "event": "$groupidentify",
            "uuid": str(uuid5(event.event_id, group_type)),
            "properties": {**common, "$group_type": group_type, "$group_key": group_key, "$group_set": group_set},
        }

    @staticmethod
    def _event_fields(event: DomainEventEnvelope, capture: _Capture) -> dict[str, Any]:
        keys = {**{key: key for key in capture.fields}, **capture.renamed}
        fields = {
            name: str(value) if isinstance(value, UUID) else value
            for name, key in keys.items()
            if (value := event.payload.get(key)) is not None
        }
        if event.event_name == AGENT_UPDATED:
            fields["changed_fields"] = sorted(event.payload.get("field_changes") or {})
        return fields


def _captures(event: DomainEventEnvelope) -> tuple[_Capture, ...]:
    """What `event` sends: none when every capture's test fails."""
    return tuple(
        capture
        for capture in _CAPTURES.get(event.event_name, (_Capture(event.event_name),))
        if capture.when is None or capture.when(event.payload)
    )
