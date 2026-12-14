from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException
from injector import inject, singleton
from sqlalchemy.exc import IntegrityError

from api.core.config import Config
from api.domains.agents.authorization import AgentAuthorization
from api.domains.agents.models import Agent, AgentStatus
from api.domains.agents.repository import AgentRepository
from api.domains.agents.service import AgentService, _refuse_during_managed_update, refuse_during_storage_move
from api.domains.auth.models import CurrentUserContext
from api.domains.custom_api.models import (
    CustomApiConnection,
    CustomApiConnectionApply,
    CustomApiConnectionCreate,
    CustomApiConnectionRead,
    CustomApiConnectionsApply,
    CustomApiConnectionUpdate,
    CustomApiSyncConnection,
    CustomApiSyncRead,
    HeaderRead,
    requires_isolation,
    validate_credentials,
)
from api.domains.custom_api.repository import CustomApiRepository
from api.domains.custom_api.request import (
    OAUTH2_CLIENT_CREDENTIALS,
    RequestRefused,
    TokenExchangeFailed,
    fetch_access_token,
    parse_url,
)
from api.domains.custom_api.runtime import (
    CUSTOM_API_USAGE,
    aai_cli_locations,
    connection_snapshot,
    gateway_secret_name,
    isolated_profile_toml,
)
from api.domains.events import ActorIdentity, resolve_actor_identity
from api.domains.integrations.models import AgentIntegrationRuntime
from api.domains.integrations.repository import IntegrationRepository
from api.domains.rbac.catalog import PermissionKey
from api.domains.usage.guard import UsageAction, UsageGuard
from api.infrastructure.crypto import decrypt_token, encrypt_token


