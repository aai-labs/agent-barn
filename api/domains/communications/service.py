import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal, NoReturn
from uuid import UUID

from cryptography.fernet import InvalidToken
from fastapi import HTTPException, status
from injector import inject, singleton
from pydantic import ValidationError

from api.core.config import Config
from api.domains.agents.authorization import AgentAuthorization
from api.domains.agents.models import Agent, AgentType
from api.domains.auth.models import CurrentUserContext
from api.domains.communications.addressing import build_local_part, compose_address
from api.domains.communications.delivery_repository import (
    CommunicationDeliveryRepository,
    CommunicationDeliveryRetryError,
)
from api.domains.communications.email_address_repository import AgentEmailAddressRepository
from api.domains.communications.error_details import normalize_communication_error
from api.domains.communications.models import (
    AgentEmailAddress,
    CommunicationConnection,
    CommunicationConnectionCreate,
    CommunicationConnectionRead,
    CommunicationConnectionUpdate,
    CommunicationDiagnosticsRead,
    CommunicationDirection,
    CommunicationDirectoryEntryRead,
    CommunicationDirectoryPreview,
    CommunicationDirectoryPreviewRead,
    CommunicationErrorCategory,
    CommunicationInstallLinkRead,
    CommunicationJournalEntryRead,
    CommunicationJournalStage,
    CommunicationRetryRead,
    ConnectionObservedStatus,
    PlatformCapability,
    PlatformDescriptorRead,
)
from api.domains.communications.operations import CommunicationOperationalRepository
from api.domains.communications.plugins.registry import PlatformPluginRegistry
from api.domains.communications.repository import (
    CommunicationConnectionConflictError,
    CommunicationConnectionRepository,
    ConnectionCreatedBy,
)
from api.domains.communications.transport import NATIVE_PLATFORM_KEYS, platform_transport
from api.domains.events import resolve_actor_identity
from api.domains.rbac.catalog import PermissionKey
from api.domains.usage.guard import UsageAction, UsageGuard, UsageSubject
from api.infrastructure.crypto import decrypt_token, encrypt_token
from api.infrastructure.shared.models import PaginatedItems, Pagination

BOT_UNSUPPORTED_PLATFORMS = frozenset({"teams", "agentbarn_telegram", "whatsapp"})
# Why a Platform is refused for a Bot, where saying so helps the person choose instead.
_BOT_UNSUPPORTED_REASONS = {
    "whatsapp": "a WhatsApp Connection links one phone to the whole Agent pod, which its Bots share. "
    "Add WhatsApp to the Parent Agent instead",
}
BOT_PLATFORM_CONFLICTS = {"telegram": "agentbarn_telegram", "agentbarn_telegram": "telegram"}
MAX_DIAGNOSTICS_WINDOW_DAYS = 90

# OpenClaw has one rule per Agent for untagged messages, so it can't answer them in
# some channels while only listening in others.
_CUSTOM_SLACK_UNSUPPORTED = "A Custom Slack server is available only for Hermes Agents, not OpenClaw Agents or Bots"
_ALLOWED_BOTS_UNSUPPORTED = (
    "Bot access and Allowed bots are available only for Hermes Agents, not OpenClaw Agents or Bots"
)
_OPENCLAW_MENTION_CONFLICT = (
    "On OpenClaw, Require @mention can't be off while the Agent has listen-in channels. "
    "Turn it on, or remove the listen-in channels."
)


def _problem(exc: Exception, plugin) -> str:
    """Describe configuration errors without Pydantic's raw validation inputs."""
    if not isinstance(exc, ValidationError):
        return str(exc)
    fields = {**plugin.settings_model.model_fields, **plugin.credentials_model.model_fields}
    problems = []
    for error in exc.errors(include_url=False, include_input=False, include_context=False):
        loc = error["loc"]
        message = error["msg"].removeprefix("Value error, ")
        field = fields.get(str(loc[0])) if loc else None
        name = (field.title if field and field.title else None) or ".".join(str(part) for part in loc)
        problems.append(f"{name}: {message}" if name else message)
    return "; ".join(problems)