@inject
@singleton
@dataclass
class CustomApiService:
    repository: CustomApiRepository
    authorization: AgentAuthorization
    agents: AgentRepository
    lifecycle: AgentService
    integrations: IntegrationRepository
    config: Config
    usage: UsageGuard

    def _credentials(self, row: CustomApiConnection) -> dict:
        return json.loads(decrypt_token(row.credentials_encrypted, self.config.agent_token_encryption_key))

    def _read(self, row: CustomApiConnection) -> CustomApiConnectionRead:
        config = self._credentials(row)
        runtime = self.integrations.runtime(row.agent_id)
        applied = runtime.bindings.get("custom_api:" + row.slug) if runtime and runtime.state == "ready" else None
        if applied and runtime and (applied.get("binding_id") != str(row.id) or runtime.generation != row.generation):
            applied = None
        return CustomApiConnectionRead(
            id=row.id,
            slug=row.slug,
            name=row.name,
            base_url=row.base_url,
            isolated=row.isolated,
            applied_isolated=applied.get("isolated") if applied else None,
            pending_apply=not applied
            or applied.get("revision") != hashlib.sha256(row.credentials_encrypted.encode()).hexdigest()
            or applied.get("isolated") != row.isolated
            or applied.get("base_url") != row.base_url,
            auth_type=config["auth"]["type"],
            auth_header_name=config["auth"].get("header_name"),
            auth_token_url=config["auth"].get("token_url"),
            auth_scope=config["auth"].get("scope"),
            headers=[
                HeaderRead(name=h["name"], secret=h["secret"], value=None if h["secret"] else h["value"])
                for h in config["headers"]
            ],
        )

    def list_connections(self, agent_id: UUID, context: CurrentUserContext) -> list[CustomApiConnectionRead]:
        agent = self.authorization.require_visible(context, agent_id)
        self.lifecycle._observe_integration_readiness(agent)
        scope = self.authorization.authorization_scope(context, PermissionKey.AGENT_READ)
        return [self._read(row) for row in self.repository.list_in_scope(agent_id, scope)]

    def _find(self, agent_id: UUID, connection_id: UUID, context: CurrentUserContext) -> CustomApiConnection:
        scope = self.authorization.authorization_scope(context, PermissionKey.AGENT_READ)
        row = next((row for row in self.repository.list_in_scope(agent_id, scope) if row.id == connection_id), None)
        if row is None:
            raise HTTPException(404, "Custom API connection not found")
        return row

    def _require_editable(self, agent_id: UUID, context: CurrentUserContext) -> None:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        self.authorization.require_action_for_visible(context, agent, PermissionKey.AGENT_SECRET_MANAGE)
        _refuse_during_managed_update(agent)
        refuse_during_storage_move(agent)
        if agent.status == AgentStatus.RUNNING:
            raise HTTPException(409, "Stop the Agent before editing Custom API connections; start it to apply changes")
        if self.lifecycle.restore_points.has_blocking_operation(agent_id):
            raise HTTPException(409, "An Agent restore operation is in progress")

    def apply_many(
        self, agent_id: UUID, data: CustomApiConnectionsApply, context: CurrentUserContext, *, preflight: bool = False
    ) -> list[CustomApiConnectionRead]:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        self.authorization.require_action(context, agent_id, PermissionKey.AGENT_SECRET_MANAGE)
        if data.creates:
            self.usage.check(agent.organization_id, UsageAction.ADD_INTEGRATION)
        with self.agents.lifecycle_lock(agent_id) as acquired:
            if not acquired:
                raise HTTPException(409, "An Agent lifecycle operation is already in progress")
            changes = self._prepare_changes(agent_id, data, context, verify=not preflight)
            self._apply_changes_locked(agent_id, changes, context, data.restart, preflight=preflight)
            return [] if preflight else self.list_connections(agent_id, context)

    def _prepare_changes(
        self, agent_id: UUID, data: CustomApiConnectionsApply, context: CurrentUserContext, *, verify: bool = True
    ) -> list[tuple[CustomApiConnection, str]]:
        """Prepare without writes; callers authorize and hold the Agent lifecycle lock."""
        scope = self.authorization.authorization_scope(context, PermissionKey.AGENT_READ)
        rows = {row.id: row for row in self.repository.list_in_scope(agent_id, scope)}
        targets = [update.id for update in data.updates] + data.deletes
        if len(targets) != len(set(targets)):
            raise HTTPException(422, "Each connection may only be changed once")
        if any(target not in rows for target in targets):
            raise HTTPException(404, "Custom API connection not found")
        changes: list[tuple[CustomApiConnection, str]] = [(rows.pop(key), "deleted") for key in data.deletes]
        for update in data.updates:
            row = rows[update.id]
            self._prepare_update(row, update.data, verify=verify)
            changes.append((row, "updated"))
        for create in data.creates:
            row = self._new_connection(agent_id, create, verify=verify)
            rows[row.id] = row
            changes.append((row, "created"))
        slugs = [row.slug for row in rows.values()]
        if len(slugs) != len(set(slugs)):
            raise HTTPException(409, "This connection name produces an identifier already in use. Choose another name.")
        return changes

    def _new_connection(
        self, agent_id: UUID, data: CustomApiConnectionCreate, *, verify: bool = True
    ) -> CustomApiConnection:
        config = {"auth": data.auth.model_dump(exclude_none=True), "headers": [h.model_dump() for h in data.headers]}
        self._validate(config, data.base_url, data.isolated, check_credentials=verify)
        return CustomApiConnection(
            agent_id=agent_id,
            slug=data.slug,
            name=data.name,
            base_url=data.base_url,
            isolated=data.isolated,
            credentials_encrypted=encrypt_token(json.dumps(config), self.config.agent_token_encryption_key),
        )

    def create(
        self, agent_id: UUID, data: CustomApiConnectionCreate, context: CurrentUserContext
    ) -> CustomApiConnectionRead:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        self.usage.check(agent.organization_id, UsageAction.ADD_INTEGRATION)
        with self.agents.lifecycle_lock(agent_id) as acquired:
            if not acquired:
                raise HTTPException(409, "An Agent lifecycle operation is already in progress")
            scope = self.authorization.authorization_scope(context, PermissionKey.AGENT_READ)
            if any(row.slug == data.slug for row in self.repository.list_in_scope(agent_id, scope)):
                raise HTTPException(
                    409, "This connection name produces an identifier already in use. Choose another name."
                )
            row = self._new_connection(agent_id, data)
            try:
                self._apply_locked(row, context, "created", data.restart)
                return self._read(row)
            except IntegrityError:
                raise HTTPException(
                    409, "This connection name produces an identifier already in use. Choose another name."
                ) from None

    def update(
        self, agent_id: UUID, connection_id: UUID, data: CustomApiConnectionUpdate, context: CurrentUserContext
    ) -> CustomApiConnectionRead:
        self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        with self.agents.lifecycle_lock(agent_id) as acquired:
            if not acquired:
                raise HTTPException(409, "An Agent lifecycle operation is already in progress")
            self._require_editable(agent_id, context)
            row = self._find(agent_id, connection_id, context)
            self._prepare_update(row, data)
            self._persist(row, context, "updated")
            return self._read(row)

    def _prepare_update(
        self, row: CustomApiConnection, data: CustomApiConnectionUpdate, *, verify: bool = True
    ) -> None:
        config = self._credentials(row)
        previous = config["auth"]
        if data.auth is not None:
            auth = data.auth.model_dump(exclude_none=True)
            # Saved secrets carry over only within the same scheme and the same place they
            # are sent to: a new header name or token URL needs its credentials entered again.
            if auth["type"] == previous["type"] and (
                auth["type"] != "api_key"
                or auth.get("header_name", "").lower() == previous.get("header_name", "").lower()
            ):
                if auth["type"] == OAUTH2_CLIENT_CREDENTIALS:
                    # Only the credentials carry over. The scope is plain configuration that the
                    # editor always sends, so leaving it out clears it.
                    if auth.get("token_url") == previous.get("token_url"):
                        carried = {k: previous[k] for k in ("client_id", "client_secret") if k in previous}
                        auth = {**carried, **auth}
                else:
                    auth = {**previous, **auth}
            config["auth"] = auth
        if data.headers is not None:
            previous_headers = {h["name"].lower(): h for h in config["headers"]}
            headers = []
            for h in data.headers:
                value = h.value
                old = previous_headers.get(h.name.lower())
                if value is None and h.secret and old and old["secret"]:
                    value = old["value"]
                headers.append({"name": h.name, "value": value, "secret": h.secret})
            config["headers"] = headers
        for field in ("name", "base_url", "isolated"):
            if field in data.model_fields_set:
                value = getattr(data, field)
                if value is None:
                    raise HTTPException(422, f"{field} cannot be null")
                setattr(row, field, value)
        # A rename or an isolation change re-checks the shape only; the token request is made
        # when the credentials, the token URL or the scope actually changed.
        self._validate(config, row.base_url, row.isolated, check_credentials=verify and config["auth"] != previous)
        row.credentials_encrypted = encrypt_token(json.dumps(config), self.config.agent_token_encryption_key)
        row.token_hash = None
        row.generation = None

    def delete(self, agent_id: UUID, connection_id: UUID, context: CurrentUserContext, restart: bool = False) -> None:
        self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        with self.agents.lifecycle_lock(agent_id) as acquired:
            if not acquired:
                raise HTTPException(409, "An Agent lifecycle operation is already in progress")
            row = self._find(agent_id, connection_id, context)
            self._apply_locked(row, context, "deleted", restart)

    @staticmethod
    def _validate(config: dict, base_url: str, isolated: bool, *, check_credentials: bool) -> None:
        try:
            parse_url(base_url, base=True)
            validate_credentials(config)
        except RequestRefused, KeyError, TypeError:
            raise HTTPException(422, "Invalid Custom API authentication, headers or base URL") from None
        if not requires_isolation(config):
            return
        if not isolated:
            raise HTTPException(
                422,
                "OAuth2 client credentials require credential isolation; the Agent never receives the client secret",
            )
        if check_credentials:
            # The other schemes are checked only for shape, because any request can carry them.
            # A client-credentials grant is worth one token request at save time: a wrong
            # secret would otherwise surface only as the Agent's first failed call.
            try:
                fetch_access_token(config["auth"])
            except (TokenExchangeFailed, RequestRefused) as exc:
                raise HTTPException(422, f"OAuth2 client credentials could not be verified: {exc}") from None

    def apply(
        self, agent_id: UUID, connection_id: UUID, data: CustomApiConnectionApply, context: CurrentUserContext
    ) -> CustomApiConnectionRead:
        self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        with self.agents.lifecycle_lock(agent_id) as acquired:
            if not acquired:
                raise HTTPException(409, "An Agent lifecycle operation is already in progress")
            row = self._find(agent_id, connection_id, context)
            self._prepare_update(row, data)
            self._apply_locked(row, context, "applied", data.restart)
            return self._read(row)

    def _apply_locked(
        self, row: CustomApiConnection, context: CurrentUserContext, operation: str, restart: bool
    ) -> None:
        self._apply_changes_locked(row.agent_id, [(row, operation)], context, restart)

    def _apply_changes_locked(
        self,
        agent_id: UUID,
        changes: list[tuple[CustomApiConnection, str]],
        context: CurrentUserContext,
        restart: bool,
        *,
        preflight: bool = False,
    ) -> None:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        self.authorization.require_action_for_visible(context, agent, PermissionKey.AGENT_SECRET_MANAGE)
        pod = self.lifecycle.pod_of(agent)
        self.lifecycle.restore_points.reconcile_agent(pod.id)
        _refuse_during_managed_update(pod)
        refuse_during_storage_move(pod)
        if self.lifecycle.restore_points.has_blocking_operation(pod.id):
            raise HTTPException(409, "An Agent restore operation is in progress")
        running = pod.status == AgentStatus.RUNNING
        live = self._live_runtime(agent, pod, changes) if running and not restart else None
        if restart or (running and live is None):
            self.authorization.require_action_for_visible(context, pod, PermissionKey.AGENT_LIFECYCLE_MANAGE)
        if running and not restart and live is None:
            raise HTTPException(409, "Applying to a running Agent requires an explicit restart")
        try:
            self.lifecycle._provision_and_start(
                agent,
                preflight=True,
                custom_api_overrides={row.id: None if operation == "deleted" else row for row, operation in changes},
            )
        except ValueError, TypeError:
            raise HTTPException(400, "Invalid Custom API runtime configuration") from None
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(400, "The resulting Agent configuration could not be prepared") from None
        if preflight or not changes:
            return
        actor = resolve_actor_identity(context, agent.organization_id)
        if live is not None:
            self._apply_to_running(agent.id, live, changes, actor, context.user.full_name or context.user.email)
            return
        if running:
            self.lifecycle._observe_integration_readiness(pod)
            pod = self.lifecycle._stop_agent_unchecked(pod, actor)
        elif pod.status == AgentStatus.ERROR and restart:
            name = f"agent-{pod.id}"
            self.lifecycle.k8s.delete_deployment(name, self.lifecycle.config.k8s_namespace)
            self.lifecycle.k8s.wait_for_termination(name, self.lifecycle.config.k8s_namespace)
            self.lifecycle.credential_gateway.revoke_for_agent(pod.id, pod.organization_id)
        try:
            deliveries = self.repository.mutate_many_with_events(
                changes, actor, context.user.full_name or context.user.email
            )
        except IntegrityError:
            raise HTTPException(409, "A connection identifier is already in use") from None
        self.lifecycle.event_delivery_dispatcher.enqueue_immediate(deliveries)
        if running or restart:
            self.lifecycle._start_agent_unchecked(pod, actor)

    def _live_runtime(
        self, agent: Agent, pod: Agent, changes: list[tuple[CustomApiConnection, str]]
    ) -> AgentIntegrationRuntime | None:
        """The ready runtime these changes can join without a restart, or None.

        Only isolated connections qualify: the gateway reads their credential on every request,
        so the pod needs just a profile and a gateway token, which the Agent installs with its
        sync command. Deletions, isolation changes and Agent Bots still apply on a restart.
        """
        if pod.id != agent.id or not changes:
            return None
        self.lifecycle._observe_integration_readiness(pod)
        runtime = self.integrations.runtime(agent.id)
        if runtime is None or runtime.state != "ready":
            return None
        stored = {row.id: row for row in self.repository.runtime_connections(agent.id)}
        for row, operation in changes:
            if operation == "deleted" or not row.isolated:
                return None
            if row.id in stored:
                applied = runtime.bindings.get("custom_api:" + row.slug, {})
                if (
                    applied.get("binding_id") != str(row.id)
                    or applied.get("isolated") is not True
                    or stored[row.id].generation != runtime.generation
                ):
                    return None
        return runtime

    def _apply_to_running(
        self,
        agent_id: UUID,
        runtime: AgentIntegrationRuntime,
        changes: list[tuple[CustomApiConnection, str]],
        actor: ActorIdentity,
        actor_display: str,
    ) -> None:
        stored = {row.id: row for row in self.repository.runtime_connections(agent_id)}
        bindings = {}
        keep_token: set[UUID] = set()
        for row, _ in changes:
            key = "custom_api:" + row.slug
            previous = stored.get(row.id)
            # The pod keeps its token while only the credential changes; the gateway reads that
            # on every request. A new connection or base URL needs the Agent's sync.
            needs_sync = previous is None or previous.base_url != row.base_url
            row.token_hash = None
            if not needs_sync:
                keep_token.add(row.id)
            row.generation = runtime.generation
            binding = connection_snapshot([row])[key]
            if needs_sync or runtime.bindings.get(key, {}).get("sync"):
                binding["sync"] = True
            bindings[key] = binding
        deliveries = self.repository.apply_to_running(
            agent_id, runtime.generation, changes, bindings, actor, actor_display, keep_token
        )
        if deliveries is None:
            raise HTTPException(409, "The Agent started or stopped meanwhile; nothing was saved. Try again.")
        self.lifecycle.event_delivery_dispatcher.enqueue_immediate(deliveries)

    def sync(self, agent: Agent) -> CustomApiSyncRead:
        """Gateway tokens and profiles for the connections saved since the Agent's pod started.

        Each call issues fresh tokens and retires the previous ones, so it can be repeated after
        the container restarted and lost what an earlier sync installed.
        """
        if agent.parent_agent_id is not None:
            raise HTTPException(409, "Restart this Agent to apply its Custom API connections")
        runtime = self.integrations.runtime(agent.id)
        if agent.status != AgentStatus.RUNNING or runtime is None or runtime.state not in {"provisioned", "ready"}:
            raise HTTPException(409, "This Agent is starting or stopping; try again shortly")
        gateway_url = self.config.credential_gateway_base_url
        connections = []
        token_hashes: dict[UUID, str] = {}
        for row in self.repository.runtime_connections(agent.id):
            applied = runtime.bindings.get("custom_api:" + row.slug, {})
            if not (
                applied.get("sync")
                and applied.get("binding_id") == str(row.id)
                and applied.get("isolated") is True
                and row.isolated
                and row.generation == runtime.generation
            ):
                continue
            token = secrets.token_urlsafe(32)
            token_hashes[row.id] = hashlib.sha256(token.encode()).hexdigest()
            connections.append(
                CustomApiSyncConnection(
                    slug=row.slug,
                    name=row.name,
                    base_url=row.base_url,
                    profile="custom-api-" + row.slug,
                    secret_name=gateway_secret_name(row),
                    token=token,
                    profile_toml=isolated_profile_toml(row, gateway_url),
                )
            )
        if token_hashes and not self.repository.issue_sync_tokens(agent.id, runtime.generation, token_hashes):
            raise HTTPException(409, "This Agent is starting or stopping; try again shortly")
        home, store = aai_cli_locations(agent)
        config_dir = f"{home}/.config/aai-cli"
        return CustomApiSyncRead(
            config_path=f"{config_dir}/config.toml",
            manifest_path=f"{store or config_dir}/custom-api-secrets.list",
            connections=connections,
            usage=CUSTOM_API_USAGE,
        )

    def _persist(self, row: CustomApiConnection, context: CurrentUserContext, operation: str) -> None:
        agent = self.authorization.require_visible(context, row.agent_id)
        deliveries = self.repository.mutate_with_event(
            row,
            resolve_actor_identity(context, agent.organization_id),
            context.user.full_name or context.user.email,
            operation,
        )
        self.lifecycle.event_delivery_dispatcher.enqueue_immediate(deliveries)