# A directory read talks to the provider, so a failure is usually the operator's
# credentials or scopes rather than a bug. 401/403 are deliberately never used:
# the web client treats them as its own session expiring and would sign the user
# out because a Slack token was wrong.
_DIRECTORY_ERROR_STATUS = {
    CommunicationErrorCategory.AUTHENTICATION: status.HTTP_400_BAD_REQUEST,
    CommunicationErrorCategory.AUTHORIZATION: status.HTTP_400_BAD_REQUEST,
    CommunicationErrorCategory.CONFIGURATION: status.HTTP_400_BAD_REQUEST,
    CommunicationErrorCategory.PROVIDER_REJECTED: status.HTTP_400_BAD_REQUEST,
    CommunicationErrorCategory.RATE_LIMITED: status.HTTP_429_TOO_MANY_REQUESTS,
    CommunicationErrorCategory.TIMEOUT: status.HTTP_504_GATEWAY_TIMEOUT,
    CommunicationErrorCategory.NETWORK: status.HTTP_502_BAD_GATEWAY,
    CommunicationErrorCategory.PROVIDER_UNAVAILABLE: status.HTTP_502_BAD_GATEWAY,
    CommunicationErrorCategory.UNKNOWN: status.HTTP_502_BAD_GATEWAY,
}


@dataclass(frozen=True)
class TeamsAppIdentity:
    """Which Microsoft app, in which tenant, is behind a Teams connection. Nothing secret."""

    app_id: str
    tenant_id: str


@dataclass(frozen=True)
class TeamsAppCredentials:
    """The Microsoft app behind a Teams connection, secret included, for server-side use only."""

    app_id: str
    tenant_id: str
    # Kept out of repr so it can't end up in a log line or traceback.
    app_password: str = field(repr=False)


@inject
@singleton
@dataclass
class CommunicationsService:
    config: Config
    authorization: AgentAuthorization
    repository: CommunicationConnectionRepository
    addresses: AgentEmailAddressRepository
    plugins: PlatformPluginRegistry
    usage: UsageGuard
    delivery_repository: CommunicationDeliveryRepository | None = None
    operations: CommunicationOperationalRepository | None = None

    def list_platforms(self, context: CurrentUserContext) -> list[PlatformDescriptorRead]:
        membership = context.require_current_user_organization()
        return [
            descriptor
            for descriptor in self.plugins.descriptors()
            if self.usage.allows(
                membership.organization_id, UsageAction.CONNECT_CHANNEL, UsageSubject(platform_key=descriptor.key)
            )
        ]

    def list_connections(
        self,
        agent_id: UUID,
        context: CurrentUserContext,
    ) -> list[CommunicationConnectionRead]:
        self.authorization.require_visible(context, agent_id)
        scope = self.authorization.authorization_scope(context, PermissionKey.AGENT_READ)
        connections = self.repository.list_active_for_agent(agent_id, scope)
        addresses = self.addresses.addresses_for([connection.id for connection in connections])
        return [self._read(connection, addresses) for connection in connections]

    def _raise_directory_error(self, exc: Exception, operation: str) -> NoReturn:
        """Translate a provider-side directory failure into a bounded HTTP error.

        Provider text never reaches the client: only the normalized summary, which
        carries a validated provider code (for example `missing_scope`) when there is
        one — the difference between "your token lacks a scope" and an opaque 500.
        """
        normalized = normalize_communication_error(exc, operation=operation)
        category = normalized.details.category if normalized.details else CommunicationErrorCategory.UNKNOWN
        raise HTTPException(
            status_code=_DIRECTORY_ERROR_STATUS.get(category, status.HTTP_502_BAD_GATEWAY),
            # The summary already carries the HTTP status and provider code when known.
            detail=normalized.summary or "The provider reported an error",
        )

    def list_connection_directory(
        self,
        agent_id: UUID,
        connection_id: UUID,
        kind: str,
        search: str | None,
        guild_id: str | None,
        context: CurrentUserContext,
    ) -> list[CommunicationDirectoryEntryRead]:
        self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        scope = self.authorization.authorization_scope(context, PermissionKey.AGENT_UPDATE)
        connection = self.repository.get_active_in_scope(connection_id, agent_id, scope)
        if connection is None:
            self._raise_not_found(connection_id)
        plugin = self._require_plugin(connection.platform_key)
        if PlatformCapability.DIRECTORY_DISCOVERY not in plugin.capabilities:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This platform does not support directory discovery",
            )
        try:
            entries = plugin.list_directory_entries(
                plugin.settings_model.model_validate(plugin.validate_stored_settings(connection.settings)),
                plugin.credentials_model.model_validate(
                    self._decrypt_credentials(plugin, connection.credentials_encrypted)
                ),
                kind=kind,
                search=search,
                guild_id=guild_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_problem(exc, plugin)) from exc
        except HTTPException:
            raise
        except Exception as exc:
            self._raise_directory_error(exc, f"list_directory_{kind}")
        return [CommunicationDirectoryEntryRead.model_validate(entry) for entry in entries]

    def preview_connection_directory(
        self,
        agent_id: UUID,
        data: CommunicationDirectoryPreview,
        context: CurrentUserContext,
    ) -> CommunicationDirectoryPreviewRead:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        self.authorization.require_action_for_visible(context, agent, PermissionKey.AGENT_SECRET_MANAGE)
        plugin = self._require_plugin(data.platform_key)
        if PlatformCapability.DIRECTORY_DISCOVERY not in plugin.capabilities:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This platform does not support directory discovery",
            )
        try:
            preview_settings = dict(data.settings)
            preview_settings.pop("default_delivery_target", None)
            settings = plugin.settings_model.model_validate(preview_settings)
            credentials = plugin.credentials_model.model_validate(data.credentials)
            entries = plugin.list_directory_entries(settings, credentials, kind=data.kind, guild_id=data.guild_id)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_problem(exc, plugin)) from exc
        except HTTPException:
            raise
        except Exception as exc:
            self._raise_directory_error(exc, "preview_directory")
        return CommunicationDirectoryPreviewRead(
            entries=[CommunicationDirectoryEntryRead.model_validate(entry) for entry in entries],
        )

    def create_connection(
        self,
        agent_id: UUID,
        data: CommunicationConnectionCreate,
        context: CurrentUserContext,
    ) -> CommunicationConnectionRead:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        self.authorization.require_action_for_visible(context, agent, PermissionKey.AGENT_SECRET_MANAGE)
        plugin = self._require_plugin(data.platform_key)
        self._reject_web_chat_mutation(plugin.key)
        self._require_platform_allowed_with_bots(agent, plugin.key, plugin.display_name)
        if not plugin.is_offered():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{plugin.display_name} is not available",
            )
        self.usage.check(agent.organization_id, UsageAction.CONNECT_CHANNEL, UsageSubject(platform_key=plugin.key))
        validated = self._validate(
            plugin,
            data.settings,
            data.credentials,
            organization_id=agent.organization_id,
            agent_id=agent.id,
        )
        self._require_openclaw_mention_rule(agent, context, plugin.key, validated.settings, data.enabled)
        self._require_custom_slack_runtime(agent, plugin.key, validated.settings)
        self._require_allowed_bots_runtime(agent, plugin.key, validated.settings)
        connection = CommunicationConnection(
            organization_id=agent.organization_id,
            agent_id=agent.id,
            platform_key=plugin.key,
            display_name=data.display_name.strip(),
            enabled=data.enabled,
            schema_version=plugin.schema_version,
            settings=validated.settings,
            credentials_encrypted=self._encrypt_credentials(validated.credentials),
            external_identity=validated.external_identity,
            credential_fingerprint=validated.credential_fingerprint,
            credential_scope_key=validated.credential_scope_key,
            observed_status=ConnectionObservedStatus.PENDING if data.enabled else None,
        )
        try:
            created = self.repository.create(
                connection,
                allocate_address=self._address_allocator(plugin, agent) if self._allocates_address(plugin) else None,
                created_by=ConnectionCreatedBy(
                    actor=resolve_actor_identity(context, agent.organization_id),
                    runtime=agent.agent_type,
                ),
            )
            return self._read(created)
        except CommunicationConnectionConflictError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    def _require_platform_allowed_with_bots(self, agent: Agent, platform_key: str, display_name: str) -> None:
        if agent.parent_agent_id is not None and platform_key in BOT_UNSUPPORTED_PLATFORMS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{display_name} is not available for a Bot"
                + (f": {reason}" if (reason := _BOT_UNSUPPORTED_REASONS.get(platform_key)) else ""),
            )
        conflicting = BOT_PLATFORM_CONFLICTS.get(platform_key)
        if conflicting and conflicting in self.repository.related_bot_platform_keys(agent):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Agent Barn Telegram on a Parent Agent cannot run alongside a Bot's own Telegram",
            )

    def _allocates_address(self, plugin) -> bool:
        return PlatformCapability.MANAGED_ADDRESS in plugin.capabilities

    def _address_allocator(self, plugin, agent: Agent) -> Callable[[UUID], AgentEmailAddress]:
        del plugin
        mailbox = self.config.agent_email_mailbox.strip()
        domain = self.config.agent_email_domain.strip()

        def allocate(connection_id: UUID) -> AgentEmailAddress:
            local_part = build_local_part(agent.name)
            return AgentEmailAddress(
                organization_id=agent.organization_id,
                agent_id=agent.id,
                connection_id=connection_id,
                local_part=local_part,
                address=compose_address(mailbox, local_part, domain),
            )

        return allocate

    def update_connection(
        self,
        agent_id: UUID,
        connection_id: UUID,
        data: CommunicationConnectionUpdate,
        context: CurrentUserContext,
    ) -> CommunicationConnectionRead:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        action_scope = self.authorization.authorization_scope(context, PermissionKey.AGENT_UPDATE)
        connection = self.repository.get_active_in_scope(connection_id, agent_id, action_scope)
        if connection is None:
            self._raise_not_found(connection_id)
        if connection.platform_key == "web":
            return self._release_held_web_chat(agent, connection, data)
        if data.enabled and not connection.enabled:
            self.usage.check(
                agent.organization_id, UsageAction.CONNECT_CHANNEL, UsageSubject(platform_key=connection.platform_key)
            )

        if data.credentials is not None:
            self.authorization.require_action_for_visible(context, agent, PermissionKey.AGENT_SECRET_MANAGE)
        plugin = self._require_plugin(connection.platform_key)
        credentials = self._replaced_credentials(plugin, connection.credentials_encrypted, data.credentials)
        settings = data.settings if data.settings is not None else connection.settings
        validated = self._validate(
            plugin,
            settings,
            credentials,
            organization_id=agent.organization_id,
            agent_id=agent.id,
        )
        enabled = connection.enabled if data.enabled is None else data.enabled
        self._require_openclaw_mention_rule(
            agent, context, connection.platform_key, validated.settings, enabled, replacing=connection.id
        )
        self._require_custom_slack_runtime(agent, connection.platform_key, validated.settings)
        self._require_allowed_bots_runtime(agent, connection.platform_key, validated.settings)
        if data.display_name is not None:
            connection.display_name = data.display_name.strip()
        if data.enabled is not None:
            connection.enabled = data.enabled
        if data.enabled:
            connection.resume()
        connection.schema_version = plugin.schema_version
        connection.settings = validated.settings
        connection.credentials_encrypted = self._encrypt_credentials(validated.credentials)
        connection.external_identity = validated.external_identity
        # New credentials may belong to another workspace; it is learned again when needed.
        connection.external_workspace_id = None
        connection.credential_fingerprint = validated.credential_fingerprint
        connection.credential_scope_key = validated.credential_scope_key
        connection.observed_status = ConnectionObservedStatus.PENDING if connection.enabled else None
        connection.last_error_code = None
        connection.last_error_message = None
        connection.last_error_details = None
        try:
            updated = self.repository.update(connection, expected_revision=data.revision)
            return self._read(updated)
        except CommunicationConnectionConflictError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    def retire_connection(
        self,
        agent_id: UUID,
        connection_id: UUID,
        revision: int,
        context: CurrentUserContext,
    ) -> None:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        self.authorization.require_action_for_visible(context, agent, PermissionKey.AGENT_SECRET_MANAGE)
        action_scope = self.authorization.authorization_scope(context, PermissionKey.AGENT_UPDATE)
        connection = self.repository.get_active_in_scope(connection_id, agent_id, action_scope)
        if connection is None:
            self._raise_not_found(connection_id)
        self._reject_web_chat_mutation(connection.platform_key)
        try:
            if not self.repository.retire(connection_id, expected_revision=revision):
                self._raise_not_found(connection_id)
        except CommunicationConnectionConflictError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    def get_connection_summary(
        self,
        agent_id: UUID,
        connection_id: UUID,
        context: CurrentUserContext,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        window_minutes: int | None = None,
    ) -> CommunicationDiagnosticsRead:
        self.authorization.require_visible(context, agent_id)
        read_scope = self.authorization.authorization_scope(context, PermissionKey.AGENT_READ)
        connection = self.repository.get_active_in_scope(connection_id, agent_id, read_scope)
        if connection is None:
            self._raise_not_found(connection_id)

        window_end = self._as_utc(until) if until is not None else datetime.now(UTC)
        default_minutes = window_minutes or 24 * 60
        window_start = self._as_utc(since) if since is not None else window_end - timedelta(minutes=default_minutes)
        self._validate_window(window_start, window_end)
        operations = self.operations or getattr(self.repository, "operations", None)
        if operations is None:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Diagnostics are unavailable")
        snapshot = operations.diagnostics_snapshot(
            organization_id=connection.organization_id,
            agent_id=agent_id,
            connection_id=connection.id,
            authorization_scope=read_scope,
            window_start=window_start,
            window_end=window_end,
        )
        return CommunicationDiagnosticsRead(
            connection=self._read(connection),
            provider_connectivity=connection.observed_status,
            end_to_end_health=operations.end_to_end_health(
                connection.observed_status,
                snapshot.delivery_counts,
                oldest_pending_delivery_age_seconds=snapshot.oldest_pending_delivery_age_seconds,
            ),
            pipeline=snapshot.pipeline,
            delivery_counts=snapshot.delivery_counts,
            queue_depth=snapshot.queue_depth,
            oldest_queued_age_seconds=snapshot.oldest_queued_age_seconds,
            oldest_pending_delivery_age_seconds=snapshot.oldest_pending_delivery_age_seconds,
            latency=snapshot.latency,
            last_successful_connection_at=snapshot.last_successful_connection_at,
            current_error_age_seconds=snapshot.current_error_age_seconds,
            consecutive_failure_count=snapshot.consecutive_failure_count,
            delivery_success_rate=snapshot.delivery_success_rate,
            recent_failures=snapshot.recent_failures,
            latest_transitions=snapshot.latest_transitions,
            connection_history=snapshot.connection_history,
            connection_incidents=snapshot.connection_incidents,
            reconnect_count=snapshot.reconnect_count,
            median_connect_time_ms=snapshot.median_connect_time_ms,
            longest_outage_ms=snapshot.longest_outage_ms,
            window_start=window_start,
            window_end=window_end,
        )

    def list_journal_entries(
        self,
        agent_id: UUID,
        connection_id: UUID,
        context: CurrentUserContext,
        *,
        page: int,
        page_size: int,
        kind: str,
        since: datetime | None = None,
        until: datetime | None = None,
        stage: CommunicationJournalStage | None = None,
        failed_only: bool = False,
        retryable_only: bool = False,
        direction: CommunicationDirection | None = None,
        delivery_id: UUID | None = None,
        order: str = "desc",
    ) -> PaginatedItems[CommunicationJournalEntryRead]:
        self.authorization.require_visible(context, agent_id)
        read_scope = self.authorization.authorization_scope(context, PermissionKey.AGENT_READ)
        connection = self.repository.get_active_in_scope(connection_id, agent_id, read_scope)
        if connection is None:
            self._raise_not_found(connection_id)
        operations = self.operations or getattr(self.repository, "operations", None)
        if operations is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Connection activity is unavailable"
            )
        normalized_since = self._as_utc(since) if since is not None else None
        normalized_until = self._as_utc(until) if until is not None else None
        self._validate_window(normalized_since, normalized_until)
        return operations.find_journal_page(
            organization_id=connection.organization_id,
            agent_id=agent_id,
            connection_id=connection.id,
            authorization_scope=read_scope,
            pagination=Pagination(page=page, size=page_size),
            kind=kind,
            since=normalized_since,
            until=normalized_until,
            stage=stage,
            failed_only=failed_only,
            retryable_only=retryable_only,
            direction=direction,
            delivery_id=delivery_id,
            order=order,
        )

    def reconnect_connection(
        self,
        agent_id: UUID,
        connection_id: UUID,
        context: CurrentUserContext,
    ) -> NoReturn:
        self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        action_scope = self.authorization.authorization_scope(context, PermissionKey.AGENT_UPDATE)
        connection = self.repository.get_active_in_scope(connection_id, agent_id, action_scope)
        if connection is None:
            self._raise_not_found(connection_id)
        self._raise_recovery_conflict(connection)

    def retry_delivery(
        self,
        agent_id: UUID,
        connection_id: UUID,
        delivery_id: UUID,
        context: CurrentUserContext,
    ) -> CommunicationRetryRead:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        action_scope = self.authorization.authorization_scope(context, PermissionKey.AGENT_UPDATE)
        connection = self.repository.get_active_in_scope(connection_id, agent_id, action_scope)
        if connection is None:
            self._raise_not_found(connection_id)
        self._require_recovery_action(connection, "retry_delivery")
        if self.delivery_repository is None:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Recovery is unavailable")
        try:
            delivery = self.delivery_repository.retry_dead_lettered(
                delivery_id,
                agent_id=agent.id,
                connection_id=connection_id,
                actor=resolve_actor_identity(context, agent.organization_id),
            )
        except CommunicationDeliveryRetryError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        return CommunicationRetryRead(
            delivery_id=delivery.id,
            status=delivery.status,
            attempt_count=delivery.attempt_count,
            requested_at=datetime.now(UTC),
        )

    def build_install_link(
        self,
        agent_id: UUID,
        connection_id: UUID,
        context: CurrentUserContext,
    ) -> CommunicationInstallLinkRead:
        self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        scope = self.authorization.authorization_scope(context, PermissionKey.AGENT_UPDATE)
        connection = self.repository.get_active_in_scope(connection_id, agent_id, scope)
        if connection is None:
            self._raise_not_found(connection_id)

        plugin = self._require_plugin(connection.platform_key)
        if PlatformCapability.INSTALL_LINK not in plugin.capabilities:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{plugin.display_name} does not provide a bot install link",
            )
        try:
            url = plugin.build_install_link(
                plugin.settings_model.model_validate(connection.settings),
                plugin.credentials_model.model_validate(
                    self._decrypt_credentials(plugin, connection.credentials_encrypted)
                ),
            )
            return CommunicationInstallLinkRead(url=url)
        except NotImplementedError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{plugin.display_name} does not provide a bot install link",
            ) from exc
        except (ValidationError, ValueError, PermissionError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_problem(exc, plugin)) from exc

    def build_app_package(
        self,
        agent_id: UUID,
        connection_id: UUID,
        context: CurrentUserContext,
    ) -> tuple[str, bytes]:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        scope = self.authorization.authorization_scope(context, PermissionKey.AGENT_UPDATE)
        connection = self.repository.get_active_in_scope(connection_id, agent_id, scope)
        if connection is None:
            self._raise_not_found(connection_id)

        plugin = self._require_plugin(connection.platform_key)
        if PlatformCapability.APPLICATION_PROVISIONING not in plugin.capabilities:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{plugin.display_name} does not provide an installable app package",
            )
        # The provider binds an app to its bot, not to our Connection. Packaging
        # under the bot's first Connection keeps the app's identity when a
        # Connection is retired and re-created for the same bot, so the package
        # updates the installed app instead of registering a conflicting second one.
        package_connection_id = connection.id
        if connection.external_identity:
            package_connection_id = (
                self.repository.first_connection_id_for_identity(
                    connection.organization_id, connection.platform_key, connection.external_identity
                )
                or connection.id
            )
        try:
            return plugin.build_app_package(
                plugin.settings_model.model_validate(connection.settings),
                plugin.credentials_model.model_validate(
                    self._decrypt_credentials(plugin, connection.credentials_encrypted)
                ),
                connection_id=package_connection_id,
                # The package names the bot as people see it in the provider, so
                # it carries the Agent's name, not the Connection's UI label.
                display_name=agent.name,
            )
        except NotImplementedError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{plugin.display_name} does not provide an installable app package",
            ) from exc
        except (ValidationError, ValueError, PermissionError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_problem(exc, plugin)) from exc

    def _release_held_web_chat(
        self, agent: Agent, connection: CommunicationConnection, data: CommunicationConnectionUpdate
    ) -> CommunicationConnectionRead:
        """The built-in Web Chat Connection is Agent Barn's: the only change it takes is being
        enabled again after a Tier Hold switched it off, once the Tier covers Web Chat again."""
        if connection.suspended_at is None or data.model_fields_set != {"revision", "enabled"} or not data.enabled:
            self._reject_web_chat_mutation(connection.platform_key)
        connection.enabled = True
        connection.resume()
        # Nothing reports Web Chat's status; it is connected whenever it is enabled.
        connection.observed_status = ConnectionObservedStatus.CONNECTED
        try:
            return self._read(
                self.repository.update(
                    connection,
                    expected_revision=data.revision,
                    check_entitlement=lambda session: self.usage.check(
                        agent.organization_id,
                        UsageAction.CONNECT_CHANNEL,
                        UsageSubject(platform_key=connection.platform_key),
                        session=session,
                    ),
                )
            )
        except CommunicationConnectionConflictError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    @staticmethod
    def _reject_web_chat_mutation(platform_key: str) -> None:
        if platform_key == "web":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The built-in Web Chat connection is managed by Agent Barn",
            )

    def _require_plugin(self, key: str):
        try:
            return self.plugins.require(key)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @staticmethod
    def _require_custom_slack_runtime(agent: Agent, platform_key: str, settings: dict) -> None:
        """Only the Hermes runtime can route its Slack app to a Slack-compatible server.

        The Hermes plugin that does it is configured for the whole process, so a Bot's
        profile cannot carry its own server.
        """
        if platform_key != "slack" or not settings.get("api_url"):
            return
        if agent.agent_type != AgentType.HERMES or agent.parent_agent_id is not None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_CUSTOM_SLACK_UNSUPPORTED)

    @staticmethod
    def _require_allowed_bots_runtime(agent: Agent, platform_key: str, settings: dict) -> None:
        if platform_key != "slack" or (
            not settings.get("allowed_bot_ids") and settings.get("bot_policy", "off") == "off"
        ):
            return
        if agent.agent_type != AgentType.HERMES or agent.parent_agent_id is not None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_ALLOWED_BOTS_UNSUPPORTED)

    def _require_openclaw_mention_rule(
        self,
        agent: Agent,
        context: CurrentUserContext,
        platform_key: str,
        settings: dict,
        enabled: bool,
        replacing: UUID | None = None,
    ) -> None:
        if agent.agent_type != AgentType.OPENCLAW:
            return
        scope = self.authorization.authorization_scope(context, PermissionKey.AGENT_UPDATE)
        connections = [
            (connection.platform_key, connection.settings)
            for connection in self.repository.list_active_for_agent(agent.id, scope)
            if connection.enabled and connection.id != replacing
        ]
        if enabled:
            connections.append((platform_key, settings))
        mention_off = any(key == "discord" and not values.get("require_mention", True) for key, values in connections)
        listening = any(
            values.get("listen_in_channel_ids") or values.get("listen_in_chat_ids") for _, values in connections
        )
        if mention_off and listening:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_OPENCLAW_MENTION_CONFLICT)

    @staticmethod
    def _validate(plugin, settings, credentials, *, organization_id, agent_id):
        try:
            return plugin.validate_configuration(
                settings,
                credentials,
                organization_id=organization_id,
                agent_id=agent_id,
            )
        except (ValidationError, ValueError, PermissionError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_problem(exc, plugin)) from exc

    def _encrypt_credentials(self, credentials: dict) -> str:
        return encrypt_token(
            json.dumps(credentials, sort_keys=True, separators=(",", ":")),
            self.config.agent_token_encryption_key,
        )

    def get_teams_app_identity(self, agent_id: UUID, connection_id: UUID) -> TeamsAppIdentity:
        """The app id and tenant of one agent's active, enabled Teams connection.

        SharePoint signs people in on the same Microsoft app as the agent's Teams bot, as a
        public client, so it needs only these two public values; the app's secret stays in
        this domain. No user context: callers authorize before calling.
        """
        credentials = self._teams_app(agent_id, connection_id)
        return TeamsAppIdentity(app_id=credentials["app_id"], tenant_id=credentials["tenant_id"])

    def get_teams_app_credentials(self, agent_id: UUID, connection_id: UUID) -> TeamsAppCredentials:
        """Decrypted app credentials of one agent's active, enabled Teams connection.

        A deliberate, narrow exception to connection credentials staying inside this domain:
        SharePoint's selected-sites mode mints app-only tokens with the same Microsoft app as
        the agent's Teams bot. Teams only, one agent, three fields — never a generic "decrypt
        any connection".

        No user context: callers authorize before calling (the pod token endpoint through the
        agent's ingest key). The result must stay server-side — never returned from a route,
        never put in a pod, where the secret would let an agent act as its bot outside the
        connection's channel and direct-message policies.
        """
        credentials = self._teams_app(agent_id, connection_id)
        return TeamsAppCredentials(
            app_id=credentials["app_id"],
            tenant_id=credentials["tenant_id"],
            app_password=credentials["app_password"],
        )

    def _teams_app(self, agent_id: UUID, connection_id: UUID) -> dict:
        connection = self.repository.get_active(connection_id)
        if connection is None or connection.agent_id != agent_id or connection.platform_key != "teams":
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Microsoft Teams connection not found for this agent.",
            )
        if not connection.enabled:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The Microsoft Teams connection is turned off. Turn it on to use SharePoint.",
            )
        plugin = self._require_plugin(connection.platform_key)
        return self._decrypt_credentials(plugin, connection.credentials_encrypted)

    def _replaced_credentials(self, plugin, ciphertext: str, submitted: dict | None) -> dict:
        """The stored credentials with the submitted fields replaced; a blank field keeps its stored value."""
        supplied = {key: value for key, value in (submitted or {}).items() if value not in ("", None)}
        try:
            stored = self._decrypt_credentials(plugin, ciphertext)
        except HTTPException:
            # Credentials that can no longer be read can still be replaced as a whole.
            required = {name for name, field in plugin.credentials_model.model_fields.items() if field.is_required()}
            if not required <= supplied.keys():
                raise
            return supplied
        return stored | supplied

    def _decrypt_credentials(self, plugin, ciphertext: str) -> dict:
        try:
            raw = json.loads(decrypt_token(ciphertext, self.config.agent_token_encryption_key))
            return plugin.validate_stored_credentials(raw)
        except (InvalidToken, ValueError, TypeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Stored Communication Connection credentials are invalid",
            ) from exc

    def _read(
        self,
        connection: CommunicationConnection,
        addresses: dict[UUID, str] | None = None,
    ) -> CommunicationConnectionRead:
        plugin = self.plugins.require(connection.platform_key)
        addressed_by_mailbox = PlatformCapability.MANAGED_ADDRESS in plugin.capabilities
        webhook_url = None
        if (
            PlatformCapability.WEBHOOK_INGRESS in plugin.capabilities
            and not addressed_by_mailbox
            and self.config.api_external_url
        ):
            webhook_url = f"{self.config.api_external_url.rstrip('/')}/communications/v1/webhooks/{connection.id}"
        managed_address = None
        if addressed_by_mailbox:
            if addresses is None:
                addresses = self.addresses.addresses_for([connection.id])
            managed_address = addresses.get(connection.id)
        read = CommunicationConnectionRead.model_validate(connection)
        safe_details = CommunicationOperationalRepository.safe_error_details(connection.last_error_details)
        return read.model_copy(
            update={
                "transport": platform_transport(connection.platform_key),
                "recovery_actions": self._recovery_actions(connection),
                "last_error_code": CommunicationOperationalRepository.safe_error_code(read.last_error_code),
                "last_error_message": CommunicationOperationalRepository.safe_error_summary(
                    read.last_error_message,
                    details=safe_details,
                ),
                "last_error_details": safe_details,
                "webhook_url": webhook_url,
                "managed_address": managed_address,
            }
        )

    def _recovery_actions(self, connection: CommunicationConnection) -> list[Literal["reconnect", "retry_delivery"]]:
        if connection.platform_key in NATIVE_PLATFORM_KEYS:
            return []
        return ["retry_delivery"]

    def _require_recovery_action(
        self, connection: CommunicationConnection, action: Literal["reconnect", "retry_delivery"]
    ) -> None:
        if action in self._recovery_actions(connection):
            return
        self._raise_recovery_conflict(connection)

    def _raise_recovery_conflict(self, connection: CommunicationConnection) -> NoReturn:
        detail = (
            "This Connection uses native transport; restart the Agent to recover it"
            if connection.platform_key in NATIVE_PLATFORM_KEYS
            else "This Connection has no gateway provider session to reconnect"
        )
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)

    @staticmethod
    def _raise_not_found(connection_id: UUID) -> NoReturn:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Communication Connection {connection_id} not found",
        )

    @staticmethod
    def _as_utc(value: datetime) -> datetime:
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    @staticmethod
    def _validate_window(window_start: datetime | None, window_end: datetime | None) -> None:
        if window_start is not None and window_end is not None and window_start > window_end:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Diagnostics window is invalid")
        if (
            window_start is not None
            and window_end is not None
            and window_end - window_start > timedelta(days=MAX_DIAGNOSTICS_WINDOW_DAYS)
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Diagnostics window cannot exceed {MAX_DIAGNOSTICS_WINDOW_DAYS} days",
            )
