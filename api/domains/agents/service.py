import datetime as dt
import fnmatch
import hashlib
import json
import logging
import secrets
import time
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import wait as wait_for_futures
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, TypedDict
from uuid import UUID

from fastapi import HTTPException, status
from injector import inject, singleton
from kubernetes import client
from kubernetes.client.exceptions import ApiException
from kubernetes.utils import parse_quantity
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session
from urllib3.exceptions import HTTPError

from api.core.config import Config
from api.domains.activity.repository import ActivityRepository
from api.domains.agent_settings.lookup import AgentSettingsLookupService
from api.domains.agent_sizes.lookup import AgentSizeCatalog, AgentSizeLookupService, to_option
from api.domains.agent_sizes.models import AgentSize, size_is_pending, size_resources
from api.domains.agent_storage_sizes.lookup import (
    AgentStorageSizeCatalog,
    AgentStorageSizeLookupService,
)
from api.domains.agent_storage_sizes.lookup import to_option as to_storage_option
from api.domains.agent_storage_sizes.models import GIB, AgentStorageSize, storage_quantity
from api.domains.agents.aai_cli_artifacts import (
    build_local_tools_policy_md,
    build_tool_context_md,
)
from api.domains.agents.aai_cli_skills import build_skills_manifest
from api.domains.agents.authorization import AgentAuthorization
from api.domains.agents.browser import (
    BROWSER_MIN_MEMORY_LIMIT_BYTES,
    BROWSER_MIN_STORAGE_BYTES,
    browser_applies,
    browser_is_pending,
    size_holds_browser,
    storage_holds_browser,
)
from api.domains.agents.builders import (
    HERMES_BROWSER_ENV,
    HERMES_DEFAULT_MAX_TURNS,
    HERMES_WORKSPACE_DIR,
    OPENCLAW_BOOTSTRAP_MAX_CHARS,
    OPENCLAW_WORKSPACE_DIR,
    agentbarn_telegram_channel,
    agentbarn_telegram_channel_env,
    agentbarn_telegram_env,
    bot_gateway_config,
    bot_passthrough_names,
    build_config_map,
    build_deployment,
    build_hermes_config_map,
    build_hermes_deployment,
    build_hermes_gateway_config,
    build_openclaw_gateway_config,
    build_pvc,
    build_secret_hermes_runtime,
    build_secret_runtime,
    build_service,
    container_resources,
    native_channel_env,
    native_discord_channel,
    native_discord_env,
    native_slack_bot_access,
    native_slack_channel,
    native_slack_env,
    native_telegram_channel,
    native_telegram_env,
    native_whatsapp_channel,
    native_whatsapp_env,
    runtime_teams_channel,
    runtime_teams_env,
    slack_bot_policy,
    with_passthrough_placeholders,
)
from api.domains.agents.builders.openclaw import (
    OpenClawBot,
    declare_image_input,
    multi_agent_gateway_config,
    multi_agent_runtime_env,
)
from api.domains.agents.error_messages import BOT_STARTUP_MESSAGE, friendly_pod_reason
from api.domains.agents.exceptions import (
    STORAGE_MOVING_DETAIL,
    AgentLimitReached,
    AgentProvisioningPrecondition,
    AgentQuarantined,
    AgentSuspended,
    ModelUnavailable,
    StorageMoveRequired,
    refuse_during_storage_move,
    refuse_on_bot,
)
from api.domains.agents.key_models import AgentKeyModelService
from api.domains.agents.limits import MAX_BOT_LIMIT
from api.domains.agents.listen_in_tools import listen_in_tools_pending, running_listen_in_tools
from api.domains.agents.llm_budget import AgentLlmBudgetService
from api.domains.agents.models import (
    PROVIDER_DISPLAY_NAMES,
    Agent,
    AgentAssignedSkillRead,
    AgentConfigurationRead,
    AgentConfigurationVersionRead,
    AgentCreate,
    AgentCreatorRead,
    AgentDefinition,
    AgentFilter,
    AgentHealthItemRead,
    AgentHealthRead,
    AgentJobProfile,
    AgentLogHistoryRead,
    AgentLogSnapshot,
    AgentLogsRead,
    AgentManagedUpdateRead,
    AgentModelSource,
    AgentNameSuggestionRead,
    AgentOverrideAuthorRead,
    AgentOverrideEdit,
    AgentOverrideEditRead,
    AgentProvisioningErrorRead,
    AgentRead,
    AgentRestorePoint,
    AgentRuntimeDiagnosticsRead,
    AgentSecret,
    AgentSecretCreate,
    AgentSecretRead,
    AgentSkill,
    AgentsMdOverLimitRead,
    AgentStatus,
    AgentStorageMoveRead,
    AgentSummaryRead,
    AgentTemplateOverrideDraft,
    AgentTemplateOverrideDraftRead,
    AgentTemplateOverrideDraftUpdate,
    AgentTemplateOverridePublish,
    AgentTemplateOverrideRequiredSkillRead,
    AgentTemplateOverrideSkillGroup,
    AgentTemplateOverrideSourceType,
    AgentTemplateOverrideVersion,
    AgentTemplateOverrideVersionRead,
    AgentTemplatePinType,
    AgentTemplateSelection,
    AgentType,
    AgentUpdate,
    BotCreate,
    CommandApprovalMode,
    FirecrawlContent,
    GmailContent,
    GoogleWorkspaceContent,
    ManagedUpdateOutcome,
    RestartReason,
    RestorePointStatus,
    SecretProvider,
    SharePointContent,
    SkillVersionPin,
    content_validation_problems,
    decrypt_content,
    encrypt_content,
    managed_update_in_flight,
    pod_agent_id,
    storage_move_read,
    storage_move_unfinished,
    validate_content,
)
from api.domains.agents.naming import choose_first_name
from api.domains.agents.override_repository import (
    AgentOverrideConcurrencyError,
    AgentOverrideRepository,
    AgentOverrideSnapshot,
)
from api.domains.agents.provisioning_errors import (
    AgentProvisioningErrorCategory,
    NormalizedAgentProvisioningError,
    model_unavailable_failure,
    normalize_agent_provisioning_error,
    persisted_provisioning_error,
    runtime_crashed_failure,
    update_failed_failure,
)
from api.domains.agents.repository import (
    AgentRepository,
    AgentSizeSetByPlatform,
    AgentSizeTooSmallForBrowser,
    AgentSizeUnavailable,
    AgentStorageSizeSetByPlatform,
    AgentStorageSizeTooSmall,
    AgentStorageSizeUnavailable,
    AgentStorageTooSmallForBrowser,
)
from api.domains.agents.runtime_policy import build_platform_policy_md
from api.domains.agents.runtime_versions import pending_changes
from api.domains.agents.runtime_versions import snapshot as runtime_snapshot
from api.domains.agents.selection import (
    SelectionValidator,
    ensure_max_turns_supported,
    ensure_verbose_mode_supported,
    is_model_allowed,
    pool_name,
    require_pool,
)
from api.domains.agents.sharepoint_service import SITES_STILL_GRANTED
from api.domains.agents.storage_capacity import move_limit_bytes
from api.domains.artifacts.buckets import ArtifactBucketRepository
from api.domains.artifacts.credentials import runtime_token as artifact_runtime_token
from api.domains.auth.models import CurrentUserContext
from api.domains.communications.agentbarn_telegram_service import AgentBarnTelegramService
from api.domains.communications.models import ConversationLocation, OutboundTargetRequest
from api.domains.communications.plugins.agentbarn_telegram import (
    AgentBarnTelegramRuntime,
    runtime_api_token,
    runtime_webhook_secret,
)
from api.domains.communications.plugins.registry import PlatformPluginRegistry
from api.domains.communications.repository import CommunicationConnectionRepository
from api.domains.communications.transport import NATIVE_PLATFORM_KEYS
from api.domains.conversations.repository import ConversationRepository
from api.domains.credential_gateway.models import gateway_token_env_var
from api.domains.credential_gateway.service import CredentialGatewayService
from api.domains.custom_api.models import CustomApiConnection
from api.domains.custom_api.repository import CustomApiRepository
from api.domains.custom_api.runtime import (
    SYNC_TOOL,
    aai_cli_locations,
    connect_policy_md,
    connection_snapshot,
    materialize_custom_api,
)
from api.domains.egress.authority import EgressAuthority
from api.domains.egress.models import NetworkAccessMode
from api.domains.egress.pod_settings import PROXY_ENVIRONMENT_NAMES, proxy_environment
from api.domains.events import ActorIdentity, ActorIdentityType, EventDeliveryDispatcher, resolve_actor_identity
from api.domains.events.catalog import (
    AGENT_SECRET_ADDED,
    AGENT_SECRET_UPDATED,
    AGENT_STARTED,
    AGENT_STOPPED,
)
from api.domains.integrations.isolation import default_isolation, isolation_read, legacy_isolation
from api.domains.integrations.models import AgentIntegrationRuntime
from api.domains.integrations.repository import IntegrationRepository
from api.domains.integrations.runtime import (
    RuntimeBinding,
    RuntimeContext,
    materialize_integrations,
    select_egress_mode,
)
from api.domains.llm_providers.access import NO_LLM_PROVIDER
from api.domains.llm_providers.lookup import LlmProviderAccessLookup
from api.domains.llm_providers.model_images import ModelImageLookup
from api.domains.llm_providers.models import OPENROUTER_SLUG
from api.domains.mcp_servers import runtime as mcp_runtime
from api.domains.mcp_servers.repository import McpServerRepository
from api.domains.onboarding.settings_service import TrialSettingsService
from api.domains.organizations.lookup import OrganizationLookupService
from api.domains.organizations.settings_service import OrganizationSettingsService
from api.domains.rbac.catalog import PermissionKey
from api.domains.rbac.policy import AuthorizationScope
from api.domains.restore_points.constants import RESTORE_POINT_POD_TERMINATION_POLL_SECONDS
from api.domains.restore_points.models import AgentRestorePointCreate, AgentRestorePointRestore, ContentMeasurement
from api.domains.restore_points.service import (
    MANAGED_UPDATE_IN_FLIGHT_DETAIL,
    STILL_SHUTTING_DOWN_DETAIL,
    RestorePointService,
)
from api.domains.shared_credentials.models import SharedCredential
from api.domains.shared_credentials.repository import SharedCredentialRepository
from api.domains.skills.models import PinnedSkill, Skill, SkillVersion, derive_tools_pointer
from api.domains.skills.repository import SkillRepository
from api.domains.template_checks.models import TemplateCheckSource
from api.domains.template_checks.service import TemplateCheckService
from api.domains.templates.models import AgentTemplate, PlatformTemplate, TemplateRead
from api.domains.templates.renderer import render_template
from api.domains.templates.repository import TemplateRepository
from api.domains.templates.requirements import effective_required_ids, split_requirements
from api.domains.usage.guard import TemplateChoice, UsageAction, UsageGuard, UsageSubject
from api.domains.users.models import User
from api.infrastructure.crypto import decrypt_token, encrypt_token
from api.infrastructure.integration_validators import (
    PROVIDER_VALIDATORS,
    format_validation_result,
)
from api.infrastructure.integration_validators.atlassian_utils import (
    with_atlassian_cloud_id,
)
from api.infrastructure.kubernetes.client import CRASH_LOOPS, KubernetesClient
from api.infrastructure.litellm.client import LiteLLMClient, LiteLLMError
from api.infrastructure.openrouter.client import OpenRouterClient
from api.infrastructure.shared.models import PaginatedItems, Pagination

if TYPE_CHECKING:
    from api.domains.custom_api.service import CustomApiService


logger = logging.getLogger(__name__)

# Who quarantines an Agent: the scheduled unusual activity checks, not a person.
ANOMALY_CHECKS_ACTOR = ActorIdentity(type=ActorIdentityType.SYSTEM, id="anomaly-checks")

# Port of the in-pod LLM proxy. Shared by the URL the runtime dials and the
# LLM_PROXY_PORT the healthz servers listen on — see the runtime scripts.
AGENT_LLM_PROXY_PORT = 8090
OPENROUTER_POOL_PREFIX = f"{OPENROUTER_SLUG}/"

_CREDENTIAL_FIELDS = frozenset(
    {
        "secrets",
        "shared_credentials",
        "removed_secret_providers",
    }
)


_MAX_LOG_SNAPSHOT_BYTES = 1_048_576  # 1 MB

# The health of a list of Agents asks each ready pod's healthz at once, on threads of its
# own rather than the request pool. Past the deadline a pod that has not answered counts as
# unreachable, so one stuck pod cannot hold the whole list (its call still ends on its own
# timeout).
_HEALTHZ_FETCHES = ThreadPoolExecutor(max_workers=16, thread_name_prefix="agent-healthz")
_HEALTHZ_BATCH_DEADLINE_SECONDS = 8

# Google-backed providers whose credential may omit its OAuth client, in which case the
# server-owned client is filled in at agent start and before live validation.
_GOOGLE_OAUTH_PROVIDERS = (SecretProvider.GOOGLE_WORKSPACE, SecretProvider.GMAIL)

RESTORE_POINT_IN_FLIGHT_DETAIL = (
    "A restore point capture or restore is still running for this Agent. Wait for it to finish."
)

OVERRIDE_DRAFT_EXISTS_DETAIL = "This Agent already has an Override Draft; pass its updated_at as draft_updated_at"
CONFIRM_NAME_MISMATCH_DETAIL = "confirm_name does not match the Agent's name"
OVERRIDE_DRAFT_GONE_DETAIL = (
    "The Override Draft was published or discarded after you read it; read the configuration again"
)

MANAGED_UPDATE_BACKUP_LABEL = "Automatic backup before managed update"
SKIP_BACKUP_NOT_OFFERED_DETAIL = "Updating without a backup is only possible right after an update's backup failed."
# How long a managed update waits for the stopped pod to let go of the volume.
# Capture and restore wait only the pod's default 30s grace period themselves.
MANAGED_UPDATE_VOLUME_RELEASE_TIMEOUT_SECONDS = 120

_PROVISIONING_FAILURE_STATUS: dict[AgentProvisioningErrorCategory, int] = {
    AgentProvisioningErrorCategory.QUOTA_EXHAUSTED: status.HTTP_503_SERVICE_UNAVAILABLE,
    AgentProvisioningErrorCategory.CLUSTER_PERMISSION_DENIED: status.HTTP_503_SERVICE_UNAVAILABLE,
    AgentProvisioningErrorCategory.CLUSTER_UNAVAILABLE: status.HTTP_503_SERVICE_UNAVAILABLE,
    AgentProvisioningErrorCategory.MODEL_UNAVAILABLE: status.HTTP_400_BAD_REQUEST,
    AgentProvisioningErrorCategory.RESOURCE_REJECTED: status.HTTP_500_INTERNAL_SERVER_ERROR,
    AgentProvisioningErrorCategory.UNKNOWN: status.HTTP_500_INTERNAL_SERVER_ERROR,
}


def record_stop(agent: Agent, failure: NormalizedAgentProvisioningError | None) -> None:
    """Mark a stopped Agent STOPPED, or ERROR with `failure`, with nothing running."""
    agent.running_model = ""
    agent.running_resources = None
    agent.running_browser = None
    agent.running_listen_in_tools = None
    agent.running_agents_md_chars = None
    agent.running_runtime_image = None
    agent.running_config_version = None
    agent.running_runtime_manifest = None
    agent.running_config_digest = ""
    if failure is None:
        agent.status = AgentStatus.STOPPED
        return
    _set_failure(agent, failure)


def _set_failure(agent: Agent, failure: NormalizedAgentProvisioningError) -> None:
    agent.status = AgentStatus.ERROR
    agent.last_error = failure.display_message
    agent.last_error_code = failure.code
    agent.last_error_detail = failure.detail


def _provisioning_error_dto(normalized: NormalizedAgentProvisioningError) -> AgentProvisioningErrorRead:
    return AgentProvisioningErrorRead(
        code=normalized.code,
        category=normalized.category,
        summary=normalized.summary,
        detail=normalized.detail,
    )


class _ModelFields(TypedDict):
    model_source: AgentModelSource
    effective_model: str
    running_model: str
    pending_model: str


class _BrowserFields(TypedDict):
    browser_enabled: bool
    pending_browser: bool
    browser_size_too_small: bool
    browser_storage_too_small: bool


def _browser_fields(agent: Agent, size: AgentSize, storage_size: AgentStorageSize) -> _BrowserFields:
    """The Browser setting as `AgentRead` reports it, against the size the Agent starts on
    and the storage size it gets."""
    if agent.parent_agent_id is not None:
        return {
            "browser_enabled": False,
            "pending_browser": False,
            "browser_size_too_small": False,
            "browser_storage_too_small": False,
        }
    return {
        "browser_enabled": agent.browser_enabled,
        "pending_browser": browser_is_pending(
            agent.running_browser,
            browser_applies(agent.agent_type, agent.browser_enabled, size, storage_size),
        ),
        "browser_size_too_small": agent.browser_enabled and not size_holds_browser(size),
        "browser_storage_too_small": agent.browser_enabled
        and not storage_holds_browser(agent.agent_type, storage_size),
    }


class _ListenInToolsFields(TypedDict):
    listen_in_allowed_tools: list[str] | None
    pending_listen_in_tools: bool


def _listen_in_tools_fields(agent: Agent) -> _ListenInToolsFields:
    """The listen-in tools as `AgentRead` reports them. A Bot has no setting of its own and its
    listen-in turns use all of its tools."""
    if agent.parent_agent_id is not None:
        return {"listen_in_allowed_tools": None, "pending_listen_in_tools": False}
    return {
        "listen_in_allowed_tools": agent.listen_in_allowed_tools,
        "pending_listen_in_tools": listen_in_tools_pending(
            agent.running_listen_in_tools, agent.listen_in_allowed_tools
        ),
    }


def _model_fields(agent: Agent, effective_default_model: str) -> _ModelFields:
    """The model an Agent would start on and runs on, as `AgentRead` and `AgentSummaryRead`
    both report it."""
    resolved_model = agent.model or effective_default_model
    return {
        "model_source": "override" if agent.model else "default",
        "effective_model": resolved_model,
        "running_model": agent.running_model,
        # A running pod that started on something else is the only case a surface
        # must not report the resolved value as current.
        "pending_model": (resolved_model if agent.running_model and agent.running_model != resolved_model else ""),
    }


def _latest(*times: dt.datetime | None) -> dt.datetime | None:
    return max((t for t in times if t is not None), default=None)


def _stored_provisioning_error(agent: Agent) -> NormalizedAgentProvisioningError | None:
    return persisted_provisioning_error(
        code=agent.last_error_code,
        detail=agent.last_error_detail,
        legacy_message=agent.last_error,
    )


def _provisioning_error_read(agent: Agent) -> AgentProvisioningErrorRead | None:
    normalized = _stored_provisioning_error(agent)
    return _provisioning_error_dto(normalized) if normalized is not None else None


def _agents_md_over_limit(agent: Agent) -> AgentsMdOverLimitRead | None:
    chars = agent.running_agents_md_chars
    if (
        agent.status != AgentStatus.RUNNING
        or agent.agent_type != AgentType.OPENCLAW
        or chars is None
        or chars <= OPENCLAW_BOOTSTRAP_MAX_CHARS
    ):
        return None
    return AgentsMdOverLimitRead(characters=chars, limit=OPENCLAW_BOOTSTRAP_MAX_CHARS)


def _manual_mixing_refused() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="Manual approval must be on for a Parent Agent and all its Bots, or none of them",
    )


def _refuse_openclaw_bot_firecrawl(agent_type: AgentType, providers: Collection[str]) -> None:
    if agent_type == AgentType.OPENCLAW and SecretProvider.FIRECRAWL in providers:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A Bot on OpenClaw uses its Parent Agent's Firecrawl setup and cannot have its own Firecrawl credential",
        )


def _refuse_during_managed_update(agent: Agent) -> None:
    if managed_update_in_flight(agent):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=MANAGED_UPDATE_IN_FLIGHT_DETAIL)


class _AgentDeletedDuringStart(Exception):
    """The start's save found no live row: the Agent was deleted while it was starting."""


def _size_unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="That size isn't available to your organization.",
    )


def _size_set_by_platform() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="A platform administrator set this agent's size, so it can't be changed here.",
    )


_BROWSER_MEMORY_GIB = BROWSER_MIN_MEMORY_LIMIT_BYTES // 1024**3


def _browser_needs_memory(size_name: str, bigger: AgentSize | None, *, set_by_platform: bool) -> HTTPException:
    """Turning Browser on for an Agent on a size without the memory a browser needs."""
    if set_by_platform:
        then = "A platform administrator set this agent's size; ask them for a bigger one."
    elif bigger is not None:
        then = f"Choose {bigger.name} or bigger for this agent first."
    else:
        then = "None of the sizes your organization can choose has enough; ask a platform administrator."
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=f"Browser needs a size with at least {_BROWSER_MEMORY_GIB} GiB of memory, and {size_name} has less. {then}",
    )


def _size_too_small_for_browser(size_name: str) -> HTTPException:
    """Choosing a size without the memory a browser needs for an Agent with Browser on."""
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=(
            f"This agent has Browser on, which needs at least {_BROWSER_MEMORY_GIB} GiB of memory, "
            f"and {size_name} has less. Turn Browser off first."
        ),
    )


_BROWSER_STORAGE_GIB = BROWSER_MIN_STORAGE_BYTES // 1024**3


def _browser_needs_storage(
    storage_size_name: str, bigger: AgentStorageSize | None, *, set_by_platform: bool
) -> HTTPException:
    """Turning Browser on for an Agent on a storage size without the room a browser takes."""
    if set_by_platform:
        then = "A platform administrator set this agent's storage; ask them for a bigger one."
    elif bigger is not None:
        then = f"Choose {bigger.name} or bigger for this agent's storage first."
    else:
        then = "None of the storage sizes your organization can choose has enough; ask a platform administrator."
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=(
            f"Browser needs a storage size of at least {_BROWSER_STORAGE_GIB} GiB, "
            f"and {storage_size_name} has less. {then}"
        ),
    )


def _storage_too_small_for_browser(storage_size_name: str) -> HTTPException:
    """Choosing a storage size without the room a browser takes for an Agent with Browser on."""
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=(
            f"This agent has Browser on, which needs a storage size of at least {_BROWSER_STORAGE_GIB} GiB, "
            f"and {storage_size_name} has less. Turn Browser off first."
        ),
    )


NO_INTERRUPTED_STORAGE_MOVE_DETAIL = "This agent has no interrupted storage move to finish."

# Hands a claimed storage move to whatever runs it: `StorageMoveService.run`, scheduled as a
# background task by the route, since that service is built on this one.
ScheduleStorageMove = Callable[[UUID, ActorIdentity, str], None]

# How long a storage move waits for the Agent's old volume to be deleted. The volume is only
# deleted once no pod mounts it, so this covers the storage driver's own cleanup.
STORAGE_MOVE_VOLUME_DELETE_TIMEOUT_SECONDS = 300


def _storage_quantity_of(storage_bytes: int) -> str:
    """A byte count as a claim requests it: whole gibibytes as "20Gi", anything else exact."""
    return f"{storage_bytes // GIB}Gi" if storage_bytes % GIB == 0 else str(storage_bytes)


def _requested_storage_bytes(claim: object) -> int | None:
    """What a volume claim asks for, in bytes, or None when it says nothing readable."""
    spec = getattr(claim, "spec", None)
    resources = getattr(spec, "resources", None)
    requests = getattr(resources, "requests", None)
    quantity = requests.get("storage") if isinstance(requests, dict) else None
    if not isinstance(quantity, str):
        return None
    try:
        return int(parse_quantity(quantity))
    except ValueError:
        return None


def _storage_size_unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="That storage size isn't available to your organization.",
    )


def _storage_size_set_by_platform() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="A platform administrator set this agent's storage, so it can't be changed here.",
    )


def _managed_update_failure_text(exc: Exception) -> str:
    """Why a managed update's backup step failed, in words safe to show anyone.

    An HTTPException carries our own copy (cluster text is already sanitized by
    then). Anything else may quote the cluster, so it stays in the logs.
    """
    if isinstance(exc, HTTPException) and isinstance(exc.detail, str):
        return exc.detail
    return "The backup step failed unexpectedly. The API logs have the details."


@dataclass(frozen=True)
class _AssembledAgent:
    previous_status: str
    service: client.V1Service
    secret: client.V1Secret
    config_map: client.V1ConfigMap
    deployment: client.V1Deployment
    runtime: AgentIntegrationRuntime | None
    size: AgentSize
    effective_model: str
    ingest_key: str
    communication_key: str
    memory_key: str | None
    env_names: frozenset[str]
    tool_env_names: frozenset[str]
    overlay: dict | None = None
    # The start gives the pod a browser (see browser.py).
    browser: bool = False
    # The tools its listen-in turns may use; None for all (see listen_in_tools.py).
    listen_in_allowed_tools: list[str] | None = None


@dataclass(frozen=True)
class _PreviousRuntime:
    """The image an Agent's pod ran before a managed update stopped it."""

    # What a rollback starts: the pod's image, else the Agent's pin, else the platform pin.
    image: str
    # The same without the platform pin, which may already name the new version. Empty
    # when neither the pod nor the pin said which image the Agent ran.
    known_image: str


@dataclass(frozen=True)
class _NativeConnectionConfiguration:
    settings: dict[str, Any]
    credentials: dict[str, Any]


def _enrich_atlassian_content(content: Any, *, refresh: bool = False) -> Any:
    """Fill in the cloud_id of a scoped Jira/Confluence credential that has none.

    Scoped tokens still use Basic Auth, but must be sent to the API Gateway URL
    (https://api.atlassian.com/ex/jira/<cloud_id>) instead of the site URL directly.
    Best-effort: if the lookup fails, the content is returned without one. ``refresh``
    is for content a client just submitted, whose own cloud_id is never kept.
    """
    enriched, error = with_atlassian_cloud_id(content, refresh=refresh)
    if error:
        logger.warning(f"Failed to fetch Atlassian cloud_id for {content.site_url}: {error}")
    return enriched


def filter_models_by_allowlist(catalog: list[dict], allowlist: list[str]) -> list[dict]:
    """Keeps OpenRouter catalogue entries whose openrouter/<id> matches any entry in the
    allowlist. An empty allowlist blocks everything. Matching is case-insensitive.
    """
    if not allowlist:
        return []
    patterns = [p.strip().lower() for p in allowlist if p.strip()]
    if not patterns:
        return []
    return [
        model
        for model in catalog
        if any(fnmatch.fnmatch(f"{OPENROUTER_POOL_PREFIX}{model['id']}".lower(), pattern) for pattern in patterns)
    ]


@inject
@singleton
@dataclass
class AgentService:
    repository: AgentRepository
    override_repository: AgentOverrideRepository
    authorization: AgentAuthorization
    template_repository: TemplateRepository
    k8s: KubernetesClient
    litellm: LiteLLMClient
    openrouter: OpenRouterClient
    config: Config
    skill_repository: SkillRepository
    shared_credential_repository: SharedCredentialRepository
    event_delivery_dispatcher: EventDeliveryDispatcher
    organization_lookup: OrganizationLookupService
    trial_settings: TrialSettingsService
    organization_settings: OrganizationSettingsService
    restore_points: RestorePointService
    agent_settings_lookup: AgentSettingsLookupService
    credential_gateway: CredentialGatewayService
    custom_api: CustomApiRepository
    mcp_servers: McpServerRepository
    integrations: IntegrationRepository
    agent_budgets: AgentLlmBudgetService
    selection: SelectionValidator
    connection_repository: CommunicationConnectionRepository
    conversation_repository: ConversationRepository
    activity_repository: ActivityRepository
    plugins: PlatformPluginRegistry
    agentbarn_telegram_secrets: AgentBarnTelegramService
    agent_sizes: AgentSizeLookupService
    agent_storage_sizes: AgentStorageSizeLookupService
    artifact_buckets: ArtifactBucketRepository
    usage: UsageGuard
    llm_provider_access: LlmProviderAccessLookup
    model_images: ModelImageLookup
    key_models: AgentKeyModelService
    checks: TemplateCheckService
    egress: EgressAuthority

    def _org_id(self, context: CurrentUserContext) -> UUID:
        return context.require_current_user_organization().organization_id

    @staticmethod
    def _set_pin(agent: Agent, template: AgentTemplate | PlatformTemplate) -> None:
        """Point an agent at a resolved template via the right mutually-exclusive FK."""
        agent.agent_template_override_version_id = None
        if isinstance(template, PlatformTemplate):
            agent.platform_template_id = template.id
            agent.agent_template_id = None
        else:
            agent.agent_template_id = template.id
            agent.platform_template_id = None

    def _check_template_usage(
        self,
        org_id: UUID,
        action: UsageAction,
        template: AgentTemplate | PlatformTemplate,
        agent_type: AgentType,
    ) -> None:
        choice = TemplateChoice(
            key=template.template_key,
            from_platform=isinstance(template, PlatformTemplate),
            agent_type=AgentType(agent_type).value,
        )
        self.usage.check(org_id, action, UsageSubject(template=choice))

    def count_agents_in_error(self) -> int:
        return self.repository.count_agents_in_error()

    def count_agents_for_stats(self, **filters) -> tuple[int, int, int, int]:
        """(total, running, stopped, errored) Agent counts for the stats surfaces (AF-256).
        Authority is enforced at the platform route; passing organization_id
        narrows the same aggregate for a future Organization dashboard."""
        return self.repository.count_agents_for_stats(**filters)

    def agent_inventory(
        self, window_start: dt.datetime, window_end: dt.datetime, **kwargs
    ) -> list[tuple[dt.datetime, int, int]]:
        """(bucket_start, existing, created) Agent inventory (AF-256)."""
        return self.repository.agent_inventory_since(window_start, window_end, **kwargs)

    def _ensure_model_allowed(self, model: str | None, org_id: UUID) -> None:
        self.selection.ensure_model_allowed(model, org_id)

    def _require_pool(self, org_id: UUID, check: Callable[[], None]) -> None:
        require_pool(self.llm_provider_access, org_id, check)

    def _held_default_model(self, session: Session, org_id: UUID) -> str:
        platform_default = self.agent_settings_lookup.hold_platform_default(session)
        return self.agent_settings_lookup.get_default_model(org_id) or platform_default

    def _require_pool_to_start(self, org_id: UUID, check: Callable[[], None]) -> None:
        try:
            self._require_pool(org_id, check)
        except HTTPException as refused:
            raise ModelUnavailable(status_code=refused.status_code, detail=refused.detail) from None

    def _require_size_manage(self, context: CurrentUserContext, org_id: UUID) -> None:
        self.authorization.policy.require(
            context,
            org_id,
            PermissionKey.AGENT_SIZE_MANAGE,
            detail="You don't have permission to choose an agent's size.",
        )

    def _require_browser_manage(self, context: CurrentUserContext, org_id: UUID) -> None:
        self.authorization.policy.require(
            context,
            org_id,
            PermissionKey.AGENT_BROWSER_MANAGE,
            detail="You don't have permission to change an agent's browser.",
        )

    def _require_listen_in_manage(self, context: CurrentUserContext, org_id: UUID) -> None:
        self.authorization.policy.require(
            context,
            org_id,
            PermissionKey.AGENT_LISTEN_IN_MANAGE,
            detail="You don't have permission to change an agent's listen-in tools.",
        )

    def _smallest_size_for_browser(self, org_id: UUID) -> AgentSize | None:
        """The size with the least memory the Organization can choose that holds a browser."""
        fits = sorted(
            (size for size in self.agent_sizes.choosable(org_id) if size_holds_browser(size)),
            key=lambda size: (size.memory_limit_bytes, size.sort_order),
        )
        return fits[0] if fits else None

    def _smallest_storage_size_for_browser(self, org_id: UUID) -> AgentStorageSize | None:
        """The storage size with the least room the Organization can choose that holds a browser."""
        fits = sorted(
            (
                size
                for size in self.agent_storage_sizes.choosable(org_id)
                if size.storage_bytes >= BROWSER_MIN_STORAGE_BYTES
            ),
            key=lambda size: (size.storage_bytes, size.sort_order),
        )
        return fits[0] if fits else None

    def _size_to_store(self, agent_size_id: UUID | None, org_id: UUID) -> UUID | None:
        """The `agent_size_id` to store for a size someone asked for.

        The size must be one the Organization may choose now: the default, or an enabled
        size the platform allowed it. Choosing the default stores None, so the Agent keeps
        following the default wherever it moves.
        """
        if agent_size_id is None:
            return None
        size = next((size for size in self.agent_sizes.choosable(org_id) if size.id == agent_size_id), None)
        if size is None:
            raise _size_unavailable()
        return None if size.is_default else size.id

    def _storage_size_to_store(self, agent_storage_size_id: UUID | None, org_id: UUID) -> UUID | None:
        """The `agent_storage_size_id` to store, by the rules of `_size_to_store`."""
        if agent_storage_size_id is None:
            return None
        size = next(
            (size for size in self.agent_storage_sizes.choosable(org_id) if size.id == agent_storage_size_id), None
        )
        if size is None:
            raise _storage_size_unavailable()
        return None if size.is_default else size.id

    @staticmethod
    def _ensure_verbose_mode_supported(agent_type: AgentType, verbose_mode: bool | None) -> None:
        ensure_verbose_mode_supported(agent_type, verbose_mode)

    @staticmethod
    def _ensure_max_turns_supported(agent_type: AgentType, max_turns: int | None) -> None:
        ensure_max_turns_supported(agent_type, max_turns)

    @staticmethod
    def _build_skill_pointers(skills: list[Skill]) -> str:
        return "".join(derive_tools_pointer(s) for s in skills)

    def _spend_limit_kind(self, organization_id: UUID) -> str:
        limit = self.organization_lookup.get_llm_limit(organization_id)
        on_credit = limit is not None and limit.runs_on_credit
        # Not whether payments are on: that can change while the pod runs, and the pod
        # reads this once, at start. The credit wording holds either way.
        return "credit" if on_credit else "limit"

    def _auto_attached_aai_cli_skills(
        self,
        configured_providers: set[SecretProvider],
        already_assigned_ids: set[UUID],
    ) -> list[Skill]:
        """aai-cli skills whose required providers are all configured.

        Configuring a provider secret implicitly mounts its aai-cli skill (docs +
        tools pointer) at start time, so an agent can use a configured integration
        even when the skill was not explicitly assigned. Skills already explicitly
        assigned are skipped to avoid duplicate mounts.
        """
        if not configured_providers:
            return []
        return [
            skill
            for skill in self.skill_repository.get_aai_cli_skills()
            if skill.id not in already_assigned_ids
            and skill.required_providers
            and all(p in configured_providers for p in skill.required_providers)
        ]

    def _remaining_skills(
        self,
        agent_id: UUID,
        added_skill_ids: list[UUID],
        removed_skill_ids: list[UUID],
    ) -> list[Skill]:
        """Skills the agent would have after applying the given add/remove sets."""
        current_skill_rows = self.repository.get_skills_for_agent(agent_id)
        current_skill_ids = {row.skill_id for row in current_skill_rows}
        remaining_skill_ids = (current_skill_ids - set(removed_skill_ids)) | set(added_skill_ids)
        if not remaining_skill_ids:
            return []
        return self.skill_repository.get_many_by_ids(list(remaining_skill_ids))

    def _resolve_skills(
        self,
        skill_ids: list[UUID],
        secrets_data: list[AgentSecretCreate],
        org_id: UUID,
        extra_providers: set[SecretProvider] | None = None,
    ) -> list[Skill]:
        if not skill_ids:
            return []
        submitted_providers = {item.provider for item in secrets_data}
        if extra_providers:
            submitted_providers |= extra_providers
        accessible = {s.id: s for s in self.skill_repository.find_accessible_for_org(org_id)}
        skills = []
        for skill_id in dict.fromkeys(skill_ids):
            skill = accessible.get(skill_id)
            if skill is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Skill {skill_id} not found",
                )
            missing = [p for p in skill.required_providers if p not in submitted_providers]
            if missing:
                names = ", ".join(p for p in missing)
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(f"Skill '{skill.name}' requires providers not covered by submitted secrets: {names}"),
                )
            skills.append(skill)
        return skills

    def _resolve_skill_pins(
        self,
        added_skill_ids: list[UUID],
        pins: list[SkillVersionPin],
        current_skill_ids: set[UUID],
        removed_skill_ids: list[UUID],
        org_id: UUID,
        agent_id: UUID | None = None,
    ) -> list[SkillVersionPin]:
        return self.selection.resolve_skill_pins(
            added_skill_ids, pins, current_skill_ids, removed_skill_ids, org_id, agent_id
        )

    def _validate_required_skill_versions(
        self,
        required_map: Mapping[UUID, tuple[int, str | None]],
        pinned_versions: Mapping[UUID, int],
    ) -> None:
        self.selection.validate_required_skill_versions(required_map, pinned_versions)

    def _validate_skill_update(
        self,
        agent: Agent,
        data: AgentUpdate,
        org_id: UUID,
    ) -> None:
        """Validate that new skills are accessible and that all remaining skills
        have their required providers covered after the update is applied."""
        if data.skill_ids:
            accessible = {s.id for s in self.skill_repository.find_visible_for_agent(agent.id, org_id)}
            for skill_id in data.skill_ids:
                if skill_id not in accessible:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=f"Skill {skill_id} not found",
                    )

        remaining_skills = self._remaining_skills(agent.id, data.skill_ids, data.removed_skill_ids)
        if not remaining_skills:
            return

        current_secrets = self.repository.get_secrets_for_agent(agent.id)
        current_providers = {s.provider for s in current_secrets}
        upsert_providers = {s.provider for s in data.secrets or []}
        removed_providers = set(data.removed_secret_providers or [])
        shared_attach_providers: set[str] = set()
        if data.shared_credentials:
            shared_creds = self.shared_credential_repository.get_by_ids_and_org(
                [sc.shared_credential_id for sc in data.shared_credentials], org_id
            )
            shared_attach_providers = {c.provider for c in shared_creds}
        remaining_providers = (current_providers - removed_providers) | upsert_providers | shared_attach_providers
        for skill in remaining_skills:
            missing = [p for p in skill.required_providers if p not in remaining_providers]
            if missing:
                names = ", ".join(p for p in missing)
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(f"Skill '{skill.name}' requires providers that would no longer be available: {names}"),
                )

    def _storage_move_read(
        self, agent: Agent, storage_size_catalog: AgentStorageSizeCatalog | None
    ) -> AgentStorageMoveRead | None:
        target = None
        if agent.storage_move_step is not None:
            target = to_storage_option(
                storage_size_catalog.resolve(agent.storage_move_target_size_id)
                if storage_size_catalog is not None
                else self.agent_storage_sizes.resolve(agent.storage_move_target_size_id)
            )
        return storage_move_read(
            step=agent.storage_move_step,
            heartbeat_at=agent.storage_move_heartbeat_at,
            outcome=agent.storage_move_outcome,
            target_storage_size=target,
            restore_point_id=agent.storage_move_restore_point_id,
            failure_reason=agent.storage_move_failure_reason,
        )

    def _build_agent_read(
        self,
        agent: Agent,
        secrets: Sequence[AgentSecret | AgentSecretRead] | None = None,
        skills: list[PinnedSkill] | None = None,
        required_skill_map: Mapping[UUID, str | None | tuple[int, str | None]] | None = None,
        allowed_actions: list[PermissionKey] | None = None,
        template_key: str = "",
        template_version: int = 0,
        template_pin_type: AgentTemplatePinType = AgentTemplatePinType.SHARED,
        override_version: int | None = None,
        latest_versions: Mapping[UUID, SkillVersion] | None = None,
        source_update_skill_ids: set[UUID] | None = None,
        effective_default_model: str = "",
        configured_platform_keys: list[str] | None = None,
        creator: AgentCreatorRead | None = None,
        last_message_at: dt.datetime | None = None,
        last_call_at: dt.datetime | None = None,
        shared_credential_names: Mapping[UUID, str] | None = None,
        size_catalog: AgentSizeCatalog | None = None,
        storage_size_catalog: AgentStorageSizeCatalog | None = None,
        pending_mcp_servers: bool = False,
    ) -> AgentRead:
        shared_ids = [s.shared_credential_id for s in (secrets or []) if s.shared_credential_id is not None]
        credential_names = shared_credential_names if shared_credential_names is not None else {}
        if shared_credential_names is None and shared_ids:
            credential_names = self.shared_credential_repository.get_names_by_ids_and_org(
                shared_ids, agent.organization_id
            )
        secrets_read = []
        for secret in secrets or []:
            read = AgentSecretRead.model_validate(secret)
            if read.isolation is None:
                read.isolation = isolation_read(SecretProvider(read.provider), None)
            if secret.shared_credential_id and secret.shared_credential_id in credential_names:
                read.shared_credential_name = credential_names[secret.shared_credential_id]
            secrets_read.append(read)
        assigned_ids = {pinned.skill.id for pinned in (skills or [])}
        req_ids = effective_required_ids(required_skill_map or {}, assigned_ids)
        skills_read = []
        for pinned in skills or []:
            latest = (
                latest_versions.get(pinned.skill.id)
                if latest_versions is not None
                else self.skill_repository.get_latest_version(pinned.skill.id)
            )
            update_available = (
                (latest is not None and latest.version > pinned.version) or pinned.skill.id in source_update_skill_ids
                if source_update_skill_ids is not None
                else self.skill_repository.has_update_for_pin(pinned.skill.id, pinned.version)
            )
            skills_read.append(
                AgentAssignedSkillRead.model_validate(
                    {
                        **pinned.skill.model_dump(),
                        "version": pinned.version,
                        "required": pinned.skill.id in req_ids,
                        "update_available": update_available,
                        "source_skill_id": latest.source_skill_id if latest else None,
                        "source_skill_version": latest.source_skill_version if latest else None,
                        "scope": (
                            "agent"
                            if pinned.skill.agent_id is not None
                            else "organization"
                            if pinned.skill.organization_id is not None
                            else "platform"
                        ),
                    }
                )
            )
        size = (
            size_catalog.resolve(agent.agent_size_id)
            if size_catalog is not None
            else self.agent_sizes.resolve(agent.agent_size_id)
        )
        storage_size = (
            storage_size_catalog.resolve(agent.agent_storage_size_id)
            if storage_size_catalog is not None
            else self.agent_storage_sizes.resolve(agent.agent_storage_size_id)
        )
        model = _model_fields(agent, effective_default_model)
        browser = _browser_fields(agent, size, storage_size)
        listen_in = _listen_in_tools_fields(agent)
        pending_size = agent.parent_agent_id is None and size_is_pending(agent.running_resources, size)
        reasons: list[RestartReason] = []
        if agent.status == AgentStatus.RUNNING:
            if model["pending_model"]:
                reasons.append("model")
            if pending_size:
                reasons.append("size")
            if browser["pending_browser"]:
                reasons.append("browser")
            if listen_in["pending_listen_in_tools"]:
                reasons.append("listen_in_tools")
            if pending_mcp_servers:
                reasons.append("mcp_servers")
        running_parent = agent.parent_agent_id is None and agent.status == AgentStatus.RUNNING
        manifest = (
            None
            if agent.running_config_digest or agent.running_config_version is not None
            else agent.running_runtime_manifest
        )
        changes = pending_changes(agent.agent_type, manifest) if running_parent else []
        return AgentRead(
            runtime_changes=changes,
            id=agent.id,
            name=agent.name,
            status=agent.status,
            agent_type=agent.agent_type,
            organization_id=agent.organization_id,
            parent_agent_id=agent.parent_agent_id,
            template_key=template_key,
            template_version=template_version,
            template_pin_type=template_pin_type,
            override_version=override_version,
            model=agent.model,
            **model,
            agent_size_id=agent.agent_size_id,
            agent_size=to_option(size),
            pending_size=pending_size,
            agent_size_set_by_platform=agent.agent_size_set_by_platform,
            **browser,
            **listen_in,
            restart_required=bool(reasons),
            restart_reasons=reasons,
            agent_storage_size_id=agent.agent_storage_size_id,
            agent_storage_size=to_storage_option(storage_size),
            agent_storage_size_set_by_platform=agent.agent_storage_size_set_by_platform,
            provisioned_storage_bytes=agent.provisioned_storage_bytes,
            volume_used_bytes=agent.volume_used_bytes,
            volume_available_bytes=agent.volume_available_bytes,
            volume_measured_at=agent.volume_measured_at,
            volume_not_measured=agent.volume_not_measured,
            # Compare with the platform target even when a rollback pin survived a restart.
            update_available=(
                running_parent
                and (manifest is None or bool(changes) or agent.running_runtime_image != self._platform_pin_for(agent))
            ),
            update_in_progress=managed_update_in_flight(agent),
            last_managed_update=(
                AgentManagedUpdateRead(
                    outcome=agent.managed_update_outcome,
                    restore_point_id=agent.managed_update_restore_point_id,
                    failure_reason=agent.managed_update_failure_reason,
                )
                if agent.managed_update_outcome is not None
                else None
            ),
            agents_md_over_limit=_agents_md_over_limit(agent),
            storage_move=self._storage_move_read(agent, storage_size_catalog),
            approval_mode=agent.approval_mode,
            # OpenClaw ignores verbose_mode; report the effective no-op default
            # rather than a stored value.
            verbose_mode=agent.verbose_mode if agent.agent_type == AgentType.HERMES else False,
            # Same for max_turns: only the Hermes builder reads it.
            max_turns=agent.max_turns if agent.agent_type == AgentType.HERMES else None,
            effective_max_turns=(
                agent.max_turns
                if agent.agent_type == AgentType.HERMES and agent.max_turns is not None
                else HERMES_DEFAULT_MAX_TURNS
            ),
            memory_enabled=agent.memory_enabled,
            suspended_at=agent.suspended_at,
            suspension_reason=agent.suspension_reason,
            memory_suspended_at=agent.memory_suspended_at,
            memory_suspension_reason=agent.memory_suspension_reason,
            quarantined_at=agent.quarantined_at,
            last_error=_provisioning_error_read(agent),
            secrets=secrets_read,
            skills=skills_read,
            configured_platform_keys=configured_platform_keys or [],
            native_platform_keys=sorted(NATIVE_PLATFORM_KEYS),
            allowed_actions=allowed_actions or [],
            creator=creator,
            last_message_at=last_message_at,
            last_activity_at=_latest(last_message_at, last_call_at),
            created_at=agent.created_at,
            updated_at=agent.updated_at,
        )

    def pod_of(self, agent: Agent) -> Agent:
        if agent.parent_agent_id is None:
            return agent
        parent = self.repository.get_by_id(agent.parent_agent_id)
        if parent is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Agent {agent.parent_agent_id} not found")
        return parent

    def _observe_integration_readiness(self, agent: Agent, readiness: str | None = None) -> None:
        runtime = self.integrations.runtime(agent.id)
        pod_name = f"agent-{pod_agent_id(agent)}"
        if (
            agent.status == AgentStatus.RUNNING
            and runtime is not None
            and runtime.state in {"provisioned", "ready"}
            and (runtime.state == "provisioned" or bool(runtime.bindings))
        ):
            if readiness is None:
                readiness, _ = self.k8s.get_pod_readiness(pod_name, self.config.k8s_namespace)
            if readiness == "ready" and runtime.state == "provisioned" and runtime.authentication_complete:
                self.integrations.set_state(agent.id, "ready", runtime.generation, expected_state="provisioned")
            elif readiness == "crashed" and runtime.bindings:
                # A stale observation must never delete a replacement generation.
                with self.repository.lifecycle_lock(agent.id) as acquired:
                    if not acquired or self.restore_points.has_blocking_operation(agent.id):
                        return
                    current = self.repository.get_by_id(agent.id)
                    latest = self.integrations.runtime(agent.id)
                    if (
                        current is None
                        or current.status != AgentStatus.RUNNING
                        or managed_update_in_flight(current)
                        or latest is None
                        or latest.generation != runtime.generation
                        or latest.state not in {"provisioned", "ready"}
                    ):
                        return
                    observed, reason = self.k8s.get_pod_readiness(pod_name, self.config.k8s_namespace)
                    if observed != "crashed" or not self.k8s.runtime_has_exited(pod_name, self.config.k8s_namespace):
                        return
                    if (
                        latest.state == "ready"
                        and reason in CRASH_LOOPS
                        and not self._failed_for_good(pod_name, reason)
                    ):
                        return
                    self._record_provisioning_failure(current, runtime_crashed_failure())
                    agent.status = current.status
                    agent.last_error = current.last_error
                    agent.last_error_code = current.last_error_code
                    agent.last_error_detail = current.last_error_detail

    def _get_agent_read(self, agent: Agent, context: CurrentUserContext) -> AgentRead:
        self._observe_integration_readiness(agent)
        read_scope = self.authorization.authorization_scope(context, PermissionKey.AGENT_READ)
        secrets = self.repository.get_secret_summaries_for_agents([agent.id], read_scope).get(agent.id, [])
        if (
            self.config.agent_firecrawl_api_key
            and self.config.agent_firecrawl_base_url
            and not any(s.provider == SecretProvider.FIRECRAWL for s in secrets)
        ):
            desired = self.integrations.policies(agent.id, "platform_default").get(SecretProvider.FIRECRAWL, False)
            metadata = isolation_read(SecretProvider.FIRECRAWL, desired)
            runtime = self.integrations.runtime(agent.id)
            applied = runtime.bindings.get("firecrawl") if runtime else None
            verified = runtime.previous_bindings.get("firecrawl", {}) if runtime else {}
            if runtime and applied and applied.get("source") == "platform_default":
                metadata.generation = runtime.generation
            if verified.get("source") == "platform_default":
                metadata.last_verified = verified.get("isolated")
            if (
                runtime
                and runtime.state == "ready"
                and agent.status == AgentStatus.RUNNING
                and applied
                and applied.get("source") == "platform_default"
            ):
                metadata.applied = applied["isolated"]
                metadata.generation = runtime.generation
                metadata.pending = metadata.desired != metadata.applied
            secrets.append(
                AgentSecretRead(
                    provider=SecretProvider.FIRECRAWL,
                    secret_name="Platform Firecrawl",
                    source="platform_default",
                    isolation=metadata,
                )
            )
        skills = [
            PinnedSkill(skill=s, version=row.pinned_version)
            for row, s in self.skill_repository.get_agent_skills_with_details(agent.id)
        ]
        template = self.template_repository.get_pinned_template(agent)
        required_map = self.template_repository.get_required_skill_map_for(template) if template else {}
        allowed_actions = self.authorization.allowed_actions(context, [agent])[agent.id]
        pin_type = (
            AgentTemplatePinType.OVERRIDE
            if isinstance(template, AgentTemplateOverrideVersion)
            else AgentTemplatePinType.SHARED
        )
        template_key = ""
        if isinstance(template, AgentTemplateOverrideVersion):
            template_key = template.source_template_key
        elif template is not None:
            template_key = template.template_key
        configured_platform_keys = self.repository.get_active_communication_platforms_for_agents([agent.id], read_scope)
        creators = self.repository.get_creators_for_agents([agent.id], read_scope)
        activity_scope = self.authorization.authorization_scope(context, PermissionKey.ACTIVITY_READ)
        message_times = self.conversation_repository.latest_message_times_for_agents([agent.id], activity_scope)
        call_times = self.activity_repository.latest_call_times_for_agents([agent.id], activity_scope)
        return self._build_agent_read(
            agent,
            secrets,
            skills,
            required_map,
            allowed_actions,
            effective_default_model=self.agent_settings_lookup.resolve_default_model(agent.organization_id),
            configured_platform_keys=configured_platform_keys.get(agent.id, []),
            creator=creators.get(agent.id),
            last_message_at=message_times.get(agent.id),
            last_call_at=call_times.get(agent.id),
            template_key=template_key,
            template_version=template.version if template else 0,
            pending_mcp_servers=(
                agent.status == AgentStatus.RUNNING
                and agent.id in self.mcp_servers.pending_restart_ids([agent.id], read_scope)
            ),
            template_pin_type=pin_type,
            override_version=template.version if isinstance(template, AgentTemplateOverrideVersion) else None,
        )

    def _release_unowned_litellm_key(
        self,
        agent: Agent,
        error: BaseException,
        *,
        plaintext_key: str | None = None,
    ) -> None:
        """Best-effort cleanup for a LiteLLM key generated during a create_agent
        call that ultimately failed. The key was never attached to a
        successfully created Agent, so it is unowned: delete it outright
        rather than blocking it, since there is no Agent history to preserve
        (contrast with delete_agent, which blocks the key of an Agent that did
        get created). If deletion fails, block the key as a safety fallback so
        it can no longer be used even though it wasn't removed from LiteLLM.
        ``plaintext_key`` is supplied when a failure happens after LiteLLM
        returned the key but before its encrypted form was prepared. Never
        raises and never logs the plaintext key.
        """
        if plaintext_key is None:
            if not agent.litellm_key_encrypted:
                return
            try:
                plaintext_key = decrypt_token(agent.litellm_key_encrypted, self.config.agent_token_encryption_key)
            except Exception as cleanup_exc:
                logger.warning(
                    "Failed to release unowned LiteLLM key for agent %s (%s: %s)",
                    agent.id,
                    type(cleanup_exc).__name__,
                    cleanup_exc,
                )
                return

        def safe_message(exc: BaseException) -> str:
            return str(exc).replace(plaintext_key, "[REDACTED]")

        delete_error: BaseException | None = None
        try:
            if self.litellm.delete_key(plaintext_key):
                return
            delete_error = LiteLLMError("delete_key returned False")
        except Exception as cleanup_exc:
            delete_error = cleanup_exc

        assert delete_error is not None
        try:
            self.litellm.block_key(plaintext_key)
        except Exception as block_exc:
            logger.warning(
                "Failed to release unowned LiteLLM key for agent %s after failed create (%s: %s); "
                "deletion failed (%s: %s), blocking also failed (%s: %s)",
                agent.id,
                type(error).__name__,
                safe_message(error),
                type(delete_error).__name__,
                safe_message(delete_error),
                type(block_exc).__name__,
                safe_message(block_exc),
            )
            return

        logger.warning(
            "Failed to delete unowned LiteLLM key for agent %s after failed create (%s: %s); "
            "deletion failed (%s: %s), blocked instead",
            agent.id,
            type(error).__name__,
            safe_message(error),
            type(delete_error).__name__,
            safe_message(delete_error),
        )

    def suggest_agent_name(self, context: CurrentUserContext) -> AgentNameSuggestionRead:
        org_id = self._org_id(context)
        self.authorization.require_collection_scope(context, PermissionKey.AGENT_CREATE)
        return AgentNameSuggestionRead(first_name=choose_first_name(self.repository.count_all_by_org(org_id)))

    def create_agent(self, data: AgentCreate, context: CurrentUserContext) -> AgentRead:
        return self._create_agent(data, context)

    def create_bot(self, parent_id: UUID, data: BotCreate, context: CurrentUserContext) -> AgentRead:
        with self.repository.lifecycle_lock(parent_id) as acquired:
            if not acquired:
                raise HTTPException(status.HTTP_409_CONFLICT, "An Agent lifecycle operation is already in progress")
            parent = self.authorization.require_action(context, parent_id, PermissionKey.AGENT_UPDATE)
            if parent.parent_agent_id is not None:
                raise HTTPException(status.HTTP_409_CONFLICT, "A Bot cannot hold Bots")
            _refuse_during_managed_update(parent)
            refuse_during_storage_move(parent)
            if self.restore_points.has_blocking_operation(parent.id):
                raise HTTPException(status.HTTP_409_CONFLICT, "An Agent restore operation is in progress")
            if parent.status == AgentStatus.RUNNING:
                raise HTTPException(status.HTTP_409_CONFLICT, f"Agent {parent.id} must be stopped before adding a Bot")
            if parent.agent_type == AgentType.HERMES and (data.approval_mode == CommandApprovalMode.MANUAL) != (
                parent.approval_mode == CommandApprovalMode.MANUAL
            ):
                raise _manual_mixing_refused()
            _refuse_openclaw_bot_firecrawl(parent.agent_type, self._requested_providers(data, parent.organization_id))
            taken = {bot.bot_slot for bot in self.repository.find_live_bots(parent.id)}
            bot_limit = self._bot_limit(parent.organization_id)
            if len(taken) >= bot_limit:
                raise HTTPException(status.HTTP_409_CONFLICT, f"A Parent Agent can have at most {bot_limit} Bots")
            # The lowest free slot: under a limit of at most MAX_BOT_LIMIT one is always free.
            slot = next(slot for slot in range(1, MAX_BOT_LIMIT + 1) if slot not in taken)
            definition = AgentCreate(
                **dict(data),
                agent_type=parent.agent_type,
                max_turns=parent.max_turns,
                file_sync_enabled=False,
            )
            return self._create_agent(definition, context, parent_agent_id=parent.id, bot_slot=slot)

    def _memory_on_by_default(self, organization_id: UUID) -> bool:
        """A new Agent remembers wherever Agent Memory is deployed and its Tier includes it.
        Owners can still turn it off; Agents hired before this default keep their setting."""
        return self.config.is_agent_memory_available and self.usage.allows(organization_id, UsageAction.ENABLE_MEMORY)

    def _bot_limit(self, organization_id: UUID) -> int:
        """How many Bots each of the Organization's Parent Agents may hold: its own limit,
        its Tier's, else the platform's default. A lower limit keeps the Bots there are."""
        limits = self.organization_lookup.get_bot_limit(organization_id)
        if limits is None:
            return self.organization_settings.default_bot_limit()
        return limits.in_force(default=self.organization_settings.default_bot_limit)

    def _requested_providers(self, data: AgentDefinition, organization_id: UUID) -> set[str]:
        providers = {item.provider.value for item in data.secrets}
        for attach in data.shared_credentials:
            credential = self.shared_credential_repository.get_by_id_and_org(
                attach.shared_credential_id, organization_id
            )
            if credential is not None:
                providers.add(credential.provider)
        return providers

    def _create_agent(
        self,
        data: AgentCreate,
        context: CurrentUserContext,
        *,
        parent_agent_id: UUID | None = None,
        bot_slot: int | None = None,
    ) -> AgentRead:
        org_id = self._org_id(context)
        self.authorization.require_collection_scope(context, PermissionKey.AGENT_CREATE)
        run_model = data.model or self.agent_settings_lookup.resolve_default_model(org_id)
        run_models = [run_model] if run_model else []
        if not self.llm_provider_access.open_models(org_id):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=NO_LLM_PROVIDER)
        self._require_pool(org_id, lambda: self.llm_provider_access.check_models(run_models, org_id))
        self._ensure_model_allowed(data.model, org_id)
        self._ensure_verbose_mode_supported(data.agent_type, data.verbose_mode)
        self._ensure_max_turns_supported(data.agent_type, data.max_turns)
        # Omitted means the default, which anyone who may create an Agent gets.
        agent_size_id = None
        if data.agent_size_id is not None:
            self._require_size_manage(context, org_id)
            agent_size_id = self._size_to_store(data.agent_size_id, org_id)
        agent_storage_size_id = None
        if data.agent_storage_size_id is not None:
            self._require_size_manage(context, org_id)
            agent_storage_size_id = self._storage_size_to_store(data.agent_storage_size_id, org_id)

        # Pin to the requested version, or the lineage's latest if unspecified.
        if data.template_version is not None:
            template = self.template_repository.resolve_template(org_id, data.template_key, data.template_version)
            missing_detail = f"Template {data.template_key} v{data.template_version} not found"
        else:
            template = self.template_repository.resolve_latest_template(org_id, data.template_key)
            missing_detail = f"Template {data.template_key} not found"
        if template is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=missing_detail)
        self._check_template_usage(org_id, UsageAction.HIRE_AGENT, template, data.agent_type)
        if data.skill_ids:
            self.usage.check(org_id, UsageAction.CUSTOMIZE_AGENT)
        if data.secrets or data.shared_credentials:
            self.usage.check(org_id, UsageAction.ADD_INTEGRATION)
        # Checked again under a lock when the Agent is stored; checked here too so a
        # refused create never allocates a LiteLLM key.
        # A Bot runs in its Parent Agent's pod and takes no place in the Agent Limit.
        limits = self.organization_lookup.get_agent_limit(org_id) if parent_agent_id is None else None
        agent_limit = (
            limits.in_force(
                trial_limit=self.trial_settings.agent_limit, default=self.organization_settings.default_agent_limit
            )
            if limits is not None
            else None
        )
        if agent_limit is not None and self.repository.count_toward_agent_limit(org_id) >= agent_limit:
            raise AgentLimitReached(agent_limit)

        agent = Agent(
            organization_id=org_id,
            created_by_user_id=context.user.id,
            name=data.name,
            model=data.model or "",
            agent_type=data.agent_type,
            approval_mode=data.approval_mode,
            verbose_mode=data.verbose_mode,
            max_turns=data.max_turns,
            file_sync_enabled=data.file_sync_enabled,
            agent_size_id=agent_size_id,
            agent_storage_size_id=agent_storage_size_id,
            parent_agent_id=parent_agent_id,
            bot_slot=bot_slot,
            memory_enabled=parent_agent_id is None and self._memory_on_by_default(org_id),
        )
        self._set_pin(agent, template)

        # Validate that all template-required skills are present in the request:
        # every standalone-required skill, and at least one member of each
        # "at least one of" group (e.g. GitHub OR Bitbucket).
        required_map = self.template_repository.get_required_skill_map_for(template)
        # Preflight skill version pins before any persistence so an invalid pin
        # (nonexistent version, pin for a skill not in the request) is rejected
        # atomically rather than after the agent, configs, and secrets are saved.
        resolved_pins = self._resolve_skill_pins(data.skill_ids, data.skill_versions, set(), [], org_id)
        resolved_pin_by_skill_id = {pin.skill_id: pin for pin in resolved_pins}
        self._validate_required_skill_versions(
            required_map,
            {skill_id: pin.version for skill_id, pin in resolved_pin_by_skill_id.items()},
        )

        # Prepare Agent Secrets in memory without persisting them yet.
        # Integration credentials are separate from Communication Connections. SharePoint only
        # borrows the Teams app's public id and tenant (CommunicationsService.get_teams_app_identity)
        # to sign in on that app; the app's secret is never read for it.
        prepared_secrets: list[AgentSecret] = []
        live_validation_contents: list[tuple[SecretProvider, Any]] = []
        for item in data.secrets:
            content = _enrich_atlassian_content(validate_content(item.provider, item.content), refresh=True)
            live_validation_contents.append((item.provider, content))
            prepared_secrets.append(
                AgentSecret(
                    agent_id=agent.id,
                    provider=item.provider,
                    secret_name=PROVIDER_DISPLAY_NAMES[item.provider],
                    content=encrypt_content(content, self.config.agent_token_encryption_key),
                )
            )

        # Shared credentials: look up each, verify org ownership, and prepare
        # link rows in memory. used_providers is recomputed every iteration so
        # a duplicate provider across two shared credentials in the same
        # request is rejected, not just a shared/manual collision.
        for attach in data.shared_credentials:
            shared_cred = self.shared_credential_repository.get_by_id_and_org(attach.shared_credential_id, org_id)
            if shared_cred is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Shared credential {attach.shared_credential_id} not found",
                )
            used_providers = {s.provider for s in prepared_secrets}
            if shared_cred.provider in used_providers:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Provider {shared_cred.provider} already has a credential in this request",
                )
            live_validation_contents.append((shared_cred.provider, self._decrypt_shared_credential(shared_cred)))
            prepared_secrets.append(
                AgentSecret(
                    agent_id=agent.id,
                    provider=shared_cred.provider,
                    secret_name=shared_cred.name,
                    content=None,
                    shared_credential_id=shared_cred.id,
                )
            )

        # Resolve and validate skills now that all credentials are known.
        shared_providers = {s.provider for s in prepared_secrets if s.shared_credential_id}
        skills_to_assign = self._resolve_skills(
            data.skill_ids,
            data.secrets,
            org_id,
            extra_providers=shared_providers,
        )
        # Live validation runs only after all deterministic template, skill,
        # provider-coverage, and shared-credential checks have passed. The list is
        # built from this request, never from a client-side validation result.
        for provider, content in live_validation_contents:
            self._validate_live_integration(provider, content)

        # The creator always gets an explicit Owner AgentAccess row, even if they
        # currently have implicit full access as an Org Owner/Admin: it's what keeps
        # them able to manage the Agent if they're later demoted to Member (see
        # test_creator_keeps_assigned_agent_after_owner_is_demoted_to_member). This row
        # is hidden from the Share dialog and preserved across saves — see
        # AgentAccessService._assigned_members_for_agent / replace_access_settings.
        persisted_membership = context.user_organization_map.get(org_id)
        creator_membership_id = (
            persisted_membership.id
            if persisted_membership is not None and persisted_membership.user_id == context.user.id
            else None
        )
        secret_actor = resolve_actor_identity(context, org_id)
        secret_actor_display = context.user.full_name or context.user.email

        # All deterministic, client-visible validation and in-memory preparation
        # is complete. Allocate the LiteLLM key immediately before Agent
        # persistence so a rejected create never allocates one (AF-272); any
        # failure before the atomic create transaction commits releases the
        # unowned key.
        prepared_skills = [
            AgentSkill(
                agent_id=agent.id,
                skill_id=s.id,
                pinned_version=resolved_pin_by_skill_id[s.id].version,
            )
            for s in skills_to_assign
        ]
        allocated_litellm_key: str | None = None
        try:
            if self.config.litellm_base_url and self.config.litellm_secret_name:
                # A new Agent follows the default, so its key is capped from the first
                # call — and a team created here carries the Organization's limit.
                key_budget = self.agent_budgets.key_budget_for_new_agent(agent.organization_id)
                try:
                    allocated_litellm_key = self.litellm.generate_key(
                        str(agent.id),
                        agent.name,
                        str(agent.organization_id),
                        max_budget=key_budget.agent_limit_usd,
                        budget_duration=key_budget.window,
                        team_budget=key_budget.organization_limit_usd,
                        models=self.key_models.models_for(agent),
                    )
                except LiteLLMError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="LiteLLM key generation failed; cannot create agent.",
                    ) from exc
                agent.litellm_key_encrypted = encrypt_token(
                    allocated_litellm_key,
                    self.config.agent_token_encryption_key,
                )

            try:
                created = self.repository.create_with_creator_access(
                    agent,
                    creator_membership_id,
                    actor=secret_actor,
                    secrets=prepared_secrets,
                    skills=prepared_skills,
                    actor_display=secret_actor_display,
                    agent_limit=agent_limit,
                    artifact_bucket=(
                        self.artifact_buckets.new_request(agent.id, agent.organization_id)
                        if self.config.artifact_s3_endpoint_url
                        else None
                    ),
                    in_transaction=lambda session: self._require_pool(
                        org_id,
                        lambda: self.llm_provider_access.require_models(
                            session, [data.model or self._held_default_model(session, org_id)], org_id
                        ),
                    ),
                )
            except AgentSizeUnavailable:
                # Disabled or withdrawn since the check above.
                raise _size_unavailable() from None
            except AgentStorageSizeUnavailable:
                raise _storage_size_unavailable() from None
            created_delivery_ids = created.delivery_ids
        except Exception as exc:
            if allocated_litellm_key is not None:
                self._release_unowned_litellm_key(agent, exc, plaintext_key=allocated_litellm_key)
            raise

        skills_read_versions = [
            PinnedSkill(skill=s, version=resolved_pin_by_skill_id[s.id].version) for s in skills_to_assign
        ]

        self.event_delivery_dispatcher.enqueue_immediate(created_delivery_ids)

        allowed_actions = self.authorization.allowed_actions(context, [agent])[agent.id]
        return self._build_agent_read(
            agent,
            self.repository.get_secret_summaries_for_agents(
                [agent.id], self.authorization.authorization_scope(context, PermissionKey.AGENT_READ)
            ).get(agent.id, []),
            skills_read_versions,
            required_map,
            allowed_actions,
            template_key=template.template_key,
            template_version=template.version,
            effective_default_model=self.agent_settings_lookup.resolve_default_model(org_id),
            creator=AgentCreatorRead.model_validate(context.user),
        )

    def set_agent_size(self, agent_id: UUID, agent_size_id: UUID | None, context: CurrentUserContext) -> AgentRead:
        """Choose the size an Agent starts on next; None follows the platform default.

        Never stops or restarts the Agent: a running Agent reads `pending_size` until its
        next start. Holds the lifecycle lock so it cannot interleave with a start or stop,
        whose failure paths save the whole Agent row.
        """
        agent = self.authorization.require_action(
            context,
            agent_id,
            PermissionKey.AGENT_SIZE_MANAGE,
            detail="You don't have permission to change this agent's size.",
        )
        refuse_on_bot(agent)
        # The Organization grant, which the Agent check above takes for granted from an
        # Owner or Admin role.
        self._require_size_manage(context, agent.organization_id)
        if agent.agent_size_set_by_platform:
            raise _size_set_by_platform()
        if agent_size_id == agent.agent_size_id:
            # Before the size rules, so re-sending a size that has since been disabled or
            # withdrawn succeeds as the no-op it is.
            return self._get_agent_read(agent, context)
        to_store = self._size_to_store(agent_size_id, agent.organization_id)
        if agent.browser_enabled:
            chosen = self.agent_sizes.resolve(to_store)
            if not size_holds_browser(chosen):
                raise _size_too_small_for_browser(chosen.name)
        with self.repository.lifecycle_lock(agent.id) as acquired:
            if not acquired:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Agent {agent.id} has a lifecycle operation already in progress",
                )
            try:
                result = self.repository.set_agent_size_with_event(
                    agent,
                    to_store,
                    actor=resolve_actor_identity(context, agent.organization_id),
                    actor_display=context.user.full_name or context.user.email,
                )
            except AgentSizeUnavailable:
                raise _size_unavailable() from None
            except AgentSizeSetByPlatform:
                # A Platform Administrator set it after the check above.
                raise _size_set_by_platform() from None
            except AgentSizeTooSmallForBrowser as refused:
                # Browser was turned on after the check above.
                raise _size_too_small_for_browser(refused.size_name) from None
        if result is None:
            # Deleted between the visibility check and the write.
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent.id} not found")
        self.event_delivery_dispatcher.enqueue_immediate(result.delivery_ids)
        return self._get_agent_read(result.agent, context)

    def set_agent_browser(self, agent_id: UUID, enabled: bool, context: CurrentUserContext) -> AgentRead:
        """Turn Browser on or off for the Agent's next start.

        Never stops or restarts the Agent: a running Agent reads `pending_browser` until its
        next start. Turning it on needs a size with the memory a browser takes and a storage
        size with its room. Holds the lifecycle lock, as choosing a size does, since a start or
        stop can save the whole row.
        """
        agent = self.authorization.require_action(
            context,
            agent_id,
            PermissionKey.AGENT_BROWSER_MANAGE,
            detail="You don't have permission to change this agent's browser.",
        )
        refuse_on_bot(agent)
        # The Organization grant, which the Agent check above takes for granted from an
        # Owner or Admin role.
        self._require_browser_manage(context, agent.organization_id)
        if enabled == agent.browser_enabled:
            return self._get_agent_read(agent, context)
        if enabled:
            size = self.agent_sizes.resolve(agent.agent_size_id)
            if not size_holds_browser(size):
                raise _browser_needs_memory(
                    size.name,
                    self._smallest_size_for_browser(agent.organization_id),
                    set_by_platform=agent.agent_size_set_by_platform,
                )
            storage_size = self.agent_storage_sizes.resolve(agent.agent_storage_size_id)
            if not storage_holds_browser(agent.agent_type, storage_size):
                raise _browser_needs_storage(
                    storage_size.name,
                    self._smallest_storage_size_for_browser(agent.organization_id),
                    set_by_platform=agent.agent_storage_size_set_by_platform,
                )
        with self.repository.lifecycle_lock(agent.id) as acquired:
            if not acquired:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Agent {agent.id} has a lifecycle operation already in progress",
                )
            try:
                result = self.repository.set_agent_browser_with_event(
                    agent,
                    enabled,
                    actor=resolve_actor_identity(context, agent.organization_id),
                    actor_display=context.user.full_name or context.user.email,
                )
            except AgentSizeTooSmallForBrowser as refused:
                # The size changed after the check above.
                raise _browser_needs_memory(
                    refused.size_name,
                    self._smallest_size_for_browser(agent.organization_id),
                    set_by_platform=refused.set_by_platform,
                ) from None
            except AgentStorageTooSmallForBrowser as refused:
                # The storage size changed after the check above.
                raise _browser_needs_storage(
                    refused.storage_size_name,
                    self._smallest_storage_size_for_browser(agent.organization_id),
                    set_by_platform=refused.set_by_platform,
                ) from None
        if result is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent.id} not found")
        self.event_delivery_dispatcher.enqueue_immediate(result.delivery_ids)
        return self._get_agent_read(result.agent, context)

    def set_listen_in_tools(
        self, agent_id: UUID, allowed_tools: list[str] | None, context: CurrentUserContext
    ) -> AgentRead:
        """Set the tools the Agent's listen-in turns may use from its next start: None for all
        of its tools, a list for only those.

        Never stops or restarts the Agent: a running Agent reads `pending_listen_in_tools`
        until its next start. Holds the lifecycle lock, as the Browser setting does, since a
        start or stop can save the whole row.
        """
        agent = self.authorization.require_action(
            context,
            agent_id,
            PermissionKey.AGENT_LISTEN_IN_MANAGE,
            detail="You don't have permission to change this agent's listen-in tools.",
        )
        refuse_on_bot(agent)
        # The Organization grant, which the Agent check above takes for granted from an
        # Owner or Admin role.
        self._require_listen_in_manage(context, agent.organization_id)
        if allowed_tools == agent.listen_in_allowed_tools:
            return self._get_agent_read(agent, context)
        with self.repository.lifecycle_lock(agent.id) as acquired:
            if not acquired:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Agent {agent.id} has a lifecycle operation already in progress",
                )
            result = self.repository.set_listen_in_tools_with_event(
                agent,
                allowed_tools,
                actor=resolve_actor_identity(context, agent.organization_id),
                actor_display=context.user.full_name or context.user.email,
            )
        if result is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent.id} not found")
        self.event_delivery_dispatcher.enqueue_immediate(result.delivery_ids)
        return self._get_agent_read(result.agent, context)

    def set_agent_storage_size(
        self,
        agent_id: UUID,
        agent_storage_size_id: UUID | None,
        context: CurrentUserContext,
        *,
        move_data: bool = False,
        schedule_move: ScheduleStorageMove | None = None,
    ) -> AgentRead:
        """Choose the storage size an Agent gets; None follows the platform default.

        Under the same permission and rules as the Agent's size, and never restarts it itself.
        A volume never shrinks, so a size smaller than the Agent's volume moves its files to a
        new one (see storage_move.py), stopping the Agent while they move. That is only done
        with `move_data`, and is handed to `schedule_move`; without it the size is refused with
        what a confirmation shows. The size is recorded once the move has succeeded.
        """
        agent = self.authorization.require_action(
            context,
            agent_id,
            PermissionKey.AGENT_SIZE_MANAGE,
            detail="You don't have permission to change this agent's storage.",
        )
        refuse_on_bot(agent)
        self._require_size_manage(context, agent.organization_id)
        if agent.agent_storage_size_set_by_platform:
            raise _storage_size_set_by_platform()
        refuse_during_storage_move(agent)
        if agent_storage_size_id == agent.agent_storage_size_id:
            return self._get_agent_read(agent, context)
        to_store = self._storage_size_to_store(agent_storage_size_id, agent.organization_id)
        if agent.browser_enabled:
            chosen = self.agent_storage_sizes.resolve(to_store)
            if not storage_holds_browser(agent.agent_type, chosen):
                raise _storage_too_small_for_browser(chosen.name)
        with self.repository.lifecycle_lock(agent.id) as acquired:
            if not acquired:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Agent {agent.id} has a lifecycle operation already in progress",
                )
            try:
                result = self.repository.set_agent_storage_size_with_event(
                    agent,
                    to_store,
                    actor=resolve_actor_identity(context, agent.organization_id),
                    actor_display=context.user.full_name or context.user.email,
                )
            except AgentStorageSizeUnavailable:
                raise _storage_size_unavailable() from None
            except AgentStorageSizeSetByPlatform:
                raise _storage_size_set_by_platform() from None
            except AgentStorageTooSmallForBrowser as refused:
                # Browser was turned on after the check above.
                raise _storage_too_small_for_browser(refused.storage_size_name) from None
            except AgentStorageSizeTooSmall as error:
                too_small = error
            else:
                too_small = None
        if too_small is not None:
            if not move_data or schedule_move is None:
                raise StorageMoveRequired(
                    too_small.provisioned_storage_bytes,
                    self.last_storage_content_measurement(agent.id),
                    move_limit_bytes(too_small.requested_storage_bytes),
                )
            self.request_storage_move(
                agent.id,
                to_store,
                actor=resolve_actor_identity(context, agent.organization_id),
                actor_display=context.user.full_name or context.user.email,
                by_platform=False,
                schedule_move=schedule_move,
            )
            return self.get_agent(agent.id, context)
        if result is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent.id} not found")
        self.event_delivery_dispatcher.enqueue_immediate(result.delivery_ids)
        return self._get_agent_read(result.agent, context)

    def last_storage_content_measurement(self, agent_id: UUID) -> ContentMeasurement | None:
        """What the Agent's files took when last measured by a capture, and when; None if never."""
        return self.restore_points.last_content_measurement(agent_id)

    def request_storage_move(
        self,
        agent_id: UUID,
        target_size_id: UUID | None,
        *,
        actor: ActorIdentity,
        actor_display: str,
        by_platform: bool,
        schedule_move: ScheduleStorageMove,
    ) -> None:
        """Claim a move of the Agent's files to a volume at `target_size_id` and schedule it.

        Whether the size may be chosen is the caller's to settle. Under the lifecycle lock, so
        whether the Agent runs, and so is started again afterwards, cannot change meanwhile.
        """
        with self.repository.lifecycle_lock(agent_id) as acquired:
            if not acquired:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Agent {agent_id} has a lifecycle operation already in progress",
                )
            current = self.repository.get_by_id(agent_id)
            if current is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent_id} not found")
            _refuse_during_managed_update(current)
            refuse_during_storage_move(current)
            if self.restore_points.has_blocking_operation(agent_id):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=RESTORE_POINT_IN_FLIGHT_DETAIL)
            claimed = self.repository.claim_storage_move(
                agent_id,
                target_size_id=target_size_id,
                by_platform=by_platform,
                restart=current.status == AgentStatus.RUNNING,
            )
        if not claimed:
            # A managed update or another move claimed the Agent since it was read.
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=STORAGE_MOVING_DETAIL)
        schedule_move(agent_id, actor, actor_display)

    def finish_storage_move(
        self, agent_id: UUID, context: CurrentUserContext, schedule_move: ScheduleStorageMove
    ) -> AgentRead:
        """Carry an interrupted move on from where it stopped, under the permission to choose
        the Agent's storage. A move still running, or none, is refused."""
        agent = self.authorization.require_action(
            context,
            agent_id,
            PermissionKey.AGENT_SIZE_MANAGE,
            detail="You don't have permission to change this agent's storage.",
        )
        # The size is the Organization's decision, as when choosing one: an Agent-level grant
        # of the permission is not enough to delete and recreate the Agent's volume.
        self._require_size_manage(context, agent.organization_id)
        refuse_on_bot(agent)
        self.resume_storage_move(
            agent.id,
            actor=resolve_actor_identity(context, agent.organization_id),
            actor_display=context.user.full_name or context.user.email,
            schedule_move=schedule_move,
        )
        return self.get_agent(agent.id, context)

    def resume_storage_move(
        self, agent_id: UUID, *, actor: ActorIdentity, actor_display: str, schedule_move: ScheduleStorageMove
    ) -> None:
        """Take over an interrupted move and schedule the rest of it; the caller has authorized it."""
        if not self.repository.resume_storage_move(agent_id):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NO_INTERRUPTED_STORAGE_MOVE_DETAIL)
        schedule_move(agent_id, actor, actor_display)

    def get_agent(self, agent_id: UUID, context: CurrentUserContext) -> AgentRead:
        agent = self.authorization.require_visible(context, agent_id)
        return self._get_agent_read(agent, context)

    def get_agent_template(self, agent_id: UUID, version: int, context: CurrentUserContext) -> TemplateRead:
        org_id = self._org_id(context)
        agent = self.authorization.require_visible(context, agent_id)
        pinned = self.template_repository.get_pinned_template(agent)
        if pinned is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Agent {agent_id} has no pinned template",
            )
        if isinstance(pinned, AgentTemplateOverrideVersion):
            if pinned.version != version:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Template version {version} not found for agent {agent_id}",
                )
            return self.template_repository.to_override_read(
                pinned,
                org_id,
                self.template_repository.get_required_skills_for(pinned),
            )
        template = self.template_repository.resolve_template(org_id, pinned.template_key, version)
        if not template:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Template version {version} not found for agent {agent_id}",
            )
        return self.template_repository.to_read(template, self.template_repository.get_required_skills_for(template))

    def _get_available_source_update(
        self,
        agent: Agent,
        organization_id: UUID,
        active: AgentTemplateOverrideVersion,
    ) -> AgentConfigurationVersionRead | None:
        """Resolve a newer row in the Override's direct source lineage.

        Source IDs are checked before looking for a newer version. If the
        original source row was removed, the Override remains self-contained but
        there is no update candidate to display.
        """
        baseline = active
        if baseline.source_type == AgentTemplateOverrideSourceType.PLATFORM:
            if baseline.source_platform_template_id is None:
                return None
            source = self.template_repository.get_platform_template_by_id(baseline.source_platform_template_id)
            latest = self.template_repository.get_latest_platform_template(baseline.source_template_key)
        else:
            if baseline.source_agent_template_id is None:
                return None
            source = self.template_repository.get_org_template_by_id(
                organization_id,
                baseline.source_agent_template_id,
            )
            latest = self.template_repository.get_latest_org_template(
                organization_id,
                baseline.source_template_key,
            )
        if (
            source is None
            or source.template_key != baseline.source_template_key
            or source.version != baseline.source_template_version
            or latest is None
            or latest.version <= baseline.source_template_version
        ):
            return None
        return self._shared_configuration_read(
            latest,
            agent,
            self.template_repository.get_required_skills_for(latest),
        )

    def get_agent_configuration(
        self,
        agent_id: UUID,
        context: CurrentUserContext,
    ) -> AgentConfigurationRead:
        org_id = self._org_id(context)
        agent = self.authorization.require_visible(context, agent_id)
        active = self.template_repository.get_pinned_template(agent)
        if active is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Agent {agent_id} has no pinned template",
            )

        draft = self.override_repository.get_draft(agent.id, org_id)
        versions = self.override_repository.get_versions(agent.id, org_id)
        override_version_ids = [version.id for version in versions]
        if isinstance(active, AgentTemplateOverrideVersion) and active.id not in override_version_ids:
            override_version_ids.append(active.id)
        skills_by_version = self.override_repository.get_skills_for_versions(override_version_ids)

        author_ids = {version.created_by_user_id for version in versions if version.created_by_user_id is not None}
        if isinstance(active, AgentTemplateOverrideVersion) and active.created_by_user_id is not None:
            author_ids.add(active.created_by_user_id)
        if draft is not None and draft.created_by_user_id is not None:
            author_ids.add(draft.created_by_user_id)
        authors_by_id = self.override_repository.get_authors(author_ids)

        if isinstance(active, AgentTemplateOverrideVersion):
            active_read = self._active_override_read(
                active,
                skills=skills_by_version.get(active.id, []),
                author=authors_by_id.get(active.created_by_user_id) if active.created_by_user_id is not None else None,
            )
            shared_key = active.source_template_key
        else:
            active_read = self._shared_configuration_read(
                active,
                agent,
                self.template_repository.get_required_skills_for(active),
            )
            shared_key = active.template_key

        draft_read = (
            self._override_draft_read(
                draft,
                skills=self.override_repository.get_skills_for_draft(draft.id),
                author=authors_by_id.get(draft.created_by_user_id) if draft.created_by_user_id is not None else None,
            )
            if draft is not None
            else None
        )
        source_update = (
            self._get_available_source_update(agent, org_id, active)
            if isinstance(active, AgentTemplateOverrideVersion)
            else None
        )
        version_reads = [
            self._override_version_read(
                version,
                skills=skills_by_version.get(version.id, []),
                author=authors_by_id.get(version.created_by_user_id)
                if version.created_by_user_id is not None
                else None,
            )
            for version in versions
        ]
        shared_reads = [
            self._shared_configuration_read(
                shared,
                agent,
                self.template_repository.get_required_skills_for(shared),
            )
            for shared in self.template_repository.get_shared_versions(org_id, shared_key)
        ]
        return AgentConfigurationRead(
            agent_id=agent.id,
            active=active_read,
            draft=draft_read,
            source_update=source_update,
            shared_versions=shared_reads,
            override_versions=version_reads,
        )

    def start_agent_override_draft(
        self,
        agent_id: UUID,
        context: CurrentUserContext,
    ) -> AgentTemplateOverrideDraftRead:
        org_id = self._org_id(context)
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        existing = self.override_repository.get_draft(agent.id, org_id)
        if existing is None:
            self.usage.check(org_id, UsageAction.CUSTOMIZE_AGENT)
        if existing is not None:
            return self._override_draft_read(
                existing,
                skills=self.override_repository.get_skills_for_draft(existing.id),
                author=self.override_repository.get_author(existing.created_by_user_id),
            )
        started = self._create_override_draft(agent, org_id, context)[0]
        self.checks.check_changed_text(started.source_template_key, TemplateCheckSource.DRAFT, org_id, agent.id)
        return started

    def _create_override_draft(
        self, agent: Agent, org_id: UUID, context: CurrentUserContext
    ) -> tuple[AgentTemplateOverrideDraftRead, bool]:
        """The Agent's Override Draft, and whether this call created it rather than finding one."""
        active = self.template_repository.get_pinned_template(agent)
        if active is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Agent {agent.id} has no pinned template",
            )
        if isinstance(active, AgentTemplateOverrideVersion):
            required_map = self.override_repository.get_version_skill_map(active.id)
            snapshot = AgentOverrideSnapshot.from_override_version(active, required_map)
            expected_pin_type = "override"
            expected_pin_id = active.id
        else:
            required_map = self.template_repository.get_required_skill_map_for(active)
            snapshot = AgentOverrideSnapshot.from_template(active, required_map)
            expected_pin_type = "platform" if isinstance(active, PlatformTemplate) else "organization"
            expected_pin_id = active.id

        draft = AgentTemplateOverrideDraft(
            organization_id=org_id,
            agent_id=agent.id,
            created_by_user_id=context.user.id,
            **snapshot.model_values(),
        )
        try:
            saved = self.override_repository.create_draft(
                draft,
                snapshot,
                expected_pin_type=expected_pin_type,
                expected_pin_id=expected_pin_id,
                actor=resolve_actor_identity(context, org_id),
                actor_display=context.user.full_name or context.user.email,
            )
        except AgentOverrideConcurrencyError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        read = self._override_draft_read(
            saved,
            skills=self.override_repository.get_skills_for_draft(saved.id),
            author=self.override_repository.get_author(saved.created_by_user_id),
        )
        return read, saved.id == draft.id

    def update_agent_override_draft(
        self,
        agent_id: UUID,
        data: AgentTemplateOverrideDraftUpdate,
        context: CurrentUserContext,
    ) -> AgentTemplateOverrideDraftRead:
        org_id = self._org_id(context)
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        updated = data.model_dump(exclude_unset=True, exclude={"expected_updated_at"})
        skill_map = None
        if data.required_skill_ids is not None or data.required_skill_groups is not None:
            existing_map = self.override_repository.get_draft_skill_map_for_agent(agent.id, org_id)
            skill_map = self._resolve_override_skill_map(
                agent,
                existing_map,
                data.required_skill_ids,
                data.required_skill_groups,
                org_id,
            )
            self._validate_override_requirements(agent, skill_map, org_id, check_versions=False)
        try:
            saved = self.override_repository.update_draft(
                agent.id,
                org_id,
                updated,
                skill_map,
                expected_updated_at=data.expected_updated_at,
                actor=resolve_actor_identity(context, org_id),
                actor_display=context.user.full_name or context.user.email,
            )
        except AgentOverrideConcurrencyError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        self.checks.check_changed_text(saved.source_template_key, TemplateCheckSource.DRAFT, org_id, agent.id)
        return self._override_draft_read(
            saved,
            skills=self.override_repository.get_skills_for_draft(saved.id),
            author=self.override_repository.get_author(saved.created_by_user_id),
        )

    def publish_agent_override(
        self,
        agent_id: UUID,
        data: AgentTemplateOverridePublish,
        context: CurrentUserContext,
    ) -> AgentTemplateOverrideVersionRead:
        org_id = self._org_id(context)
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        draft = self.override_repository.get_draft(agent.id, org_id)
        if draft is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"No Override Draft for agent {agent_id}")
        self._validate_override_requirements(
            agent,
            self.override_repository.get_draft_skill_map(draft.id),
            org_id,
            check_versions=False,
        )
        try:
            published = self.override_repository.publish_draft(
                agent.id,
                org_id,
                actor_user_id=context.user.id,
                expected_updated_at=data.expected_updated_at,
                actor=resolve_actor_identity(context, org_id),
                actor_display=context.user.full_name or context.user.email,
            )
        except AgentOverrideConcurrencyError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return self._override_version_read(
            published,
            skills=self.override_repository.get_skills_for_version(published.id),
            author=self.override_repository.get_author(published.created_by_user_id),
        )

    def edit_agent_override(
        self,
        agent_id: UUID,
        data: AgentOverrideEdit,
        context: CurrentUserContext,
    ) -> AgentOverrideEditRead:
        """Start the Override Draft if there is none, apply the edits, and publish them when asked.

        Each step commits on its own, as the separate draft routes do: a failed publish leaves the edited draft.
        """
        org_id = self._org_id(context)
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        if self.override_repository.get_draft(agent.id, org_id) is None:
            if data.draft_updated_at is not None:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=OVERRIDE_DRAFT_GONE_DETAIL)
            self.usage.check(org_id, UsageAction.CUSTOMIZE_AGENT)
            started, created = self._create_override_draft(agent, org_id, context)
            if not created:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=OVERRIDE_DRAFT_EXISTS_DETAIL)
            expected_updated_at = started.updated_at
        elif data.draft_updated_at is None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=OVERRIDE_DRAFT_EXISTS_DETAIL)
        else:
            expected_updated_at = data.draft_updated_at
        changes = data.model_dump(exclude_unset=True, exclude={"draft_updated_at", "publish"})
        draft = self.update_agent_override_draft(
            agent_id,
            AgentTemplateOverrideDraftUpdate.model_validate({**changes, "expected_updated_at": expected_updated_at}),
            context,
        )
        if not data.publish:
            return AgentOverrideEditRead(draft=draft)
        published = self.publish_agent_override(
            agent_id, AgentTemplateOverridePublish(expected_updated_at=draft.updated_at), context
        )
        return AgentOverrideEditRead(published=published)

    def select_agent_template(
        self,
        agent_id: UUID,
        data: AgentTemplateSelection,
        context: CurrentUserContext,
    ) -> AgentRead:
        org_id = self._org_id(context)
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        self.usage.check(org_id, UsageAction.CUSTOMIZE_AGENT)
        if agent.status == AgentStatus.RUNNING:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Agent {agent_id} must be stopped before selecting a Template Version",
            )

        updated = data.model_dump(exclude_unset=True)
        self._refuse_bot_setting_changes(agent, updated)
        resolved = self.selection.resolve(agent, data, org_id)

        try:
            selected_agent = self.override_repository.select_pin(
                agent.id,
                org_id,
                selection_type=data.selection_type,
                selected_id=resolved.selected_id,
                expected_agent_updated_at=data.expected_agent_updated_at,
                actor=resolve_actor_identity(context, org_id),
                actor_display=context.user.full_name or context.user.email,
                template_key=resolved.template_key,
                selected_version=resolved.version,
                skill_pins=[(pin.skill_id, pin.version) for pin in resolved.skill_pins],
                removed_skill_ids=resolved.removed_skill_ids,
                scalar_updates=resolved.scalar_updates,
                in_transaction=self.selection.model_pool_lock(agent, data.model, org_id)
                if "model" in updated
                else None,
            )
        except AgentOverrideConcurrencyError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        self.selection.apply_parent_settings_to_bots(agent.id, updated)
        return self._get_agent_read(selected_agent, context)

    def _validate_incoming_skill_providers(
        self,
        agent: Agent,
        incoming_skill_ids: Collection[UUID],
    ) -> None:
        self.selection.validate_incoming_skill_providers(agent, incoming_skill_ids)

    def _validate_override_requirements(
        self,
        agent: Agent,
        required_map: Mapping[UUID, tuple[int, str | None]],
        org_id: UUID,
        prospective_pins: Mapping[UUID, int] | None = None,
        check_versions: bool = True,
    ) -> None:
        self.selection.validate_override_requirements(
            agent,
            required_map,
            org_id,
            prospective_pins,
            check_versions=check_versions,
        )

    def _resolve_override_skill_map(
        self,
        agent: Agent,
        old_map: Mapping[UUID, tuple[int, str | None]],
        standalone_ids: list[UUID] | None,
        groups: list[AgentTemplateOverrideSkillGroup] | None,
        org_id: UUID,
    ) -> dict[UUID, tuple[int, str | None]]:
        """Resolve one complete override requirement set without repinning omissions."""
        effective_standalone_ids = (
            standalone_ids
            if standalone_ids is not None
            else [skill_id for skill_id, (_, group_key) in old_map.items() if group_key is None]
        )
        if groups is not None:
            effective_groups = groups
        else:
            grouped: dict[str, list[UUID]] = {}
            for skill_id, (_, group_key) in old_map.items():
                if group_key is not None:
                    grouped.setdefault(group_key, []).append(skill_id)
            effective_groups = [
                AgentTemplateOverrideSkillGroup(group_key=group_key, skill_ids=skill_ids)
                for group_key, skill_ids in grouped.items()
            ]

        group_ids = [skill_id for group in effective_groups for skill_id in group.skill_ids]
        effective_ids = set(effective_standalone_ids) | set(group_ids)
        overlap = set(effective_standalone_ids) & set(group_ids)
        if overlap:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Skills cannot be both standalone required and part of an override group",
            )

        accessible_ids = {skill.id for skill in self.skill_repository.find_visible_for_agent(agent.id, org_id)}
        missing_ids = effective_ids - accessible_ids
        if missing_ids:
            skill_id = min(missing_ids, key=str)
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Skill {skill_id} not found")

        latest_versions = self.skill_repository.get_latest_version_numbers(list(effective_ids))
        unpublished_ids = effective_ids - latest_versions.keys()
        if unpublished_ids:
            skill_id = min(unpublished_ids, key=str)
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Skill {skill_id} must have a published version before it can be required",
            )

        resolved: dict[UUID, tuple[int, str | None]] = {}
        for skill_id in effective_standalone_ids:
            resolved[skill_id] = (old_map.get(skill_id, (latest_versions[skill_id], None))[0], None)
        for group in effective_groups:
            for skill_id in group.skill_ids:
                resolved[skill_id] = (
                    old_map.get(skill_id, (latest_versions[skill_id], group.group_key))[0],
                    group.group_key,
                )
        return resolved

    def _override_draft_read(
        self,
        draft: AgentTemplateOverrideDraft,
        *,
        skills: list[tuple[Skill, int, str | None]],
        author: User | None,
    ) -> AgentTemplateOverrideDraftRead:
        return AgentTemplateOverrideDraftRead(
            **self._override_snapshot_values(
                draft,
                agent_id=draft.agent_id,
                version=None,
                skills=skills,
                author=author,
            ),
        )

    def _override_version_read(
        self,
        version: AgentTemplateOverrideVersion,
        *,
        skills: list[tuple[Skill, int, str | None]],
        author: User | None,
    ) -> AgentTemplateOverrideVersionRead:
        values = self._override_snapshot_values(
            version,
            agent_id=version.agent_id,
            version=version.version,
            skills=skills,
            author=author,
        )
        return AgentTemplateOverrideVersionRead(**values)

    def _active_override_read(
        self,
        version: AgentTemplateOverrideVersion,
        *,
        skills: list[tuple[Skill, int, str | None]],
        author: User | None,
    ) -> AgentConfigurationVersionRead:
        return AgentConfigurationVersionRead(
            **self._override_snapshot_values(
                version,
                agent_id=version.agent_id,
                version=version.version,
                skills=skills,
                author=author,
            ),
            state="active",
            pin_type=AgentTemplatePinType.OVERRIDE,
        )

    @staticmethod
    def _required_skill_read(
        skill: Skill,
        skill_version: int,
        group_key: str | None,
    ) -> AgentTemplateOverrideRequiredSkillRead:
        source = skill.source.value if hasattr(skill.source, "value") else skill.source
        required_providers = [
            provider.value if hasattr(provider, "value") else provider for provider in skill.required_providers
        ]
        return AgentTemplateOverrideRequiredSkillRead(
            id=skill.id,
            organization_id=skill.organization_id,
            name=skill.name,
            source=source,
            required_providers=required_providers,
            tools_pointer=skill.tools_pointer,
            version=skill_version,
            group_key=group_key,
            created_at=skill.created_at,
            updated_at=skill.updated_at,
        )

    def _override_snapshot_values(
        self,
        snapshot: AgentTemplateOverrideDraft | AgentTemplateOverrideVersion,
        *,
        agent_id: UUID,
        version: int | None,
        skills: list[tuple[Skill, int, str | None]],
        author: User | None,
    ) -> dict[str, Any]:
        return {
            "id": snapshot.id,
            "agent_id": agent_id,
            "version": version,
            "template_key": snapshot.source_template_key,
            "template_name": snapshot.template_name,
            "description": snapshot.description,
            "soul_md": snapshot.soul_md,
            "identity_md": snapshot.identity_md,
            "user_md": snapshot.user_md,
            "tools_md": snapshot.tools_md,
            "agents_md": snapshot.agents_md,
            "boot_md": snapshot.boot_md,
            "bootstrap_md": snapshot.bootstrap_md,
            "heartbeat_md": snapshot.heartbeat_md,
            "source_type": snapshot.source_type,
            "source_template_key": snapshot.source_template_key,
            "source_template_version": snapshot.source_template_version,
            "source_platform_template_id": snapshot.source_platform_template_id,
            "source_agent_template_id": snapshot.source_agent_template_id,
            "created_by_user_id": snapshot.created_by_user_id,
            "author": (
                AgentOverrideAuthorRead(
                    user_id=author.id,
                    email=str(author.email),
                    full_name=author.full_name,
                )
                if author is not None
                else None
            ),
            "required_skills": [
                self._required_skill_read(skill, skill_version, group_key) for skill, skill_version, group_key in skills
            ],
            "created_at": snapshot.created_at,
            "updated_at": snapshot.updated_at,
        }

    def _shared_configuration_read(
        self,
        template: AgentTemplate | PlatformTemplate,
        agent: Agent,
        skills: list[tuple[Skill, int, str | None]],
    ) -> AgentConfigurationVersionRead:
        source_type = (
            AgentTemplateOverrideSourceType.PLATFORM
            if isinstance(template, PlatformTemplate)
            else AgentTemplateOverrideSourceType.ORGANIZATION
        )
        return AgentConfigurationVersionRead(
            id=template.id,
            agent_id=agent.id,
            version=template.version,
            template_key=template.template_key,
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
            source_type=source_type,
            source_template_key=template.template_key,
            source_template_version=template.version,
            source_platform_template_id=template.id if isinstance(template, PlatformTemplate) else None,
            source_agent_template_id=template.id if isinstance(template, AgentTemplate) else None,
            created_by_user_id=None,
            author=None,
            required_skills=[
                self._required_skill_read(skill, skill_version, group_key) for skill, skill_version, group_key in skills
            ],
            created_at=template.created_at,
            updated_at=template.updated_at,
            state="active" if self._is_active_shared_pin(agent, template.id) else "published",
            pin_type=AgentTemplatePinType.SHARED,
            template_source="pre-defined" if isinstance(template, PlatformTemplate) else "custom",
        )

    @staticmethod
    def _is_active_shared_pin(agent: Agent, template_id: UUID) -> bool:
        return template_id in {agent.platform_template_id, agent.agent_template_id}

    def list_agents(
        self,
        agent_filter: AgentFilter,
        pagination: Pagination,
        context: CurrentUserContext,
    ) -> PaginatedItems[AgentRead]:
        read_scope = self.authorization.require_collection_scope(context, PermissionKey.AGENT_READ)
        agents, total = self.repository.find_all_active(read_scope, agent_filter, pagination)
        return PaginatedItems(
            page=pagination.page,
            page_size=pagination.size,
            total=total,
            items=self._agent_reads(agents, read_scope, context),
        )

    def list_agent_summaries(
        self,
        agent_filter: AgentFilter,
        pagination: Pagination,
        context: CurrentUserContext,
    ) -> PaginatedItems[AgentSummaryRead]:
        """`list_agents` cut to what list screens show, without the queries the rest needs."""
        read_scope = self.authorization.require_collection_scope(context, PermissionKey.AGENT_READ)
        agents, total = self.repository.find_all_active(read_scope, agent_filter, pagination)
        agent_ids = [agent.id for agent in agents]
        allowed_actions = self.authorization.allowed_actions(context, agents)
        creators = self.repository.get_creators_for_agents(agent_ids, read_scope)
        activity_scope = self.authorization.authorization_scope(context, PermissionKey.ACTIVITY_READ)
        message_times = self.conversation_repository.latest_message_times_for_agents(agent_ids, activity_scope)
        call_times = self.activity_repository.latest_call_times_for_agents(agent_ids, activity_scope)
        platform_keys = self.repository.get_active_communication_platforms_for_agents(agent_ids, read_scope)
        default_model = self.agent_settings_lookup.resolve_default_model(read_scope.organization_id)
        return PaginatedItems(
            page=pagination.page,
            page_size=pagination.size,
            total=total,
            items=[
                AgentSummaryRead(
                    id=agent.id,
                    name=agent.name,
                    status=agent.status,
                    agent_type=agent.agent_type,
                    parent_agent_id=agent.parent_agent_id,
                    created_at=agent.created_at,
                    suspended_at=agent.suspended_at,
                    quarantined_at=agent.quarantined_at,
                    creator=creators.get(agent.id),
                    last_activity_at=_latest(message_times.get(agent.id), call_times.get(agent.id)),
                    configured_platform_keys=platform_keys.get(agent.id, []),
                    allowed_actions=allowed_actions.get(agent.id, []),
                    **_model_fields(agent, default_model),
                )
                for agent in agents
            ],
        )

    def live_bots(self, parent: Agent) -> list[Agent]:
        """A Parent Agent's live Bots. The caller has already resolved and authorized the parent."""
        return self.repository.find_live_bots(parent.id)

    def list_bots(self, agent_id: UUID, context: CurrentUserContext) -> list[AgentRead]:
        parent = self.authorization.require_visible(context, agent_id)
        read_scope = self.authorization.require_collection_scope(context, PermissionKey.AGENT_READ)
        bots, _ = self.repository.find_all_active(read_scope, AgentFilter(parent_agent_id=parent.id), None)
        return self._agent_reads(bots, read_scope, context)

    def _agent_reads(
        self,
        agents: list[Agent],
        read_scope: AuthorizationScope,
        context: CurrentUserContext,
    ) -> list[AgentRead]:
        allowed_actions = self.authorization.allowed_actions(context, agents)

        agent_ids = [a.id for a in agents]
        creators = self.repository.get_creators_for_agents(agent_ids, read_scope)
        activity_scope = self.authorization.authorization_scope(context, PermissionKey.ACTIVITY_READ)
        message_times = self.conversation_repository.latest_message_times_for_agents(agent_ids, activity_scope)
        call_times = self.activity_repository.latest_call_times_for_agents(agent_ids, activity_scope)
        secrets_by_agent = self.repository.get_secret_summaries_for_agents(agent_ids, read_scope)
        shared_credential_ids = list(
            {
                secret.shared_credential_id
                for secrets in secrets_by_agent.values()
                for secret in secrets
                if secret.shared_credential_id is not None
            }
        )
        shared_credential_names = self.shared_credential_repository.get_names_by_ids_and_org(
            shared_credential_ids, read_scope.organization_id
        )
        skills_by_agent = self.skill_repository.get_skills_for_agents_with_versions(agent_ids)
        assigned_skill_ids = list(
            {pinned.skill.id for agent_skills in skills_by_agent.values() for pinned in agent_skills}
        )
        latest_versions = self.skill_repository.get_latest_versions(assigned_skill_ids)
        source_update_skill_ids = self.skill_repository.get_source_update_skill_ids(latest_versions)
        configured_platform_keys = self.repository.get_active_communication_platforms_for_agents(agent_ids, read_scope)

        req_maps_by_agent = self.template_repository.get_required_skill_map_for_agents(agents)
        pin_info = self.template_repository.get_pinned_template_info_for_agents(agents)
        # Resolved once for the page. Every Agent in it belongs to the same
        # Organization, so resolving per row would be one query per row.
        effective_default_model = self.agent_settings_lookup.resolve_default_model(read_scope.organization_id)
        size_catalog = self.agent_sizes.catalog()
        storage_size_catalog = self.agent_storage_sizes.catalog()

        pending_mcp = self.mcp_servers.pending_restart_ids(
            [a.id for a in agents if a.status == AgentStatus.RUNNING], read_scope
        )
        return [
            self._build_agent_read(
                agent,
                secrets_by_agent.get(agent.id, []),
                skills_by_agent.get(agent.id, []),
                req_maps_by_agent.get(agent.id, {}),
                allowed_actions.get(agent.id, []),
                template_key=pin_info.get(agent.id, ("", 0, "shared", None))[0],
                template_version=pin_info.get(agent.id, ("", 0, "shared", None))[1],
                template_pin_type=(
                    AgentTemplatePinType.OVERRIDE
                    if pin_info.get(agent.id, ("", 0, "shared", None))[2] == "override"
                    else AgentTemplatePinType.SHARED
                ),
                override_version=pin_info.get(agent.id, ("", 0, "shared", None))[3],
                latest_versions=latest_versions,
                source_update_skill_ids=source_update_skill_ids,
                effective_default_model=effective_default_model,
                configured_platform_keys=configured_platform_keys.get(agent.id, []),
                creator=creators.get(agent.id),
                last_message_at=message_times.get(agent.id),
                last_call_at=call_times.get(agent.id),
                shared_credential_names=shared_credential_names,
                size_catalog=size_catalog,
                storage_size_catalog=storage_size_catalog,
                pending_mcp_servers=agent.id in pending_mcp,
            )
            for agent in agents
        ]

    def _decrypt_shared_credential(self, credential: SharedCredential) -> Any:
        try:
            content = decrypt_content(credential.provider, credential.content, self.config.agent_token_encryption_key)
            # Shared credentials saved before cloud IDs were stored for them have none.
            return _enrich_atlassian_content(content)
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Shared credential {credential.name!r} has stored "
                    f"{PROVIDER_DISPLAY_NAMES[credential.provider]} settings that are no longer valid "
                    f"({content_validation_problems(exc)}). Edit the shared credential and save it again."
                ),
            ) from exc

    def _shared_credentials_for_update(self, agent: Agent, data: AgentUpdate) -> list[SharedCredential]:
        """Validate source replacements before deleting the old credential binding."""
        removed = set(data.removed_secret_providers or [])
        manual = {
            SecretProvider(s.provider)
            for s in self.repository.get_secrets_for_agent(agent.id)
            if not s.shared_credential_id and SecretProvider(s.provider) not in removed
        }
        manual.update(item.provider for item in data.secrets or [])
        providers: set[str] = set()
        credentials: list[SharedCredential] = []
        for attach in data.shared_credentials or []:
            credential = self.shared_credential_repository.get_by_id_and_org(
                attach.shared_credential_id, agent.organization_id
            )
            if credential is None:
                raise HTTPException(
                    status_code=404, detail=f"Shared credential {attach.shared_credential_id} not found"
                )
            if credential.provider in manual:
                raise HTTPException(
                    status_code=400, detail=f"Provider {credential.provider} already has a manual credential"
                )
            if credential.provider in providers:
                raise HTTPException(
                    status_code=400, detail=f"Duplicate shared credential provider: {credential.provider}"
                )
            if agent.parent_agent_id is not None:
                _refuse_openclaw_bot_firecrawl(agent.agent_type, {credential.provider})
            providers.add(credential.provider)
            credentials.append(credential)
        return credentials

    def update_agent(
        self, agent_id: UUID, data: AgentUpdate, context: CurrentUserContext, *, custom_api: CustomApiService
    ) -> AgentRead:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        if data.restart:
            refuse_on_bot(agent)
        if data.restart or data.policies or data.custom_api is not None:
            if _CREDENTIAL_FIELDS & data.model_fields_set or data.policies or data.custom_api is not None:
                self.authorization.require_action_for_visible(context, agent, PermissionKey.AGENT_SECRET_MANAGE)
            if data.restart:
                self.authorization.require_action_for_visible(context, agent, PermissionKey.AGENT_LIFECYCLE_MANAGE)
            self.restore_points.reconcile_agent(agent_id)
        with self.repository.lifecycle_lock(agent_id) as acquired:
            if not acquired:
                raise HTTPException(409, "An Agent lifecycle operation is already in progress")
            read = self._update_agent_locked(agent_id, data, context, custom_api=custom_api)
            self.selection.apply_parent_settings_to_bots(agent_id, data.model_dump(exclude_unset=True))
            return read

    def _refuse_bot_setting_changes(self, agent: Agent, updated: Mapping[str, Any]) -> None:
        if agent.parent_agent_id is None or agent.agent_type != AgentType.HERMES:
            return
        if "max_turns" in updated and updated["max_turns"] != agent.max_turns:
            raise HTTPException(status.HTTP_409_CONFLICT, "A Bot's turn limit is set on its Parent Agent")
        approval_mode = updated.get("approval_mode")
        if approval_mode is not None and (approval_mode == CommandApprovalMode.MANUAL) != (
            self.pod_of(agent).approval_mode == CommandApprovalMode.MANUAL
        ):
            raise _manual_mixing_refused()

    def _update_agent_locked(
        self,
        agent_id: UUID,
        data: AgentUpdate,
        context: CurrentUserContext,
        *,
        custom_api: CustomApiService,
    ) -> AgentRead:
        org_id = self._org_id(context)
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        updated = data.model_dump(exclude_unset=True)
        model_pool_lock: Callable[[Session], None] | None = None
        if _CREDENTIAL_FIELDS & updated.keys() or data.policies or data.custom_api is not None:
            self.authorization.require_action_for_visible(context, agent, PermissionKey.AGENT_SECRET_MANAGE)
        if data.custom_api is not None and data.custom_api.creates:
            self.usage.check(org_id, UsageAction.ADD_INTEGRATION)

        if agent.status == AgentStatus.RUNNING and not data.restart:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Agent {agent_id} must be stopped before updating",
            )

        self._refuse_bot_setting_changes(agent, updated)
        if agent.parent_agent_id is not None:
            _refuse_openclaw_bot_firecrawl(agent.agent_type, {item.provider.value for item in data.secrets or []})

        if data.restart or data.policies or data.custom_api is not None:
            _refuse_during_managed_update(agent)
            refuse_during_storage_move(agent)
            if self.restore_points.has_blocking_operation(agent_id):
                raise HTTPException(409, "An Agent restore operation is in progress")
        if data.restart:
            self.authorization.require_action_for_visible(context, agent, PermissionKey.AGENT_LIFECYCLE_MANAGE)

        if SecretProvider.SHAREPOINT in (data.removed_secret_providers or []):
            self._refuse_forgetting_granted_sites(agent.id)

        if "verbose_mode" in updated:
            self._ensure_verbose_mode_supported(agent.agent_type, updated["verbose_mode"])

        if "max_turns" in updated:
            self._ensure_max_turns_supported(agent.agent_type, updated["max_turns"])

        # Validate every requested skill pin before mutating the Agent, its
        # template pin, or any attached credential.
        current_skill_rows = self.repository.get_skills_for_agent(agent.id)
        current_skill_ids = {row.skill_id for row in current_skill_rows}
        if set(data.skill_ids) - current_skill_ids:
            self.usage.check(org_id, UsageAction.CUSTOMIZE_AGENT)
        resolved_skill_pins = self._resolve_skill_pins(
            data.skill_ids,
            data.skill_versions,
            current_skill_ids,
            data.removed_skill_ids,
            org_id,
            agent.id,
        )

        # Re-pin the agent to a different template (key, version). The model
        # validator guarantees both keys appear together.
        effective_template = None
        if "template_key" in updated:
            effective_template = self.template_repository.resolve_template(
                org_id, updated["template_key"], updated["template_version"]
            )
            if effective_template is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=(f"Template {updated['template_key']} v{updated['template_version']} not found"),
                )
            self._check_template_usage(org_id, UsageAction.REPIN_AGENT, effective_template, agent.agent_type)
            self._set_pin(agent, effective_template)

        if "name" in updated:
            agent.name = updated["name"]

        if "model" in updated:
            self._ensure_model_allowed(updated["model"], org_id)
            self.selection.ensure_model_on_pool(agent, updated["model"], org_id)
            model_pool_lock = self.selection.model_pool_lock(agent, updated["model"], org_id)
            # An explicit null (or empty string) clears the override and returns the
            # Agent to its Organization's default. The column is non-nullable, so the
            # sentinel is "", never None.
            agent.model = updated["model"] or ""

        if "approval_mode" in updated:
            agent.approval_mode = updated["approval_mode"]

        if "verbose_mode" in updated:
            agent.verbose_mode = updated["verbose_mode"]

        if "max_turns" in updated:
            # Nullable column: null is the Agent returning to the platform default.
            agent.max_turns = updated["max_turns"]

        # Validate skill changes against the effective template's required skills
        if effective_template is None:
            effective_template = self.template_repository.get_pinned_template(agent)
        required_map = (
            self.template_repository.get_required_skill_map_for(effective_template) if effective_template else {}
        )
        if required_map:
            standalone_ids, required_groups = split_requirements(required_map)
            existing_skill_ids = current_skill_ids
            effective_skill_ids = (existing_skill_ids | set(data.skill_ids)) - set(data.removed_skill_ids)
            # Block removal of required skills.
            if data.removed_skill_ids:
                blocked = standalone_ids & set(data.removed_skill_ids)
                if blocked:
                    blocked_skills = self.skill_repository.get_many_by_ids(list(blocked))
                    names = ", ".join(s.name for s in blocked_skills)
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Cannot remove skills required by the template: {names}",
                    )
                for group_key in sorted(required_groups):
                    members = required_groups[group_key]
                    # Only block if the group had an assigned member before this
                    # update; this grandfathers agents whose pinned template
                    # gained the group after they were created (e.g. via an
                    # in-place predefined-template reseed), and permits swapping
                    # one member for another in the same request.
                    if (members & existing_skill_ids) and not (members & effective_skill_ids):
                        names = sorted(s.name for s in self.skill_repository.get_many_by_ids(list(members)))
                        raise HTTPException(
                            status_code=status.HTTP_409_CONFLICT,
                            detail=("At least one of these template-required skills must remain: " + ", ".join(names)),
                        )
            # When re-pinning, validate that required skills will be present.
            if "template_key" in updated:
                if standalone_ids - effective_skill_ids:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Required template skills must be included in skill_ids",
                    )
                for group_key in sorted(required_groups):
                    members = required_groups[group_key]
                    if not (members & effective_skill_ids):
                        names = sorted(s.name for s in self.skill_repository.get_many_by_ids(list(members)))
                        raise HTTPException(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            detail=(
                                "At least one of these template skills must be included in skill_ids: "
                                + ", ".join(names)
                            ),
                        )

            if "template_key" in updated or data.skill_ids or data.skill_versions or data.removed_skill_ids:
                effective_pins = {row.skill_id: row.pinned_version for row in current_skill_rows}
                effective_pins.update({pin.skill_id: pin.version for pin in resolved_skill_pins})
                for skill_id in data.removed_skill_ids:
                    effective_pins.pop(skill_id, None)
                self._validate_required_skill_versions(required_map, effective_pins)

        # Validate skills accessibility and secret coverage
        if data.skill_ids or data.removed_secret_providers:
            self._validate_skill_update(agent, data, org_id)

        changes = custom_api._prepare_changes(agent_id, data.custom_api, context) if data.custom_api is not None else []
        policies = {policy.provider: policy.isolated for policy in data.policies}
        try:
            for provider, isolated in policies.items():
                select_egress_mode(provider, isolated=isolated)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        secret_actor = resolve_actor_identity(context, org_id)
        secret_actor_display = context.user.full_name or context.user.email
        secret_delivery_ids: list[UUID] = []
        shared_upserts = self._shared_credentials_for_update(agent, data) if data.shared_credentials else []
        replaced_by_shared = {credential.provider for credential in shared_upserts}

        # Validate every added or replaced credential before touching the DB, so a
        # validation failure never leaves already-deleted secrets permanently gone.
        # Credentials set here are live-validated the same way as on create: an
        # Agent's credential settings save through this path, and a key that only
        # passes the schema would otherwise first fail in the Agent's conversation.
        manual_upserts = [
            (item, _enrich_atlassian_content(validate_content(item.provider, item.content), refresh=True))
            for item in data.secrets or []
        ]
        credential_overrides = {item.provider: content for item, content in manual_upserts}
        for credential in shared_upserts:
            credential_overrides[SecretProvider(credential.provider)] = self._decrypt_shared_credential(credential)
        if credential_overrides.keys() - {
            SecretProvider(secret.provider) for secret in self.repository.get_secrets_for_agent(agent_id)
        }:
            self.usage.check(org_id, UsageAction.ADD_INTEGRATION)
        for provider, content in credential_overrides.items():
            try:
                self._validate_live_integration(provider, content)
            except HTTPException as exc:
                if not (data.restart or data.policies or data.custom_api is not None):
                    raise
                # This error can only occur before any writes or runtime teardown.
                raise HTTPException(
                    exc.status_code,
                    detail={
                        "code": "INTEGRATION_VALIDATION_FAILED",
                        "provider": provider.value,
                        "message": f"{PROVIDER_DISPLAY_NAMES[provider]}: {exc.detail}"
                        if exc.status_code == 400
                        else exc.detail,
                    },
                ) from exc
        if data.restart or data.policies or changes:
            stored_providers = {
                SecretProvider(secret.provider) for secret in self.repository.get_secrets_for_agent(agent_id)
            }
            providers = (stored_providers - set(data.removed_secret_providers or [])) | credential_overrides.keys()
            effective_policies = {
                provider: default_isolation(provider) for provider in credential_overrides.keys() - stored_providers
            }
            effective_policies.update(policies)
            if self.config.agent_firecrawl_api_key and self.config.agent_firecrawl_base_url:
                providers.add(SecretProvider.FIRECRAWL)
            if policies.keys() - providers:
                raise HTTPException(404, "Integration not configured")
            try:
                self._provision_and_start(
                    agent,
                    preflight=True,
                    credential_overrides=credential_overrides,
                    removed_providers=data.removed_secret_providers or (),
                    isolation_overrides=effective_policies,
                    custom_api_overrides={
                        row.id: None if operation == "deleted" else row for row, operation in changes
                    },
                )
            except ValueError, TypeError:
                raise HTTPException(400, "Invalid integration runtime configuration") from None

            if agent.status == AgentStatus.RUNNING:
                self._observe_integration_readiness(agent)
                agent = self._stop_agent_unchecked(agent, secret_actor)
            elif agent.status == AgentStatus.ERROR and data.restart:
                name = f"agent-{agent_id}"
                self.k8s.delete_deployment(name, self.config.k8s_namespace)
                self.k8s.wait_for_termination(name, self.config.k8s_namespace)
                self.credential_gateway.revoke_for_agent(agent_id, agent.organization_id)

        # Integration secrets: platform-independent. Remove first, then upsert
        # (the AgentUpdate validator already forbids a provider in both lists).
        if "removed_secret_providers" in updated or "secrets" in updated:
            key = self.config.agent_token_encryption_key
            upserts: list[tuple[AgentSecretCreate, str]] = [
                (item, encrypt_content(content, key)) for item, content in manual_upserts
            ]
            for provider in updated.get("removed_secret_providers") or []:
                if provider in replaced_by_shared:
                    # An explicitly requested source swap updates the same binding
                    # below, preserving its policy in the credential/event transaction.
                    continue
                secret_delivery_ids += self.repository.delete_secret_with_event(
                    agent.id,
                    provider,
                    organization_id=org_id,
                    agent_name=agent.name,
                    actor=secret_actor,
                    actor_display=secret_actor_display,
                )
            for item, encrypted in upserts:
                existing = self.repository.get_secret(agent.id, item.provider)
                if existing:
                    existing.content = encrypted
                    existing.shared_credential_id = None
                    existing.secret_name = PROVIDER_DISPLAY_NAMES[item.provider]
                    secret_delivery_ids += self.repository.save_secret_with_event(
                        existing,
                        event_name=AGENT_SECRET_UPDATED,
                        organization_id=org_id,
                        agent_name=agent.name,
                        actor=secret_actor,
                        actor_display=secret_actor_display,
                    )
                else:
                    secret = AgentSecret(
                        agent_id=agent.id,
                        provider=item.provider,
                        secret_name=PROVIDER_DISPLAY_NAMES[item.provider],
                        content=encrypted,
                    )
                    secret_delivery_ids += self.repository.save_secret_with_event(
                        secret,
                        event_name=AGENT_SECRET_ADDED,
                        organization_id=org_id,
                        agent_name=agent.name,
                        actor=secret_actor,
                        actor_display=secret_actor_display,
                    )

        # Shared credential attachments
        if "shared_credentials" in updated:
            for shared_cred in shared_upserts:
                existing = self.repository.get_secret(agent.id, shared_cred.provider)
                if existing:
                    existing.content = None
                    existing.shared_credential_id = shared_cred.id
                    existing.secret_name = shared_cred.name
                    secret_delivery_ids += self.repository.save_secret_with_event(
                        existing,
                        event_name=AGENT_SECRET_UPDATED,
                        organization_id=org_id,
                        agent_name=agent.name,
                        actor=secret_actor,
                        actor_display=secret_actor_display,
                    )
                else:
                    secret = AgentSecret(
                        agent_id=agent.id,
                        provider=shared_cred.provider,
                        secret_name=shared_cred.name,
                        content=None,
                        shared_credential_id=shared_cred.id,
                    )
                    secret_delivery_ids += self.repository.save_secret_with_event(
                        secret,
                        event_name=AGENT_SECRET_ADDED,
                        organization_id=org_id,
                        agent_name=agent.name,
                        actor=secret_actor,
                        actor_display=secret_actor_display,
                    )

        # Apply skill changes (pins were preflighted before persistence above)
        for skill_id in data.removed_skill_ids:
            self.repository.remove_skill(agent.id, skill_id)
        for pin in resolved_skill_pins:
            if pin.skill_id in current_skill_ids:
                self.repository.re_pin_skill(agent.id, pin.skill_id, pin.version)
            else:
                self.repository.add_skill(agent.id, pin.skill_id, pinned_version=pin.version)

        update_result = self.repository.update_scalar_fields_with_event(
            agent, actor=secret_actor, actor_display=secret_actor_display, in_transaction=model_pool_lock
        )
        try:
            if changes:
                secret_delivery_ids += custom_api.repository.mutate_many_with_events(
                    changes, secret_actor, secret_actor_display
                )
        except IntegrityError:
            raise HTTPException(409, "A connection identifier is already in use") from None
        for provider, isolated in policies.items():
            source = "agent_secret" if self.repository.get_secret(agent_id, provider) else "platform_default"
            secret_delivery_ids += self.integrations.set_policy(
                agent_id, provider, isolated, source, actor=secret_actor, actor_display=secret_actor_display
            )
        self.event_delivery_dispatcher.enqueue_immediate(update_result.delivery_ids + secret_delivery_ids)
        agent = update_result.agent
        if data.restart:
            agent = self._start_agent_unchecked(agent, secret_actor)
        return self._get_agent_read(agent, context)

    def start_agent(self, agent_id: UUID, context: CurrentUserContext) -> AgentRead:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_LIFECYCLE_MANAGE)
        refuse_on_bot(agent)
        actor = resolve_actor_identity(context, agent.organization_id)
        # Complete deferred replay before taking the lock it also needs. The
        # check under the lock still catches any newly started restore.
        self.restore_points.reconcile_agent(agent.id)
        with self.repository.lifecycle_lock(agent.id) as acquired:
            if not acquired:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Agent {agent_id} has a lifecycle operation already in progress",
                )
            # Re-read status now that we hold the lock: it may have changed since
            # the caller's copy was loaded above.
            current = self.repository.get_by_id(agent.id)
            if current is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent_id} not found")
            _refuse_during_managed_update(current)
            refuse_during_storage_move(current)
            if self.restore_points.has_blocking_operation(current.id):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=RESTORE_POINT_IN_FLIGHT_DETAIL,
                )
            started = self._start_agent_unchecked(current, actor)
            if started.managed_update_outcome == ManagedUpdateOutcome.BACKUP_FAILED:
                # Updating without a backup is offered only while the Agent is still as the
                # failed backup left it. Once the user runs it, the volume holds newer data
                # with no backup, so a later stop must not bring the offer back.
                self.repository.clear_backup_failed_outcome(started.id)
                started = self.repository.get_by_id(started.id) or started
        return self._get_agent_read(started, context)

    def _native_connection_configuration(
        self,
        agent_id: UUID,
        platform_key: str,
    ) -> _NativeConnectionConfiguration | None:
        """Load an enabled Connection configured for native runtime transport."""
        if platform_key not in NATIVE_PLATFORM_KEYS:
            return None
        connection = self.connection_repository.get_active_by_platform_key(agent_id, platform_key)
        if connection is None or not connection.enabled:
            return None
        credentials = json.loads(
            decrypt_token(connection.credentials_encrypted, self.config.agent_token_encryption_key)
        )
        return _NativeConnectionConfiguration(settings=connection.settings, credentials=credentials)

    def _agentbarn_telegram_runtime(self, agent_id: UUID) -> AgentBarnTelegramRuntime | None:
        """Runtime settings for an enabled Agent Barn Telegram Connection.

        The runtime gets a stand-in token and the proxy's address; the shared
        bot's real token is only ever sent to Telegram, by the Communications process.
        """
        bot_token = self.config.agentbarn_telegram_bot_token.strip()
        if not bot_token or not self.config.agentbarn_telegram_bot_username.strip():
            return None
        connection = self.connection_repository.get_active_by_platform_key(agent_id, "agentbarn_telegram")
        if connection is None or not connection.enabled:
            return None
        # Created on the Agent's first start with this Connection and kept after
        # that, so a restarted pod presents the same credentials.
        connection_secret = self.agentbarn_telegram_secrets.runtime_secret(connection.id, create=True)
        assert connection_secret is not None
        return AgentBarnTelegramRuntime(
            api_root=f"{self.config.communications_base_url.rstrip('/')}/telegram/{connection.id}",
            api_token=runtime_api_token(connection_secret, bot_token),
            webhook_secret=runtime_webhook_secret(connection_secret),
            webhook_url=self.config.agentbarn_telegram_runtime_webhook_url.format(
                agent_id=agent_id, namespace=self.config.k8s_namespace
            ),
        )

    def _native_slack_connection(self, agent_id: UUID) -> tuple[dict, dict, ConversationLocation | None] | None:
        """The settings, credentials, and resolved home channel of a native Slack Connection."""
        connection = self._native_connection_configuration(agent_id, "slack")
        if connection is None:
            return None
        home_channel = None
        target = connection.settings.get("default_delivery_target")
        if target:
            plugin = self.plugins.require("slack")
            try:
                # Resolve the native home target through the Connection recipient policy.
                home_channel = plugin.resolve_outbound_target(
                    plugin.settings_model.model_validate(connection.settings),
                    plugin.credentials_model.model_validate(connection.credentials),
                    OutboundTargetRequest.model_validate(target),
                ).location
            except Exception as exc:
                # A stale target must not block the Agent from starting.
                logger.warning("Slack default delivery target for agent %s not resolved (%s)", agent_id, exc)
        return connection.settings, connection.credentials, home_channel

    def _start_agent_unchecked(self, agent: Agent, actor: ActorIdentity) -> Agent:
        """Start a known Agent after its caller has established authority."""
        if agent.suspended_at is not None:
            raise AgentSuspended(agent.suspension_reason)
        if agent.quarantined_at is not None:
            raise AgentQuarantined()
        begun = dt.datetime.now(dt.UTC)
        try:
            self._provision_and_start(agent, preflight=True)
            previous_status = self._provision_and_start(agent)
        except AgentProvisioningPrecondition:
            raise
        except Exception as exc:
            logger.exception("Failed to start agent %s", agent.id)
            raise self._record_provisioning_failure(agent, exc) from exc
        try:
            started = self._persist_started(agent, actor, previous_status)
        except AgentProvisioningPrecondition:
            self._undo_start(agent)
            raise
        except _AgentDeletedDuringStart:
            self._remove_start_of_deleted_agent(agent)
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent.id} not found") from None
        self._sync_started_key_models(started)
        # A suspension or quarantine recorded while it started couldn't stop it, since this
        # start held the lifecycle lock; the row read under the start's write has it, so stop
        # it now.
        if started.held and started.status == AgentStatus.RUNNING:
            return self._stop_agent_unchecked(started, actor)
        # Likewise a native Connection suspended while it started may be in its runtime's
        # configuration, so it starts again without it.
        if started.status == AgentStatus.RUNNING and self.repository.native_connection_suspended_since(
            started.id, begun
        ):
            return self._start_agent_unchecked(self._stop_agent_unchecked(started, actor), actor)
        return started

    def _undo_start(self, agent: Agent) -> None:
        """Remove a start's runtime whose save was refused, leaving the Agent's row as it was and its
        Bots stopped."""
        name = f"agent-{agent.id}"
        ns = self.config.k8s_namespace
        try:
            self.k8s.delete_deployment(name, ns)
            self.k8s.wait_for_termination(name, ns)
            self.k8s.delete_config_map(name, ns)
            self.k8s.delete_secret(name, ns)
            self.credential_gateway.revoke_for_agent(agent.id, agent.organization_id)
            if agent.parent_agent_id is None:
                self._stop_bots(agent)
            self.integrations.set_state(agent.id, "stopped")
        except Exception:
            logger.exception("Could not remove the runtime of agent %s after its start was refused", agent.id)

    def _remove_start_of_deleted_agent(self, agent: Agent) -> None:
        """Remove everything a start made for an Agent deleted while it started.

        Every removal is tried even when an earlier one fails. The volume holds the Agent's
        data, so it goes only once a second read confirms the row is deleted or absent; a
        failed read, or a live row, keeps it.
        """
        name = f"agent-{agent.id}"
        ns = self.config.k8s_namespace

        def attempt(what: str, action: Callable[..., object], *args: object) -> None:
            try:
                action(*args)
            except Exception:
                logger.exception("Could not remove the %s of deleted agent %s after its start", what, agent.id)

        attempt("Deployment", self.k8s.delete_deployment, name, ns)
        attempt("Service", self.k8s.delete_service, name, ns)
        attempt("ConfigMap", self.k8s.delete_config_map, name, ns)
        attempt("Secret", self.k8s.delete_secret, name, ns)
        attempt("gateway credentials", self.credential_gateway.revoke_for_agent, agent.id, agent.organization_id)
        if agent.parent_agent_id is None:
            bots: list[Agent] = []
            try:
                bots = [*self.repository.find_live_bots(agent.id), *self.repository.find_deleted_bots(agent.id)]
            except Exception:
                logger.exception("Could not list the bots of deleted agent %s after its start", agent.id)
            for bot in bots:
                attempt("bot ConfigMap", self.k8s.delete_config_map, f"agent-{bot.id}", ns)
                attempt("bot Secret", self.k8s.delete_secret, f"agent-{bot.id}", ns)
                attempt(
                    "bot gateway credentials", self.credential_gateway.revoke_for_agent, bot.id, bot.organization_id
                )

        try:
            gone = self.repository.get_by_id(agent.id) is None
        except Exception:
            logger.exception("Could not confirm that agent %s is deleted; its volume is kept", agent.id)
            return
        if not gone:
            logger.warning("Agent %s is still live after its start found it deleted; its volume is kept", agent.id)
            return
        attempt("volume", self.k8s.delete_pvc, name, ns)

    def _save_failure(self, agent: Agent) -> None:
        pod = self.repository.get_by_id(pod_agent_id(agent))
        in_operation = pod is not None and (managed_update_in_flight(pod) or storage_move_unfinished(pod))
        self.event_delivery_dispatcher.enqueue_immediate(
            self.repository.save_with_failure_event(agent, report=not in_operation)
        )

    def _record_provisioning_failure(
        self, agent: Agent, cause: Exception | NormalizedAgentProvisioningError
    ) -> HTTPException:
        """Persist a sanitized failure on the Agent and build the error to raise.

        The full exception is already in the logs; only the normalized form is
        persisted or returned, so no cluster text reaches a client.
        """
        try:
            self.k8s.delete_deployment(f"agent-{agent.id}", self.config.k8s_namespace)
            self.k8s.wait_for_termination(f"agent-{agent.id}", self.config.k8s_namespace)
        except Exception:
            logger.exception("Could not terminate failed runtime for agent %s", agent.id)
        self.integrations.set_state(agent.id, "failed")
        self.credential_gateway.revoke_for_agent(agent.id, agent.organization_id)
        if isinstance(cause, NormalizedAgentProvisioningError):
            normalized = cause
        elif isinstance(cause, ModelUnavailable):
            normalized = model_unavailable_failure()
        else:
            normalized = normalize_agent_provisioning_error(cause)
        _set_failure(agent, normalized)
        try:
            self._save_failure(agent)
        except Exception:
            # A database fault is one of the things that lands here, and it would
            # raise again on this write. The caller still gets the classified cause.
            logger.exception("Could not record the provisioning failure for agent %s", agent.id)
        if agent.parent_agent_id is None:
            try:
                self._fail_bots(agent)
            except Exception:
                logger.exception("Could not fail the bots of agent %s", agent.id)
        return HTTPException(
            status_code=_PROVISIONING_FAILURE_STATUS.get(
                normalized.category,
                status.HTTP_500_INTERNAL_SERVER_ERROR,
            ),
            detail=_provisioning_error_dto(normalized).model_dump(mode="json"),
        )

    def _platform_pin_for(self, agent: Agent) -> str:
        """The platform-wide runtime image the Agent's flavor is pinned to."""
        return self.config.hermes_image if agent.agent_type == AgentType.HERMES else self.config.openclaw_image

    def _effective_runtime_image(self, agent: Agent) -> str:
        """The image this Agent starts on: its own pin, else the platform pin."""
        return agent.pinned_runtime_image or self._platform_pin_for(agent)

    def _provision_and_start(
        self,
        agent: Agent,
        *,
        preflight: bool = False,
        isolation_overrides: Mapping[SecretProvider, bool] | None = None,
        custom_api_overrides: Mapping[UUID, CustomApiConnection | None] | None = None,
        credential_overrides: Mapping[SecretProvider, Any] | None = None,
        removed_providers: Collection[SecretProvider] = (),
    ) -> str:
        """Build and create the Agent's Kubernetes resources. Returns its previous status."""
        ns = self.config.k8s_namespace
        name = f"agent-{agent.id}"
        if not preflight and agent.parent_agent_id is None:
            if agent.status == AgentStatus.RUNNING:
                raise AgentProvisioningPrecondition(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Agent {agent.id} is already running",
                )
            # Reconcile stale workloads before rotating any machine authorization.
            self.k8s.delete_deployment(name, ns)
            self.k8s.wait_for_termination(name, ns)
        assembled_bots: list[tuple[Agent, _AssembledAgent]] = []
        deleted_bots: list[Agent] = []
        if not preflight and agent.parent_agent_id is None:
            deleted_bots = self.repository.find_deleted_bots(agent.id)
            for bot in self.repository.find_live_bots(agent.id):
                if bot.held:
                    continue
                try:
                    assembled_bots.append((bot, self._assemble_agent(bot)))
                except Exception as exc:
                    logger.exception("Failed to assemble bot %s", bot.id)
                    self._record_provisioning_failure(bot, exc)
        assembled = self._assemble_agent(
            agent,
            preflight=preflight,
            isolation_overrides=isolation_overrides,
            custom_api_overrides=custom_api_overrides,
            credential_overrides=credential_overrides,
            removed_providers=removed_providers,
            bots=assembled_bots,
            deleted_bot_ids=[bot.id for bot in deleted_bots],
        )
        if preflight:
            return assembled.previous_status
        assert assembled.runtime is not None
        self.key_models.sync(agent, assembled.effective_model)
        synced_bots: list[tuple[Agent, _AssembledAgent]] = []
        for bot, bot_assembled in assembled_bots:
            try:
                self.key_models.sync(bot, bot_assembled.effective_model)
                synced_bots.append((bot, bot_assembled))
            except Exception as exc:
                logger.exception("Failed to set the key models of bot %s", bot.id)
                self._record_provisioning_failure(bot, exc)
        assembled_bots = synced_bots

        # Failures here are recorded and normalized by _start_agent_unchecked, which
        # wraps this whole method rather than only the cluster calls.
        self.k8s.delete_config_map(name, ns)
        self.k8s.delete_secret(name, ns)
        self.k8s.create_config_map(ns, assembled.config_map)
        self.k8s.create_secret(ns, assembled.secret)
        created_bots: list[tuple[Agent, _AssembledAgent]] = []
        for bot, bot_assembled in assembled_bots:
            try:
                self.k8s.delete_config_map(f"agent-{bot.id}", ns)
                self.k8s.delete_secret(f"agent-{bot.id}", ns)
                self.k8s.create_config_map(ns, bot_assembled.config_map)
                self.k8s.create_secret(ns, bot_assembled.secret)
                created_bots.append((bot, bot_assembled))
            except Exception as exc:
                logger.exception("Failed to create runtime resources for bot %s", bot.id)
                self._record_provisioning_failure(bot, exc)
        self._ensure_volume(agent, ns)
        self.k8s.create_service(ns, assembled.service)
        self.k8s.create_deployment(ns, assembled.deployment)
        self._record_started(agent, assembled)
        for bot, bot_assembled in created_bots:
            self._record_started(bot, bot_assembled)
            self.repository.save(bot)
            self._sync_started_key_models(bot)
        return assembled.previous_status

    def _ensure_volume(self, agent: Agent, ns: str) -> None:
        """Create the Agent's volume at its storage size, or enlarge the one it has.

        A volume only grows: one already larger is left as it is. Storage that cannot grow
        (local-path) refuses the enlargement, and the Agent starts on the volume it has,
        since its data is there. `provisioned_storage_bytes` records what the volume asks
        for afterwards, which is what the growth rule reads; it is left alone when the
        claim's size cannot be read.
        """
        size = self.agent_storage_sizes.resolve(agent.agent_storage_size_id)
        claim = self.k8s.create_pvc(
            ns,
            build_pvc(
                agent.id,
                agent.organization_id,
                ns,
                self.config.storage_class or None,
                storage=storage_quantity(size),
            ),
        )
        provisioned = _requested_storage_bytes(claim)
        if provisioned is None:
            logger.warning("Could not read the storage requested by the volume of agent %s", agent.id)
            return
        if provisioned < size.storage_bytes:
            try:
                self.k8s.resize_pvc(f"agent-{agent.id}", ns, storage_quantity(size))
                provisioned = size.storage_bytes
            except (ApiException, HTTPError) as exc:
                # Refused (ApiException) or not answered in time (urllib3): either way the
                # Agent starts on the volume it has rather than failing its start.
                logger.warning(
                    "The storage of agent %s could not grow from %s to %s bytes (%s); it keeps its volume",
                    agent.id,
                    provisioned,
                    size.storage_bytes,
                    getattr(exc, "status", None) or type(exc).__name__,
                )
        agent.provisioned_storage_bytes = provisioned

    def _sync_started_key_models(self, agent: Agent) -> None:
        try:
            self.key_models.sync(agent)
        except Exception:
            logger.exception("Failed to set the key models of agent %s after its start", agent.id)

    def _record_started(self, agent: Agent, assembled: _AssembledAgent) -> None:
        assert assembled.runtime is not None
        self.integrations.set_state(agent.id, "provisioned", assembled.runtime.generation)

        agent.status = AgentStatus.RUNNING
        agent.last_error = None
        agent.last_error_code = None
        agent.last_error_detail = None
        agent.unready_since = None
        agent.crashed_since = None
        agent.failure_emailed_at = None
        # Pin what this pod was started on. The runtime reads its config once, so this
        # is the model it serves until someone restarts it — however the Organization
        # default moves in the meantime.
        agent.running_model = assembled.effective_model
        # Likewise the resources, so a size changed while it runs reads as pending.
        agent.running_resources = size_resources(assembled.size)
        # And the browser, so turning it on or off while it runs reads as pending.
        agent.running_browser = assembled.browser
        # And the listen-in tools, so a change made while it runs reads as pending.
        agent.running_listen_in_tools = running_listen_in_tools(assembled.listen_in_allowed_tools)
        agent.running_agents_md_chars = len(assembled.config_map.data["AGENTS.md"])
        agent.running_runtime_image = self._effective_runtime_image(agent)
        agent.running_runtime_manifest = runtime_snapshot(agent.agent_type)
        agent.running_config_version = None
        agent.running_config_digest = ""
        agent.ingest_key_encrypted = encrypt_token(assembled.ingest_key, self.config.agent_token_encryption_key)
        agent.memory_key_hash = (
            hashlib.sha256(assembled.memory_key.encode()).hexdigest() if assembled.memory_key else None
        )
        agent.communication_key_encrypted = encrypt_token(
            assembled.communication_key,
            self.config.agent_token_encryption_key,
        )

    def _assemble_agent(
        self,
        agent: Agent,
        *,
        preflight: bool = False,
        isolation_overrides: Mapping[SecretProvider, bool] | None = None,
        custom_api_overrides: Mapping[UUID, CustomApiConnection | None] | None = None,
        credential_overrides: Mapping[SecretProvider, Any] | None = None,
        removed_providers: Collection[SecretProvider] = (),
        bots: Sequence[tuple[Agent, _AssembledAgent]] = (),
        deleted_bot_ids: Sequence[UUID] = (),
    ) -> _AssembledAgent:
        agent_id = agent.id
        org_id = agent.organization_id
        # Stamped as Service labels for monitoring; resolved here (not in the
        # route) so every start path labels agents consistently.
        org_name = self.organization_lookup.get_name(org_id)

        previous_status = agent.status.value
        template = self.template_repository.get_pinned_template(agent)
        if template is None:
            raise AgentProvisioningPrecondition(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Agent {agent_id} has no pinned template",
            )
        # Placeholders are kept raw in storage and rendered at seed time.
        rendered = render_template(template, agent.name)
        ns = self.config.k8s_namespace

        litellm_key = (
            decrypt_token(agent.litellm_key_encrypted, self.config.agent_token_encryption_key)
            if agent.litellm_key_encrypted
            else ""
        )
        effective_model = agent.model or self.agent_settings_lookup.resolve_default_model(org_id)
        # The runtime dials this and the in-pod proxy listens on it. Both come from
        # AGENT_LLM_PROXY_PORT below so they cannot drift apart: setting the port
        # without moving the URL would fail every model call with connection refused.
        llm_proxy_url = f"http://localhost:{AGENT_LLM_PROXY_PORT}"

        # Re-check the allowlist at start time, not just create/update: the org's
        # allowlist can change after the agent was created, and a model that was
        # valid then may no longer be permitted now.
        #
        # Only an explicit override is re-checked. An Agent that inherits is running
        # the Organization's policy rather than a user's choice: when the Organization
        # set its own default, the allowlist invariant already keeps that model inside
        # the list, and when it did not, the model is the platform default the
        # Organization has no way to police. Failing the start in either case would
        # punish the Agent for a decision nobody made about it.
        if agent.model:
            allowed_models = self.organization_lookup.get_allowed_models(org_id)
            if allowed_models is None or not is_model_allowed(agent.model, allowed_models):
                raise AgentProvisioningPrecondition(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Model '{agent.model}' is no longer in the organization's allowed model list",
                )
        self._require_pool_to_start(org_id, lambda: self.llm_provider_access.check_models([effective_model], org_id))

        # Bots run in their parent's pod and share its proxy settings.
        network_access = (
            NetworkAccessMode.OFF if preflight or agent.parent_agent_id is not None else self.egress.mode(org_id)
        )
        proxy_env_names = () if network_access == NetworkAccessMode.OFF else PROXY_ENVIRONMENT_NAMES

        runtime_api_key = secrets.token_urlsafe(32)
        runtime_teams = self._native_connection_configuration(agent.id, "teams")
        agentbarn_telegram = self._agentbarn_telegram_runtime(agent.id)
        service = build_service(
            agent.id,
            org_id,
            ns,
            include_webhook_port=runtime_teams is not None,
            include_telegram_webhook_port=agentbarn_telegram is not None,
            org_name=org_name,
            agent_name=agent.name,
            bot_slots=[bot.bot_slot for bot, _ in bots if bot.bot_slot is not None],
        )
        # The agent container's CPU and memory: the Agent's Agent Size, or the default when
        # it has none, read at every start so a changed size reaches the Agent the next time
        # it starts.
        size = self.agent_sizes.resolve(agent.agent_size_id)
        # Read at every start too, against the size it starts on and the storage size it gets.
        # A Bot shares its parent's pod and has no setting of its own.
        browser = browser_applies(
            agent.agent_type,
            agent.browser_enabled,
            size,
            self.agent_storage_sizes.resolve(agent.agent_storage_size_id),
        )
        # The tools listen-in turns may use. A Bot has no setting of its own: all of its tools.
        listen_in_allowed_tools = agent.listen_in_allowed_tools if agent.parent_agent_id is None else None
        resources = container_resources(
            cpu_request_millicores=size.cpu_request_millicores,
            cpu_limit_millicores=size.cpu_limit_millicores,
            memory_request_bytes=size.memory_request_bytes,
            memory_limit_bytes=size.memory_limit_bytes,
        )
        if agent.agent_type == AgentType.HERMES:
            overlay = None
            native_slack = self._native_slack_connection(agent.id)
            native_discord = self._native_connection_configuration(agent.id, "discord")
            native_telegram = self._native_connection_configuration(agent.id, "telegram")
            native_whatsapp = self._native_connection_configuration(agent.id, "whatsapp")
            hermes_cfg = build_hermes_gateway_config(
                effective_model,
                llm_proxy_url,
                approval_mode=CommandApprovalMode(agent.approval_mode).value,
                native_slack=native_slack is not None,
                native_discord=native_discord is not None,
                discord_require_mention=(
                    native_discord.settings.get("require_mention", True) if native_discord else True
                ),
                telegram_settings=native_telegram.settings if native_telegram else None,
                runtime_teams=runtime_teams is not None,
                verbose_mode=agent.verbose_mode,
                agentbarn_telegram=agentbarn_telegram,
                memory_enabled=agent.memory_enabled,
                max_turns=agent.max_turns,
                slack_listen_in=native_slack[0].get("listen_in_channel_ids") if native_slack else None,
                discord_listen_in=native_discord.settings.get("listen_in_channel_ids") if native_discord else None,
                listen_in_allowed_tools=listen_in_allowed_tools,
                custom_slack=bool(native_slack and native_slack[0].get("api_url")),
                slack_allowed_bots=bool(native_slack and slack_bot_policy(native_slack[0]) != "off"),
                whatsapp_settings=native_whatsapp.settings if native_whatsapp else None,
                env_passthrough=proxy_env_names,
            )
            if agent.parent_agent_id is not None:
                hermes_cfg = bot_gateway_config(
                    hermes_cfg,
                    slack_settings=native_slack[0] if native_slack is not None else None,
                    telegram_settings=native_telegram.settings if native_telegram is not None else None,
                    discord_settings=native_discord.settings if native_discord is not None else None,
                )
            secret = build_secret_hermes_runtime(
                agent.id,
                org_id,
                ns,
                agent.name,
                runtime_api_key=runtime_api_key,
                litellm_api_key=litellm_key,
                litellm_base_url=llm_proxy_url,
                verbose_mode=agent.verbose_mode,
                approval_mode=CommandApprovalMode(agent.approval_mode).value,
            )
            if browser:
                secret.string_data.update(HERMES_BROWSER_ENV)
            if native_slack is not None:
                secret.string_data.update(native_slack_env(*native_slack))
            if native_discord is not None:
                secret.string_data.update(native_discord_env(native_discord.settings, native_discord.credentials))
            if native_telegram is not None:
                secret.string_data.update(native_telegram_env(native_telegram.settings, native_telegram.credentials))
            if runtime_teams is not None:
                secret.string_data.update(runtime_teams_env(runtime_teams.settings, runtime_teams.credentials))
            if agentbarn_telegram is not None:
                secret.string_data.update(agentbarn_telegram_env(agentbarn_telegram))
            if native_whatsapp is not None:
                secret.string_data.update(native_whatsapp_env(native_whatsapp.settings))
            deployment = build_hermes_deployment(
                agent.id,
                org_id,
                ns,
                self._effective_runtime_image(agent),
                self.config.agent_image_pull_secret,
                resources=resources,
                bot_ids=[bot.id for bot, _ in bots],
            )
        else:
            native_channels: dict[str, dict] = {}
            native_credentials: dict[str, dict] = {}
            slack_bot_access = None
            if native_slack := self._native_slack_connection(agent.id):
                slack_settings, native_credentials["slack"], home_channel = native_slack
                native_channels["slack"] = native_slack_channel(slack_settings, home_channel)
                slack_bot_access = native_slack_bot_access(slack_settings)
            if native_discord := self._native_connection_configuration(agent.id, "discord"):
                native_credentials["discord"] = native_discord.credentials
                native_channels["discord"] = native_discord_channel(native_discord.settings)
            if native_telegram := self._native_connection_configuration(agent.id, "telegram"):
                native_credentials["telegram"] = native_telegram.credentials
                native_channels["telegram"] = native_telegram_channel(native_telegram.settings)
            if native_whatsapp := self._native_connection_configuration(agent.id, "whatsapp"):
                # No credentials: listing it installs @openclaw/whatsapp at start.
                native_credentials["whatsapp"] = {}
                native_channels["whatsapp"] = native_whatsapp_channel(native_whatsapp.settings)
            if runtime_teams is not None:
                native_credentials["msteams"] = runtime_teams.credentials
                native_channels["msteams"] = runtime_teams_channel(runtime_teams.settings)
            if agentbarn_telegram is not None:
                # The runtime's Telegram channel, carried through Agent Barn's proxy.
                native_credentials["telegram"] = {"bot_token": agentbarn_telegram.api_token}
                native_channels["telegram"] = agentbarn_telegram_channel(agentbarn_telegram)
            overlay = build_openclaw_gateway_config(
                effective_model,
                llm_proxy_url,
                native_channels,
                memory_enabled=agent.memory_enabled,
                listen_in_allowed_tools=listen_in_allowed_tools,
                slack_bot_access=slack_bot_access,
                approval_mode=CommandApprovalMode(agent.approval_mode).value,
            )
            hermes_cfg = None
            secret = build_secret_runtime(
                agent.id,
                org_id,
                ns,
                runtime_api_key=runtime_api_key,
                litellm_api_key=litellm_key,
                litellm_base_url=llm_proxy_url,
            )
            if native_credentials:
                secret.string_data.update(native_channel_env(native_credentials))
            if agentbarn_telegram is not None:
                secret.string_data.update(agentbarn_telegram_channel_env(agentbarn_telegram))
            deployment = build_deployment(
                agent.id,
                org_id,
                ns,
                self._effective_runtime_image(agent),
                self.config.agent_image_pull_secret,
                resources=resources,
                bot_ids=[bot.id for bot, _ in bots],
            )

        # aai-cli integration secrets — all agent types.
        if not preflight:
            previous_runtime = self.integrations.runtime(agent.id)
            previous_sharepoint = previous_runtime.bindings.get("sharepoint", {}) if previous_runtime else {}
            desired_sharepoint = self.integrations.policies(agent.id).get(SecretProvider.SHAREPOINT, False)
            if (
                previous_sharepoint.get("isolated")
                and previous_sharepoint.get("handoff_complete")
                and not desired_sharepoint
                and self.repository.get_secret(agent.id, SecretProvider.SHAREPOINT)
            ):
                self.credential_gateway.sharepoint_broker.prepare_direct(agent.id, agent.organization_id)
        agent_secrets = self.repository.get_secrets_for_agent(agent.id)
        shared_ids = [s.shared_credential_id for s in agent_secrets if s.shared_credential_id is not None]
        shared_by_id = {}
        if shared_ids:
            shared_creds = self.shared_credential_repository.get_by_ids_and_org(shared_ids, org_id)
            shared_by_id = {c.id: c for c in shared_creds}
        key = self.config.agent_token_encryption_key
        decrypted = {}
        for s in agent_secrets:
            provider = SecretProvider(s.provider)
            if preflight and (provider in (credential_overrides or {}) or provider in removed_providers):
                continue
            if s.shared_credential_id and s.shared_credential_id in shared_by_id:
                ciphertext = shared_by_id[s.shared_credential_id].content
            else:
                ciphertext = s.content
            assert ciphertext is not None
            try:
                content = decrypt_content(provider, ciphertext, key)
            except ValidationError as exc:
                # Stored content is re-validated on every start, so a schema that tightened
                # after the secret was saved (e.g. the Pipedrive domain rule) stops here with
                # a fixable message rather than an unhandled error. Re-saving the
                # integration replaces the stored content.
                raise AgentProvisioningPrecondition(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"The stored {PROVIDER_DISPLAY_NAMES[provider]} integration settings are no longer valid "
                        f"({content_validation_problems(exc)}). Edit the integration and save it again."
                    ),
                ) from exc
            # A scoped Jira/Confluence credential stored without its cloud ID, whether the
            # Agent's own or a shared one, gets it here, in memory.
            content, cloud_error = with_atlassian_cloud_id(content)
            if cloud_error:
                raise AgentProvisioningPrecondition(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"{PROVIDER_DISPLAY_NAMES[provider]}: {cloud_error}",
                )
            decrypted[provider] = content
        if preflight:
            decrypted.update(
                {provider: content.model_copy(deep=True) for provider, content in (credential_overrides or {}).items()}
            )
        self._backfill_google_client_credentials(decrypted)
        # A Google refresh token is useless without the client it was issued under: either
        # the credential's own, or the server-owned one backfilled just above.
        for google_provider in _GOOGLE_OAUTH_PROVIDERS:
            google_content = decrypted.get(google_provider)
            if isinstance(google_content, (GoogleWorkspaceContent, GmailContent)) and (
                not google_content.client_id or not google_content.client_secret
            ):
                raise AgentProvisioningPrecondition(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"{PROVIDER_DISPLAY_NAMES[google_provider]} is missing a client id/secret "
                        "and Google OAuth is not configured on this server. Reconnect via "
                        "Authenticate with Google, or configure google_cloud_client_id/secret."
                    ),
                )
        policies = self.integrations.policies(agent.id)
        default_firecrawl = SecretProvider.FIRECRAWL not in decrypted and bool(
            self.config.agent_firecrawl_api_key and self.config.agent_firecrawl_base_url
        )
        if default_firecrawl:
            decrypted[SecretProvider.FIRECRAWL] = FirecrawlContent(
                api_key=self.config.agent_firecrawl_api_key, base_url=self.config.agent_firecrawl_base_url
            )
            policies[SecretProvider.FIRECRAWL] = self.integrations.policies(agent.id, "platform_default").get(
                SecretProvider.FIRECRAWL, False
            )
        policies.update(isolation_overrides or {})
        bindings = [
            RuntimeBinding(
                provider,
                content,
                select_egress_mode(provider, isolated=policies.get(provider, legacy_isolation(provider))),
            )
            for provider, content in decrypted.items()
        ]
        aai_home, aai_store_dir = aai_cli_locations(agent)
        gog_home_dir = "/home/hermes" if agent.agent_type == AgentType.HERMES else "/home/node"
        gog_shim_home_dir = None
        if agent.parent_agent_id is not None:
            gog_shim_home_dir, gog_home_dir = gog_home_dir, aai_home
        runtime_context = RuntimeContext(
            aai_home,
            gog_home_dir,
            gog_shim_home_dir=gog_shim_home_dir,
            gateway_base_url=self.config.credential_gateway_base_url,
            sharepoint_token_url=f"{self.config.ingest_base_url}/agents/{agent.id}/integrations/sharepoint/token",
            store_dir=aai_store_dir,
            gateway_tokens={provider: "preflight" for provider in decrypted},
        )
        # Validate all artifacts before changing authorization or cluster resources.
        artifacts = materialize_integrations(bindings, runtime_context)
        snapshot: dict[str, dict[str, Any]] = {
            s.provider: {
                "binding_id": str(s.id),
                "isolated": policies.get(SecretProvider(s.provider), legacy_isolation(SecretProvider(s.provider))),
            }
            for s in agent_secrets
        }
        if default_firecrawl:
            snapshot["firecrawl"] = {
                "binding_id": None,
                "isolated": policies[SecretProvider.FIRECRAWL],
                "source": "platform_default",
            }
        custom_connections = self.custom_api.runtime_connections(agent.id)
        if custom_api_overrides:
            by_id: dict[UUID, CustomApiConnection | None] = {row.id: row for row in custom_connections}
            by_id.update(custom_api_overrides)
            custom_connections = sorted((row for row in by_id.values() if row is not None), key=lambda row: row.slug)
        snapshot.update(connection_snapshot(custom_connections))
        # Organization MCP Servers reach the runtime only as gateway URLs plus a reference
        # to the generation's gateway token; their own credentials stay in the gateway.
        mcp_servers = self.mcp_servers.effective_for_agent(agent.id)
        snapshot.update(mcp_runtime.snapshot(mcp_servers))
        custom_artifacts = materialize_custom_api(
            custom_connections,
            self.config.agent_token_encryption_key,
            self.config.credential_gateway_base_url,
            self.custom_api,
            home_dir=aai_home,
            store_dir=aai_store_dir,
        )
        gateway_tokens = []
        runtime = None
        if not preflight:
            runtime = self.integrations.begin(agent.id, snapshot)
            gateway_tokens = self.credential_gateway.issue_for_agent(
                agent.id, agent.organization_id, set(decrypted), generation=runtime.generation
            )
            artifacts = materialize_integrations(
                bindings,
                replace(runtime_context, gateway_tokens={issued.provider: issued.value for issued in gateway_tokens}),
            )
        if not preflight:
            assert runtime is not None
            custom_artifacts = materialize_custom_api(
                custom_connections,
                self.config.agent_token_encryption_key,
                self.config.credential_gateway_base_url,
                self.custom_api,
                runtime.generation,
                home_dir=aai_home,
                store_dir=aai_store_dir,
            )
        secret.string_data.update(custom_artifacts.env)
        secret.string_data.update(artifacts.env)
        if proxy_env_names and runtime is not None:
            egress_token = self.egress.issue_token(agent.id, org_id, runtime.generation, network_access)
            secret.string_data.update(proxy_environment(self.config, egress_token))
        if overlay is not None:
            if self.model_images.accepts_images(effective_model, org_id):
                declare_image_input(overlay)
            # Always present, even empty: init-openclaw.js replaces mcp.servers wholesale, so a
            # server removed since the last start does not survive on the volume.
            overlay["mcp"] = {
                "servers": mcp_runtime.openclaw_mcp_servers(mcp_servers, self.config.credential_gateway_base_url)
            }
        if mcp_servers:
            mcp_token = secrets.token_urlsafe(32)
            # A preflight builds the configuration without a runtime generation to bind a token to.
            if runtime is not None:
                self.mcp_servers.set_gateway_token(
                    agent.id, agent.organization_id, hashlib.sha256(mcp_token.encode()).hexdigest(), runtime.generation
                )
            secret.string_data[mcp_runtime.GATEWAY_TOKEN_ENV] = mcp_token
            if hermes_cfg is not None:
                hermes_cfg["mcp_servers"] = mcp_runtime.hermes_mcp_servers(
                    mcp_servers, self.config.credential_gateway_base_url
                )
        aai_config_toml = artifacts.files.get("aai-cli-config.toml") or (
            f'secrets_file = "{aai_store_dir or aai_home + "/.config/aai-cli"}/aai-secrets.enc.json"\n'
            f'key_file = "{aai_store_dir or aai_home + "/.config/aai-cli"}/key"\n'
        )
        aai_config_toml += "\n" + custom_artifacts.files["custom-api-profiles.toml"]
        aai_setup_sh = artifacts.files["aai-cli-setup.sh"] + custom_artifacts.files["custom-api-setup.sh"]
        gog_setup_sh = artifacts.files.get("gog-setup.sh")
        gog_shim_sh = artifacts.files.get("gog-shim.sh")
        fc_api_key = artifacts.env.get("FIRECRAWL_API_KEY", self.config.agent_firecrawl_api_key)
        fc_base_url = artifacts.env.get("FIRECRAWL_API_URL", self.config.agent_firecrawl_base_url)
        if fc_api_key and fc_base_url:
            secret.string_data["FIRECRAWL_API_KEY"] = fc_api_key
            if hermes_cfg is not None:
                hermes_cfg["web"] = {"backend": "firecrawl"}
                secret.string_data["FIRECRAWL_API_URL"] = fc_base_url
            if overlay is not None:
                overlay["plugins"]["allow"].append("firecrawl")
                overlay["plugins"]["entries"]["firecrawl"] = {
                    "enabled": True,
                    "config": {
                        "webSearch": {
                            "apiKey": "${FIRECRAWL_API_KEY}",
                            "baseUrl": fc_base_url,
                        },
                        "webFetch": {
                            "apiKey": "${FIRECRAWL_API_KEY}",
                            "baseUrl": fc_base_url,
                            "onlyMainContent": True,
                            "maxAgeMs": 172800000,
                            "timeoutSeconds": 60,
                        },
                    },
                }
                overlay["tools"]["web"] = {
                    "fetch": {"provider": "firecrawl"},
                    "search": {"enabled": True, "provider": "firecrawl"},
                }

        ingest_key = secrets.token_urlsafe(32)
        communication_key = secrets.token_urlsafe(32)
        for issued in gateway_tokens:
            secret.string_data[gateway_token_env_var(issued.provider)] = issued.value
        if gateway_tokens:
            secret.string_data["AF_GATEWAY_URL"] = self.config.credential_gateway_base_url
        memory_key = secrets.token_urlsafe(32) if agent.memory_enabled else None
        if memory_key:
            secret.string_data.update({"MEMORY_URL": self.config.memory_base_url, "MEMORY_API_KEY": memory_key})
        secret.string_data.update(
            {
                "AGENT_ID": str(agent.id),
                "INGEST_URL": self.config.ingest_base_url,
                "INGEST_API_KEY": ingest_key,
                "ARTIFACT_URL": self.config.artifact_runtime_base_url,
                "ARTIFACT_API_KEY": artifact_runtime_token(agent.id, ingest_key),
                "ARTIFACT_MAX_BYTES": str(self.config.artifact_max_bytes),
                "ARTIFACT_UPLOAD_ROOTS": "/workspace"
                if agent.agent_type == AgentType.HERMES
                else "/home/node/.openclaw/workspace",
                "COMMUNICATIONS_URL": self.config.communications_base_url,
                "COMMUNICATIONS_API_KEY": communication_key,
                "COMMUNICATIONS_PROTOCOL_VERSION": "2",
                "AGENT_TRIGGER_KEY": communication_key,
                "AGENT_TRIGGER_PORT": "8082",
                "LITELLM_PROXY_TARGET": self.config.agent_litellm_base_url,
                "LLM_PROXY_PORT": str(AGENT_LLM_PROXY_PORT),
                # What the in-pod proxy tells the person chatting when spend runs out:
                # buy credit, or have a limit raised. Read at start, so a change of
                # kind reaches a running Agent on its next restart.
                "AGENTBARN_SPEND_LIMIT_KIND": self._spend_limit_kind(agent.organization_id),
            }
        )

        agent_skills = self.skill_repository.get_agent_skills_with_details(agent.id)
        assigned_skills = [s for _, s in agent_skills]
        # Implicitly mount the aai-cli skill for any configured provider.
        mounted_skills = assigned_skills + self._auto_attached_aai_cli_skills(
            set(decrypted.keys()),
            {s.id for s in assigned_skills},
        )
        skills_json = None
        if mounted_skills:
            pinned_by_id = {s.id: SkillVersionPin(skill_id=s.id, version=row.pinned_version) for row, s in agent_skills}
            # Explicitly assigned skills mount their pinned version; implicit
            # aai-cli mounts resolve to the built-in's latest.
            pins_to_mount: list[SkillVersionPin] = []
            for skill in mounted_skills:
                pin = pinned_by_id.get(skill.id)
                if pin is None:
                    latest = self.skill_repository.get_latest_version(skill.id)
                    pin = SkillVersionPin(skill_id=skill.id, version=latest.version if latest else 1)
                pins_to_mount.append(pin)
            files_by_skill = self.skill_repository.get_files_for_skill_versions(pins_to_mount)
            for pin in pins_to_mount:
                if pin.skill_id not in files_by_skill:
                    logger.warning(
                        "Agent %s skill %s pinned version %s has no files; the version may have been removed",
                        agent.id,
                        pin.skill_id,
                        pin.version,
                    )
            skills_json, collisions = build_skills_manifest(mounted_skills, files_by_skill)
            for collision in collisions:
                # Two skills claiming one workspace path: the loser's file is silently
                # absent for the agent, so surface it rather than letting the agent
                # fail to find documentation it was told exists.
                logger.warning("Agent %s skill file collision: %s", agent.id, collision)
        tools_md = rendered.tools_md + self._build_skill_pointers(mounted_skills) + build_tool_context_md(decrypted)
        # AGENTS.md is auto-loaded into the startup prompt by both runtimes, so the
        # --profile mapping + no-fallback policy is appended here (not just to TOOLS.md).
        # The chat-commands and role-scope policies ride along unconditionally — they
        # apply to every agent, integrations or not, and to custom templates we don't
        # control.
        # Credential-free tools ride in their own block: the integrations policy is built
        # from configured secrets, so a tool with no provider would otherwise be invisible
        # in the auto-loaded prompt no matter that its skill is mounted.
        # gog gets its own block: the aai-cli one insists on --profile and on aai-cli
        # being the only route to its integrations, neither of which is true of gog.
        workspace_dir = HERMES_WORKSPACE_DIR if agent.agent_type == AgentType.HERMES else OPENCLAW_WORKSPACE_DIR
        # Native adapters attach MEDIA: files; gateway-owned Connections send text only.
        chat_attachments = any(
            c is not None for c in (native_slack, native_discord, native_telegram, agentbarn_telegram)
        )
        settings_url = (
            f"{self.config.web_app_url.rstrip('/')}/dashboard/{org_id}/agents/{agent.id}/configuration?section=keys"
        )
        agents_md = (
            rendered.agents_md
            + artifacts.policy_md
            + build_local_tools_policy_md(s.name for s in mounted_skills)
            + build_platform_policy_md(
                workspace_dir=workspace_dir if chat_attachments else None,
                download_links=bool(self.config.artifact_s3_endpoint_url),
                settings_url=settings_url,
            )
        )

        tool_env_names = frozenset(artifacts.env) | frozenset(custom_artifacts.env) | frozenset(proxy_env_names)
        hermes_pod_with_bots = agent.agent_type == AgentType.HERMES and (
            agent.parent_agent_id is not None or bool(self.repository.find_live_bots(agent.id))
        )
        if hermes_pod_with_bots:
            for env_name, value in secret.string_data.items():
                if "\n" in value or "\r" in value:
                    raise AgentProvisioningPrecondition(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"{env_name} has a line break, which a Bot's environment file cannot hold",
                    )
                if "${" in value:
                    raise AgentProvisioningPrecondition(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"{env_name} contains ${{, which a Bot's environment file cannot hold",
                    )
        bots_manifest = None
        if agent.agent_type == AgentType.OPENCLAW and (bots or deleted_bot_ids):
            bots_manifest = json.dumps(
                {
                    "bots": [{"id": str(bot.id), "slot": bot.bot_slot} for bot, _ in bots],
                    "deleted_ids": [str(bot_id) for bot_id in deleted_bot_ids],
                }
            )
        elif bots or deleted_bot_ids:
            passthrough = bot_passthrough_names(
                [*secret.string_data, *[name for _, assembled in bots for name in assembled.env_names]],
                [*tool_env_names, *[name for _, assembled in bots for name in assembled.tool_env_names]],
            )
            if bots:
                with_passthrough_placeholders(secret.string_data, passthrough)
            bots_manifest = json.dumps(
                {
                    "bots": [{"id": str(bot.id), "slot": bot.bot_slot} for bot, _ in bots],
                    "deleted_ids": [str(bot_id) for bot_id in deleted_bot_ids],
                    "passthrough": passthrough,
                }
            )

        if agent.agent_type == AgentType.HERMES:
            assert hermes_cfg is not None
            config_map = build_hermes_config_map(
                agent_id=agent.id,
                org_id=org_id,
                namespace=ns,
                soul_md=rendered.soul_md,
                identity_md=rendered.identity_md,
                user_md=rendered.user_md,
                tools_md=tools_md,
                agents_md=agents_md,
                memory_enabled=agent.memory_enabled,
                artifacts_enabled=bool(self.config.artifact_s3_endpoint_url),
                chat_attachments=chat_attachments,
                boot_md=rendered.boot_md,
                heartbeat_md=rendered.heartbeat_md,
                hermes_config=hermes_cfg,
                aai_cli_config_toml=aai_config_toml,
                aai_cli_setup_sh=aai_setup_sh,
                gog_setup_sh=gog_setup_sh,
                gog_shim_sh=gog_shim_sh,
                skills_json=skills_json,
                bots_manifest=bots_manifest,
            )
        else:
            assert overlay is not None
            openclaw_bots = [
                OpenClawBot(id=bot.id, slot=bot.bot_slot, overlay=assembled.overlay)
                for bot, assembled in bots
                if bot.bot_slot is not None and assembled.overlay is not None
            ]
            secret.string_data.update(multi_agent_runtime_env(secret.string_data, openclaw_bots))
            overlay = multi_agent_gateway_config(overlay, openclaw_bots, parent_env_names=list(secret.string_data))
            if proxy_env_names and "discord" in overlay["channels"]:
                # OpenClaw's Discord connection ignores the environment. Bots' accounts inherit this.
                overlay["channels"]["discord"]["proxy"] = "${HTTPS_PROXY}"
            config_map = build_config_map(
                agent_id=agent.id,
                org_id=org_id,
                namespace=ns,
                soul_md=rendered.soul_md,
                identity_md=rendered.identity_md,
                user_md=rendered.user_md,
                tools_md=tools_md,
                agents_md=agents_md,
                memory_enabled=agent.memory_enabled,
                artifacts_enabled=bool(self.config.artifact_s3_endpoint_url),
                chat_attachments=chat_attachments,
                boot_md=rendered.boot_md,
                bootstrap_md=rendered.bootstrap_md,
                heartbeat_md=rendered.heartbeat_md,
                openclaw_config_overlay=overlay,
                browser_enabled=browser,
                aai_cli_config_toml=aai_config_toml,
                aai_cli_setup_sh=aai_setup_sh,
                gog_setup_sh=gog_setup_sh,
                gog_shim_sh=gog_shim_sh,
                skills_json=skills_json,
                bots_manifest=bots_manifest,
            )

        config_map.data["AGENTS.md"] += custom_artifacts.policy_md + mcp_runtime.policy_md(mcp_servers)
        if agent.parent_agent_id is None:
            # Bots share their parent's pod; their connections still apply on a restart.
            config_map.data["agentbarn_custom_api.py"] = SYNC_TOOL
            config_map.data["AGENTS.md"] += connect_policy_md(
                f"{self.config.web_app_url.rstrip('/')}/connect/{org_id}/{agent.id}", settings_url
            )
        agents_md_chars = len(config_map.data["AGENTS.md"])
        if not preflight and agent.agent_type == AgentType.OPENCLAW and agents_md_chars > OPENCLAW_BOOTSTRAP_MAX_CHARS:
            # OpenClaw truncates the file's middle without an error, so the Agent would
            # quietly lose rules from its Template.
            logger.warning(
                "Agent %s AGENTS.md is %d characters, over OpenClaw's %d-character bootstrap limit; "
                "OpenClaw truncates its middle",
                agent.id,
                agents_md_chars,
                OPENCLAW_BOOTSTRAP_MAX_CHARS,
            )

        return _AssembledAgent(
            previous_status=previous_status,
            service=service,
            secret=secret,
            config_map=config_map,
            deployment=deployment,
            runtime=runtime,
            size=size,
            effective_model=effective_model,
            ingest_key=ingest_key,
            communication_key=communication_key,
            memory_key=memory_key,
            env_names=frozenset(secret.string_data),
            tool_env_names=tool_env_names,
            overlay=overlay,
            browser=browser,
            listen_in_allowed_tools=listen_in_allowed_tools,
        )

    def _persist_started(self, agent: Agent, actor: ActorIdentity, previous_status: str) -> Agent:
        """Record a start whose Kubernetes resources already exist.

        Deliberately outside the failure handler. The workload is running by now, so
        marking the Agent ERROR because this write failed would describe a state the
        cluster is not in.

        The models the Agent and the Bots this start saved run on are checked again in the
        write's transaction, under their connections' shared locks, so no connection is
        withdrawn between the start's first check and this write. A refusal raises
        AgentProvisioningPrecondition and writes nothing.
        """
        models = [agent.running_model]
        if agent.parent_agent_id is None:
            models += [
                bot.running_model
                for bot in self.repository.find_live_bots(agent.id)
                if bot.status == AgentStatus.RUNNING and bot.running_model
            ]

        def require_models(session: Session) -> None:
            self._require_pool_to_start(
                agent.organization_id,
                lambda: self.llm_provider_access.require_models(session, models, agent.organization_id),
            )

        result = self.repository.save_with_lifecycle_event(
            agent,
            event_name=AGENT_STARTED,
            actor=actor,
            previous_status=previous_status,
            new_status=AgentStatus.RUNNING.value,
            in_transaction=require_models,
        )
        if not result.persisted:
            raise _AgentDeletedDuringStart(agent.id)
        self.event_delivery_dispatcher.enqueue_immediate(result.delivery_ids)
        return result.agent

    def get_agent_logs(
        self,
        agent_id: UUID,
        context: CurrentUserContext,
        tail_lines: int = 100,
    ) -> AgentLogsRead:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.ACTIVITY_READ)
        refuse_on_bot(agent)

        latest_snapshot = self.repository.get_latest_log_snapshot(agent_id)
        has_snapshots = latest_snapshot is not None

        if agent.status == AgentStatus.RUNNING:
            log_text = self.k8s.read_pod_logs(
                f"agent-{agent.id}",
                self.config.k8s_namespace,
                tail_lines=tail_lines,
            )
            lines = log_text.splitlines() if log_text else []
            return AgentLogsRead(lines=lines, source="live", has_snapshots=has_snapshots)

        if latest_snapshot is None:
            return AgentLogsRead(lines=[], source="snapshot", has_snapshots=False)
        all_lines = latest_snapshot.log_text.splitlines()
        lines = all_lines[-tail_lines:]
        return AgentLogsRead(
            lines=lines,
            source="snapshot",
            has_snapshots=True,
            snapshot_id=latest_snapshot.id,
            session_started_at=latest_snapshot.session_started_at,
            session_ended_at=latest_snapshot.session_ended_at,
        )

    def stream_agent_logs(
        self,
        agent_id: UUID,
        context: CurrentUserContext,
        tail_lines: int = 0,
    ) -> Iterator[str | None]:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.ACTIVITY_READ)
        refuse_on_bot(agent)
        if agent.status != AgentStatus.RUNNING:
            return iter(())
        return self.k8s.stream_pod_logs(
            f"agent-{agent.id}",
            self.config.k8s_namespace,
            tail_lines=tail_lines,
        )

    def get_log_history(
        self,
        agent_id: UUID,
        context: CurrentUserContext,
        snapshot_id: UUID | None = None,
    ) -> AgentLogHistoryRead:
        refuse_on_bot(self.authorization.require_action(context, agent_id, PermissionKey.ACTIVITY_READ))

        if snapshot_id is not None:
            snapshot = self.repository.get_snapshot_by_id(agent_id, snapshot_id)
        else:
            snapshot = self.repository.get_latest_log_snapshot(agent_id)

        if snapshot is None:
            return AgentLogHistoryRead(lines=[], has_more=False)

        older = self.repository.get_previous_snapshot(agent_id, snapshot.session_ended_at)
        return AgentLogHistoryRead(
            lines=snapshot.log_text.splitlines(),
            has_more=older is not None,
            session_ended_at=snapshot.session_ended_at,
            next_snapshot_id=older.id if older is not None else None,
        )

    def _capture_logs_before_stop(self, agent: Agent) -> None:
        try:
            log_text = self.k8s.read_pod_logs(
                f"agent-{agent.id}",
                self.config.k8s_namespace,
                tail_lines=50_000,
            )
            if not log_text:
                logger.info("No logs to capture for agent %s (empty response)", agent.id)
                return
            encoded = log_text.encode("utf-8")
            if len(encoded) > _MAX_LOG_SNAPSHOT_BYTES:
                truncated = encoded[-_MAX_LOG_SNAPSHOT_BYTES:]
                log_text = truncated.decode("utf-8", errors="replace")
                idx = log_text.find("\n")
                if idx > 0:
                    log_text = log_text[idx + 1 :]
            now = dt.datetime.now(dt.UTC)
            byte_size = len(log_text.encode("utf-8"))
            self.repository.save_log_snapshot(
                AgentLogSnapshot(
                    agent_id=agent.id,
                    session_started_at=agent.updated_at,
                    session_ended_at=now,
                    log_text=log_text,
                    byte_size=byte_size,
                )
            )
            self.repository.delete_old_snapshots(agent.id, keep=5)
            logger.info("Captured log snapshot for agent %s (%d bytes)", agent.id, byte_size)
        except Exception:
            logger.warning(
                "Failed to capture logs before stop for agent %s",
                agent.id,
                exc_info=True,
            )

    def stop_agent(self, agent_id: UUID, context: CurrentUserContext, *, requested: bool = True) -> AgentRead:
        """Stop the Agent. `requested` is False when the caller stops it only to start it
        again, so its `agent.stopped` Event is not recorded as a stop the person asked for."""
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_LIFECYCLE_MANAGE)
        refuse_on_bot(agent)
        actor = resolve_actor_identity(context, agent.organization_id)
        with self.repository.lifecycle_lock(agent.id) as acquired:
            if not acquired:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Agent {agent_id} has a lifecycle operation already in progress",
                )
            current = self.repository.get_by_id(agent.id)
            if current is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent_id} not found")
            _refuse_during_managed_update(current)
            refuse_during_storage_move(current)
            stopped = self._stop_agent_unchecked(current, actor, requested=requested)
        return self._get_agent_read(stopped, context)

    def restart_to_apply(self, agent_id: UUID, actor: ActorIdentity) -> None:
        """Restart a running Agent so its runtime takes changed native Connections, as the
        apply-and-restart flow does. A lifecycle operation holding the lock is left to it: a
        start under way checks for Connections suspended while it ran."""
        with self.repository.lifecycle_lock(agent_id) as acquired:
            if not acquired:
                logger.info("Agent %s has a lifecycle operation in progress; it applies the change", agent_id)
                return
            current = self.repository.get_by_id(agent_id)
            if current is None or current.deleted_at is not None:
                return
            pod = self.pod_of(current)
            if pod.status != AgentStatus.RUNNING:
                return
            self._start_agent_unchecked(self._stop_agent_unchecked(pod, actor), actor)

    def change_then_restart(self, agent_id: UUID, actor: ActorIdentity, change: Callable[[Agent], None]) -> None:
        """Run `change` on a running Agent, then restart it, both under its lifecycle lock,
        for a change its runtime only drops when it restarts. Refused with a 409, before
        `change` runs, while another lifecycle operation holds the Agent: one that left it
        running would keep the old state in memory."""
        with self.repository.lifecycle_lock(agent_id) as acquired:
            if not acquired:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="The Agent is busy starting, stopping or updating. Try again in a moment.",
                )
            current = self.repository.get_by_id(agent_id)
            if current is None or current.deleted_at is not None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent_id} not found")
            _refuse_during_managed_update(current)
            refuse_during_storage_move(current)
            if current.status != AgentStatus.RUNNING:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The Agent is not running.")
            change(current)
            self._start_agent_unchecked(self._stop_agent_unchecked(current, actor), actor)

    def stop_running_held(self, actor: ActorIdentity) -> None:
        """Stop every Agent still running though it is suspended or quarantined: one whose
        stop was skipped because another lifecycle operation held its lock, or failed."""
        for agent_id, _organization_id in self.repository.list_running_held():
            try:
                if not self._stop_held(agent_id, actor):
                    logger.info("Held agent %s is busy; the next sweep stops it", agent_id)
            except Exception:
                logger.exception("Could not stop held agent %s", agent_id)

    def stop_if_idle(
        self, agent_id: UUID, actor: ActorIdentity, idle_days: int, still_idle: Callable[[Agent], bool]
    ) -> bool | None:
        """Stop a running Agent for idle autostop. Background work: no caller and no
        authorization scope; the sweep has chosen the Agent from its Organization's policy.

        `still_idle` is asked once the Agent is locked, with the row read under the lock, so a
        message or model call that landed since the sweep chose it keeps it running, and one
        suspended or quarantined since is left to `stop_running_held`.
        `idle_days` is the window it went unused for, recorded on its `agent.stopped` event.
        True when it was stopped, False when it was left running, None when another lifecycle
        operation holds it (the next sweep tries again)."""
        with self.repository.lifecycle_lock(agent_id) as acquired:
            if not acquired:
                return None
            current = self.repository.get_by_id(agent_id)
            if (
                current is None
                or current.deleted_at is not None
                or current.parent_agent_id is not None
                or current.status != AgentStatus.RUNNING
                or current.held
                or managed_update_in_flight(current)
                or not still_idle(current)
            ):
                return False
            self._stop_agent_unchecked(current, actor, idle_days=idle_days)
            return True

    def stop_suspended(self, agent_id: UUID, actor: ActorIdentity) -> None:
        """Stop an Agent its suspension has just been recorded on, if it runs. The suspension
        already refuses any later start, and a start already under way stops it once it
        finishes; anything else holding the lock is caught by `stop_running_held`."""
        if not self._stop_held(agent_id, actor):
            # The operation holding the lock stops it when it finishes starting.
            logger.info("Agent %s is suspended; it is stopped once its lifecycle operation ends", agent_id)

    def _stop_held(self, agent_id: UUID, actor: ActorIdentity) -> bool:
        """Stop a held Agent if it runs; a Bot's parent restarts without it. False when another
        lifecycle operation holds the lock, so nothing was stopped. One released meanwhile is
        left running."""
        with self.repository.lifecycle_lock(agent_id) as acquired:
            if not acquired:
                return False
            current = self.repository.get_by_id(agent_id)
            if (
                current is None
                or current.deleted_at is not None
                or not current.held
                or current.status != AgentStatus.RUNNING
            ):
                return True
            if current.parent_agent_id is None:
                self._stop_agent_unchecked(current, actor)
                return True
            pod = self.pod_of(current)
            if pod.status != AgentStatus.RUNNING:
                current.status = AgentStatus.STOPPED
                self.repository.save(current)
            elif pod.held:
                self._stop_agent_unchecked(pod, actor)
            else:
                self._start_agent_unchecked(self._stop_agent_unchecked(pod, actor), actor)
            return True

    def quarantine(self, agent_id: UUID, *, choose: Callable[[], UUID | None]) -> bool:
        """Quarantine an Agent for critical unusual activity and stop it. Background work (the
        unusual activity checks): no caller and no authorization scope.

        `choose` is asked once the Agent is locked for the activity it is quarantined for,
        None when none still applies, so activity resolved meanwhile doesn't quarantine it. Recorded and audited once; a deleted Agent is left alone. False
        when the stop could not be made yet because another lifecycle operation holds the
        Agent; the quarantine already refuses any start, and trying again makes the stop."""
        delivery_ids = self.repository.quarantine_with_event(agent_id, actor=ANOMALY_CHECKS_ACTOR, choose=choose)
        if delivery_ids is None:
            return True
        self.event_delivery_dispatcher.enqueue_immediate(delivery_ids)
        return self._stop_held(agent_id, ANOMALY_CHECKS_ACTOR)

    def release_quarantine(
        self, agent_id: UUID, actor: ActorIdentity, *, actor_display: str, ensure_releasable: Callable[[], None]
    ) -> bool:
        """Lift an Agent's quarantine, audited; it stays stopped until someone starts it. The
        caller has authorized the release. `ensure_releasable` is called once the Agent is
        locked and raises to refuse. False when it was not quarantined."""
        delivery_ids = self.repository.release_quarantine_with_event(
            agent_id, actor=actor, actor_display=actor_display, ensure_releasable=ensure_releasable
        )
        if delivery_ids is None:
            return False
        self.event_delivery_dispatcher.enqueue_immediate(delivery_ids)
        return True

    def restart_agent_for_platform(self, agent_id: UUID, context: CurrentUserContext) -> Agent:
        """Restart any Agent for a Platform Administrator: stop it if it runs, then start it.

        Platform authority, so the route's `require_platform_admin` is the check and no
        Membership is needed; the Agent's lifecycle Events name the administrator. The same
        lock and guards as an Organization's own start apply. Returns the Agent as started.
        """
        agent = self.repository.get_by_id(agent_id)
        if agent is None or agent.deleted_at is not None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent_id} not found")
        refuse_on_bot(agent)
        actor = resolve_actor_identity(context, agent.organization_id)
        self.restore_points.reconcile_agent(agent.id)
        with self.repository.lifecycle_lock(agent.id) as acquired:
            if not acquired:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Agent {agent_id} has a lifecycle operation already in progress",
                )
            current = self.repository.get_by_id(agent.id)
            if current is None or current.deleted_at is not None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent_id} not found")
            _refuse_during_managed_update(current)
            refuse_during_storage_move(current)
            if self.restore_points.has_blocking_operation(current.id):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=RESTORE_POINT_IN_FLIGHT_DETAIL)
            if current.status == AgentStatus.RUNNING:
                current = self._stop_agent_unchecked(current, actor)
            return self._start_agent_unchecked(current, actor)

    def _stop_agent_unchecked(
        self,
        agent: Agent,
        actor: ActorIdentity,
        failure: NormalizedAgentProvisioningError | None = None,
        failed_ids: Collection[UUID] = (),
        idle_days: int | None = None,
        requested: bool = False,
    ) -> Agent:
        """Stop a known Agent after its caller has established authority. The Agent and each of its
        Bots named in `failed_ids` end in ERROR with `failure`; the others stop. `idle_days` marks
        a stop made by idle autostop, and `requested` one a person asked for with the Stop action,
        both recorded on its `agent.stopped` event."""

        if agent.status != AgentStatus.RUNNING:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Agent {agent.id} is not running",
            )

        previous_status = agent.status.value
        self._capture_logs_before_stop(agent)
        name = f"agent-{agent.id}"
        ns = self.config.k8s_namespace
        self.integrations.set_state(agent.id, "stopping")
        self.k8s.delete_deployment(name, ns)
        self.k8s.wait_for_termination(name, ns)
        self.k8s.delete_config_map(name, ns)
        self.k8s.delete_secret(name, ns)
        # The pod is gone, so its gateway tokens must stop resolving even if a copy of
        # the Secret was taken while it ran.
        self.credential_gateway.revoke_for_agent(agent.id, agent.organization_id)
        if agent.parent_agent_id is None:
            self._stop_bots(agent, failure, failed_ids)

        agent_failure = failure if agent.id in failed_ids else None
        record_stop(agent, agent_failure)
        self.integrations.set_state(agent.id, "stopped" if agent_failure is None else "failed")
        result = self.repository.save_with_lifecycle_event(
            agent,
            event_name=AGENT_STOPPED,
            actor=actor,
            previous_status=previous_status,
            new_status=agent.status.value,
            idle_days=idle_days,
            requested=requested,
        )
        self.event_delivery_dispatcher.enqueue_immediate(result.delivery_ids)
        return result.agent

    def _stop_bots(
        self,
        parent: Agent,
        failure: NormalizedAgentProvisioningError | None = None,
        failed_ids: Collection[UUID] = (),
    ) -> None:
        ns = self.config.k8s_namespace
        for bot in self.repository.find_deleted_bots(parent.id):
            self.k8s.delete_config_map(f"agent-{bot.id}", ns)
            self.k8s.delete_secret(f"agent-{bot.id}", ns)
            self.credential_gateway.revoke_for_agent(bot.id, bot.organization_id)
        for bot in self.repository.find_live_bots(parent.id):
            self.integrations.set_state(bot.id, "stopping")
            self.k8s.delete_config_map(f"agent-{bot.id}", ns)
            self.k8s.delete_secret(f"agent-{bot.id}", ns)
            self.credential_gateway.revoke_for_agent(bot.id, bot.organization_id)
            bot_failure = failure if bot.id in failed_ids else None
            record_stop(bot, bot_failure)
            self.integrations.set_state(bot.id, "stopped" if bot_failure is None else "failed")
            if bot_failure is None:
                self.repository.save(bot)
            else:
                self._save_failure(bot)

    def _fail_bots(self, parent: Agent) -> None:
        ns = self.config.k8s_namespace
        for bot in [*self.repository.find_deleted_bots(parent.id), *self.repository.find_live_bots(parent.id)]:
            try:
                self.k8s.delete_config_map(f"agent-{bot.id}", ns)
                self.k8s.delete_secret(f"agent-{bot.id}", ns)
            except Exception:
                logger.exception("Could not remove the runtime material of bot %s", bot.id)
            self.credential_gateway.revoke_for_agent(bot.id, bot.organization_id)
            if bot.deleted_at is not None:
                continue
            self.integrations.set_state(bot.id, "failed")
            bot.status = AgentStatus.ERROR
            bot.last_error = parent.last_error
            bot.last_error_code = parent.last_error_code
            bot.last_error_detail = parent.last_error_detail
            self.repository.save(bot)

    # --- Managed updates (MDP-47 / AF-201) ----------------------------------

    def managed_update(
        self,
        agent_id: UUID,
        context: CurrentUserContext,
        schedule: Callable[..., None],
        *,
        skip_backup: bool = False,
    ) -> AgentRead:
        """One-click runtime update: capture, start on the new image, roll back on failure.

        `skip_backup` is the user's answer to a failed backup. The update then runs
        without one, on the stopped Agent that failure left behind, and a failed start
        is not rolled back: with no archive there is nothing to roll back to.

        The orchestration runs as a scheduled background task; this call only
        checks authority and preconditions, and marks the update as running so
        every other lifecycle and restore point action is refused until it ends.
        `schedule` is `BackgroundTasks.add_task`, passed in by the route so this
        service keeps no FastAPI request-scoped dependency.
        """
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_LIFECYCLE_MANAGE)
        refuse_on_bot(agent)
        # The rollback replays the recorded configuration, which restore authorizes
        # as an Agent update. Settle that here: refused in the background task, it
        # would only show up as an Agent left in ERROR.
        self.authorization.require_action_for_visible(context, agent, PermissionKey.AGENT_UPDATE)
        if skip_backup:
            if (
                agent.status != AgentStatus.STOPPED
                or agent.managed_update_outcome != ManagedUpdateOutcome.BACKUP_FAILED
            ):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=SKIP_BACKUP_NOT_OFFERED_DETAIL)
        elif agent.status != AgentStatus.RUNNING:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A managed update applies to a running Agent.",
            )
        refuse_during_storage_move(agent)
        if self.restore_points.has_blocking_operation(agent.id):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=RESTORE_POINT_IN_FLIGHT_DETAIL)
        if not self.repository.claim_managed_update(agent.id):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=MANAGED_UPDATE_IN_FLIGHT_DETAIL)
        try:
            if skip_backup:
                self._record_backup_skipped(agent, context)
            schedule(self._run_managed_update, agent.id, context, skip_backup)
        except Exception:
            self.repository.release_managed_update(agent.id)
            raise
        # Re-read so the response already says the update is in progress.
        return self._get_agent_read(self.repository.get_by_id(agent.id) or agent, context)

    def _record_backup_skipped(self, agent: Agent, context: CurrentUserContext) -> None:
        delivery_ids = self.repository.record_managed_update_backup_skipped(
            agent,
            actor=resolve_actor_identity(context, agent.organization_id),
            actor_display=context.user.full_name or context.user.email,
        )
        self.event_delivery_dispatcher.enqueue_immediate(delivery_ids)

    def _run_managed_update(self, agent_id: UUID, context: CurrentUserContext, skip_backup: bool = False) -> None:
        try:
            self._update_or_roll_back(agent_id, context, skip_backup)
        except Exception:
            # Every step handles its own failures. This only catches a fault
            # between them, so the task never dies without a trace.
            logger.exception("Managed update for agent %s stopped unexpectedly", agent_id)
        finally:
            self.repository.release_managed_update(agent_id)

    def _update_or_roll_back(self, agent_id: UUID, context: CurrentUserContext, skip_backup: bool = False) -> None:
        agent = self.repository.get_by_id(agent_id)
        expected_status = AgentStatus.STOPPED if skip_backup else AgentStatus.RUNNING
        if agent is None or agent.status != expected_status:
            return
        actor = resolve_actor_identity(context, agent.organization_id)
        logger.info("Managed update started for agent %s", agent_id)

        if skip_backup:
            self._update_without_backup(agent_id, actor, agent.pinned_runtime_image)
            return

        # 1-2. Stop, then capture the pre-update state. Nothing about the Agent
        #      has changed yet, so a failure here only ends the update, saying why.
        previous: _PreviousRuntime | None = None
        try:
            previous = self._stop_for_update(agent_id, actor)
            if previous is None:
                return
            backup = self._capture_for_update(agent_id, context)
        except Exception as exc:
            logger.exception("Managed update for agent %s could not take its backup", agent_id)
            self._record_backup_failed(agent_id, previous, None, _managed_update_failure_text(exc))
            return
        if backup.status != RestorePointStatus.READY:
            self._record_backup_failed(agent_id, previous, backup.id, backup.failure_reason)
            return

        # 3. Start on the platform image and watch it come up. A start that fails
        #    to provision rolls back exactly like one that never becomes ready.
        if self._start_and_wait(agent_id, actor, pinned_image=""):
            logger.info("Managed update succeeded for agent %s", agent_id)
            self.repository.record_managed_update_outcome(
                agent_id, ManagedUpdateOutcome.SUCCEEDED, restore_point_id=backup.id
            )
            return

        # 4. Roll back: free the volume, restore the archive and the recorded
        #    configuration, then start the image the pod ran before.
        self._rollback_managed_update(agent_id, backup.id, context, actor, previous.image)

    def _record_backup_failed(
        self,
        agent_id: UUID,
        previous: _PreviousRuntime | None,
        restore_point_id: UUID | None,
        failure_reason: str | None,
    ) -> None:
        """End the update as BACKUP_FAILED, pinned to the image the Agent ran.

        The platform pin already names the new version, so without this a plain start
        would run it with no backup, and an update without one that fails would put back
        an empty pin and start the new version again.
        """
        self.repository.record_managed_update_outcome(
            agent_id,
            ManagedUpdateOutcome.BACKUP_FAILED,
            restore_point_id=restore_point_id,
            failure_reason=failure_reason,
            pinned_runtime_image=previous.known_image if previous and previous.known_image else None,
        )

    def _update_without_backup(self, agent_id: UUID, actor: ActorIdentity, pinned_image: str) -> None:
        try:
            self._wait_for_volume_release(agent_id)
        except Exception as exc:
            logger.exception("Managed update without a backup could not start agent %s", agent_id)
            # Nothing changed, so the Agent is exactly as the failed backup left it and
            # the offer to update without one still stands.
            self.repository.record_managed_update_outcome(
                agent_id,
                ManagedUpdateOutcome.BACKUP_FAILED,
                restore_point_id=None,
                failure_reason=_managed_update_failure_text(exc),
            )
            return
        if self._start_and_wait(agent_id, actor, pinned_image=""):
            logger.info("Managed update without a backup succeeded for agent %s", agent_id)
            self.repository.record_managed_update_outcome(
                agent_id, ManagedUpdateOutcome.SUCCEEDED, restore_point_id=None
            )
            return
        self._stop_after_failed_update(agent_id, actor, pinned_image)

    def _stop_after_failed_update(self, agent_id: UUID, actor: ActorIdentity, pinned_image: str) -> None:
        """Stop the Agent on the pin it had before the update, so a start goes back to that image.

        A full stop, like the user's own: the pod's gateway tokens are revoked and the stop is
        recorded. Only if that cannot run is the workload removed directly.
        """
        try:
            with self.repository.lifecycle_lock(agent_id) as acquired:
                if not acquired:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Agent {agent_id} has a lifecycle operation already in progress",
                    )
                current = self.repository.get_by_id(agent_id)
                if current is not None:
                    current.pinned_runtime_image = pinned_image
                    self._stop_agent_unchecked(self.repository.save(current), actor)
        except Exception:
            logger.exception("Could not stop agent %s after a failed update", agent_id)
            self._remove_workload_after_failed_update(agent_id, pinned_image)
        self.repository.record_managed_update_outcome(
            agent_id, ManagedUpdateOutcome.UPDATE_FAILED, restore_point_id=None
        )

    def _remove_workload_after_failed_update(self, agent_id: UUID, pinned_image: str) -> None:
        try:
            self._teardown_workload(agent_id)
        except Exception:
            logger.exception("Could not remove the workload of agent %s after a failed update", agent_id)
        agent = self.repository.get_by_id(agent_id)
        if agent is not None:
            agent.status = AgentStatus.STOPPED
            agent.pinned_runtime_image = pinned_image
            self.repository.save(agent)

    def _start_and_wait(self, agent_id: UUID, actor: ActorIdentity, *, pinned_image: str) -> bool:
        try:
            self._start_for_update(agent_id, actor, pinned_image=pinned_image)
            return self._wait_for_ready(
                agent_id,
                self.config.agent_update_ready_timeout_seconds,
                poll_seconds=self.config.agent_update_ready_poll_seconds,
            )
        except Exception:
            logger.exception("Managed update could not start agent %s", agent_id)
            return False

    def _stop_for_update(self, agent_id: UUID, actor: ActorIdentity) -> _PreviousRuntime | None:
        """Stop the Agent and return the image its pod was running.

        None means the Agent was not running after all, so there is nothing to do.
        """
        with self.repository.lifecycle_lock(agent_id) as acquired:
            if not acquired:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Agent {agent_id} has a lifecycle operation already in progress",
                )
            current = self.repository.get_by_id(agent_id)
            if current is None or current.status != AgentStatus.RUNNING:
                return None
            # What the pod proves it ran, not what the pin or the platform says:
            # both can move underneath a long-running pod.
            known_image = (
                self.k8s.get_pod_image(f"agent-{agent_id}", self.config.k8s_namespace) or current.pinned_runtime_image
            )
            previous = _PreviousRuntime(
                image=known_image or self._effective_runtime_image(current),
                known_image=known_image,
            )
            self._stop_agent_unchecked(current, actor)
        return previous

    def _capture_for_update(self, agent_id: UUID, context: CurrentUserContext) -> AgentRestorePoint:
        self._wait_for_volume_release(agent_id)
        backup = self.restore_points.create_restore_point(
            agent_id,
            AgentRestorePointCreate(label=MANAGED_UPDATE_BACKUP_LABEL),
            context,
            managed_update=True,
        )
        return self.restore_points.wait_until_terminal(
            agent_id,
            backup.id,
            timeout_seconds=self.config.restore_point_capture_timeout_seconds,
            on_poll=lambda: self.repository.beat_managed_update(agent_id),
        )

    def _start_for_update(self, agent_id: UUID, actor: ActorIdentity, *, pinned_image: str) -> None:
        """Start the Agent on `pinned_image`; empty follows the platform pin.

        The same checks `start_agent` makes, except the managed-update guard:
        this is that update.
        """
        self.restore_points.reconcile_agent(agent_id)
        with self.repository.lifecycle_lock(agent_id) as acquired:
            if not acquired:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Agent {agent_id} has a lifecycle operation already in progress",
                )
            current = self.repository.get_by_id(agent_id)
            if current is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent_id} not found")
            if self.restore_points.has_blocking_operation(agent_id):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=RESTORE_POINT_IN_FLIGHT_DETAIL)
            current.pinned_runtime_image = pinned_image
            self._start_agent_unchecked(self.repository.save(current), actor)

    def _rollback_managed_update(
        self,
        agent_id: UUID,
        backup_id: UUID,
        context: CurrentUserContext,
        actor: ActorIdentity,
        previous_image: str,
    ) -> None:
        try:
            self._free_volume_for_rollback(agent_id, actor)
            restored = self.restore_points.restore_restore_point(
                agent_id,
                backup_id,
                AgentRestorePointRestore(reapply_configuration=True),
                context,
                managed_update=True,
            )
            row = self.restore_points.wait_until_terminal(
                agent_id,
                restored.id,
                timeout_seconds=self.config.restore_point_restore_timeout_seconds,
                on_poll=lambda: self.repository.beat_managed_update(agent_id),
            )
            restored_ok = row.status == RestorePointStatus.READY
        except Exception:
            logger.exception("Managed update rollback could not restore agent %s", agent_id)
            restored_ok = False
        if not restored_ok:
            # A restore that failed marks its target FAILED. This one ran without a
            # safety copy, so the archive — mounted read-only, and kept — is the
            # only way back: make it restorable again. A no-op for any other state.
            self.restore_points.reopen_failed_restore(backup_id)
            # Skip the restart: a pod on a runtime the volume may no longer match
            # is worse than none.
            self._mark_update_failed(agent_id, backup_id, previous_image)
            return

        if not self._start_and_wait(agent_id, actor, pinned_image=previous_image):
            self._mark_update_failed(agent_id, backup_id, previous_image)
            return
        logger.info("Managed update rolled back for agent %s", agent_id)
        self.repository.record_managed_update_outcome(
            agent_id, ManagedUpdateOutcome.ROLLED_BACK, restore_point_id=backup_id
        )

    def _free_volume_for_rollback(self, agent_id: UUID, actor: ActorIdentity) -> None:
        with self.repository.lifecycle_lock(agent_id) as acquired:
            if not acquired:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Agent {agent_id} has a lifecycle operation already in progress",
                )
            current = self.repository.get_by_id(agent_id)
            if current is not None and current.status == AgentStatus.RUNNING:
                self._stop_agent_unchecked(current, actor)
        # A start that failed to provision is in ERROR, not RUNNING, so the stop
        # above skipped it — but it may have left its Deployment behind.
        self._teardown_workload(agent_id)
        self._wait_for_volume_release(agent_id)

    def _mark_update_failed(self, agent_id: UUID, backup_id: UUID, previous_image: str) -> None:
        """Leave the Agent in ERROR, ready for the user to restore the backup by hand.

        Pinned to its previous image so the start after that restore lands on
        the runtime that worked, and with no pod holding the volume, since a
        restore refuses while one does.
        """
        try:
            self._teardown_workload(agent_id)
        except Exception:
            logger.exception("Could not remove the workload of agent %s after a failed rollback", agent_id)
        agent = self.repository.get_by_id(agent_id)
        if agent is None:
            return
        _set_failure(agent, update_failed_failure())
        agent.pinned_runtime_image = previous_image
        self.event_delivery_dispatcher.enqueue_immediate(self.repository.save_with_failure_event(agent))
        self.repository.record_managed_update_outcome(
            agent_id, ManagedUpdateOutcome.ROLLBACK_FAILED, restore_point_id=backup_id
        )

    def _wait_for_ready(
        self,
        agent_id: UUID,
        timeout_seconds: int,
        poll_seconds: int = 5,
        *,
        beat: Callable[[], None] | None = None,
    ) -> bool:
        """Poll the Deployment's newest pod until it is ready, fails for good, or time runs out.

        `beat` keeps the operation waiting alive; a managed update's by default."""
        deployment = f"agent-{agent_id}"
        deadline = time.monotonic() + timeout_seconds
        while True:
            if beat is not None:
                beat()
            else:
                self.repository.beat_managed_update(agent_id)
            pod_status, reason = self.k8s.get_pod_readiness(deployment, self.config.k8s_namespace)
            if pod_status == "ready":
                runtime = self.integrations.runtime(agent_id)
                if runtime is None or runtime.authentication_complete:
                    agent = self.repository.get_by_id(agent_id)
                    if agent is not None:
                        self._observe_integration_readiness(agent, pod_status)
                    return True
            if pod_status == "crashed" and self._failed_for_good(deployment, reason):
                return False
            if time.monotonic() >= deadline:
                return False
            time.sleep(poll_seconds)

    def _failed_for_good(self, deployment: str, reason: str | None) -> bool:
        """Whether a pod the readiness check calls 'crashed' will never become ready.

        Image pull errors are not final: the kubelet keeps retrying, and one
        registry blip must not roll an update back. The readiness window bounds
        them instead. A crash loop is final once the container has failed twice,
        so a crashing image does not burn the whole window before rolling back.
        """
        if reason in CRASH_LOOPS:
            return self.k8s.get_pod_restart_count(deployment, self.config.k8s_namespace) >= 2
        return reason in ("CreateContainerConfigError", "CreateContainerError")

    def _wait_for_volume_release(self, agent_id: UUID, *, beat: Callable[[], None] | None = None) -> None:
        """Wait for the stopped pod to let go of the volume.

        Capture and restore wait too, but only for the pod's default grace
        period, and refuse after that so a person can try again. A managed
        update has no one to retry it, so it waits longer here first.
        """
        deadline = time.monotonic() + MANAGED_UPDATE_VOLUME_RELEASE_TIMEOUT_SECONDS
        while self.k8s.has_pods_for_deployment(f"agent-{agent_id}", self.config.k8s_namespace):
            if beat is not None:
                beat()
            else:
                self.repository.beat_managed_update(agent_id)
            if time.monotonic() >= deadline:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=STILL_SHUTTING_DOWN_DETAIL)
            time.sleep(RESTORE_POINT_POD_TERMINATION_POLL_SECONDS)

    # --- what a storage move asks of the Agent -------------------------------------------
    # A move of the Agent's data to a volume of another size (see storage_move.py) runs from a
    # background task holding the move, so these skip the guards a person's start and stop meet.

    def stop_for_storage_move(self, agent_id: UUID, actor: ActorIdentity) -> None:
        """Stop the Agent if it runs, and wait until nothing holds its volume."""
        with self.repository.lifecycle_lock(agent_id) as acquired:
            if not acquired:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Agent {agent_id} has a lifecycle operation already in progress",
                )
            current = self.repository.get_by_id(agent_id)
            if current is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent_id} not found")
            if current.status == AgentStatus.RUNNING:
                self._stop_agent_unchecked(current, actor)
        # A start that failed to provision is in ERROR, not RUNNING, but may have left its
        # Deployment behind.
        self._teardown_workload(agent_id)
        self._wait_for_volume_release(agent_id, beat=lambda: self.repository.beat_storage_move(agent_id))

    def start_for_storage_move(self, agent_id: UUID, actor: ActorIdentity) -> bool:
        """Start the Agent and wait until it is ready. False when it did not come up."""
        try:
            self.restore_points.reconcile_agent(agent_id)
            with self.repository.lifecycle_lock(agent_id) as acquired:
                if not acquired:
                    return False
                current = self.repository.get_by_id(agent_id)
                if current is None:
                    return False
                self._start_agent_unchecked(current, actor)
            return self._wait_for_ready(
                agent_id,
                self.config.agent_update_ready_timeout_seconds,
                poll_seconds=self.config.agent_update_ready_poll_seconds,
                beat=lambda: self.repository.beat_storage_move(agent_id),
            )
        except Exception:
            logger.exception("A storage move could not start agent %s", agent_id)
            return False

    def volume_storage_bytes(self, agent_id: UUID) -> int | None:
        """What the Agent's volume asks for now, or None without a volume or a readable size."""
        claim = self.k8s.get_pvc(f"agent-{agent_id}", self.config.k8s_namespace)
        return _requested_storage_bytes(claim) if claim is not None else None

    def replace_volume(self, agent_id: UUID, storage_bytes: int) -> None:
        """Delete the Agent's volume and create it again, empty, asking for `storage_bytes`.

        Only a storage move does this, with the files in its backup. The claim keeps its name,
        so nothing that mounts it changes. The finished restore point Jobs that mount it go
        first, since their pods would hold its deletion. A volume still being deleted past the
        wait raises, and nothing is created: the move stops there rather than guess.
        """
        agent = self.repository.get_by_id(agent_id)
        if agent is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent_id} not found")
        ns = self.config.k8s_namespace
        name = f"agent-{agent_id}"
        self.restore_points.release_agent_volume(agent_id)
        self.k8s.delete_pvc(name, ns)
        deadline = time.monotonic() + STORAGE_MOVE_VOLUME_DELETE_TIMEOUT_SECONDS
        while self.k8s.get_pvc(name, ns) is not None:
            self.repository.beat_storage_move(agent_id)
            if time.monotonic() >= deadline:
                raise TimeoutError(f"The volume of agent {agent_id} was still being deleted")
            time.sleep(RESTORE_POINT_POD_TERMINATION_POLL_SECONDS)
        self.k8s.create_pvc(
            ns,
            build_pvc(
                agent.id,
                agent.organization_id,
                ns,
                self.config.storage_class or None,
                storage=_storage_quantity_of(storage_bytes),
            ),
        )

    def _teardown_workload(self, agent_id: UUID) -> None:
        """Delete the Deployment so the RWO PVC is free for a restore Job.

        A failed start leaves a (likely crash-looping) Deployment behind, and
        `restore_restore_point` refuses while any pod holds the volume.
        ConfigMap and Secret are left in place — `start_agent` rebuilds both.
        """
        self.k8s.delete_deployment(f"agent-{agent_id}", self.config.k8s_namespace)

    def rebuild_running_agents_for_maintenance(
        self, *, apply: bool, agent_ids: Collection[UUID] | None = None
    ) -> tuple[list[Agent], list[tuple[Agent, Exception]]]:
        """Sequentially rebuild running Agent workloads for an operator maintenance task.

        With `agent_ids`, only those of them that are running are rebuilt; the caller
        compares the returned Agents with what it asked for.

        This is intentionally an operator-only seam used by the cutover CLI; no HTTP
        route exposes this cross-Organization lifecycle authority.
        """
        agents = self.repository.find_all_running()
        if agent_ids is not None:
            wanted = set(agent_ids)
            agents = [agent for agent in agents if agent.id in wanted]
        if not apply:
            return agents, []
        actor = ActorIdentity(type=ActorIdentityType.SYSTEM, id="agent-maintenance")
        restarted: list[Agent] = []
        failures: list[tuple[Agent, Exception]] = []
        for agent in agents:
            try:
                with self.repository.lifecycle_lock(agent.id) as acquired:
                    if not acquired:
                        raise RuntimeError(f"Agent {agent.id} has a lifecycle operation already in progress")
                    current = self.repository.get_by_id(agent.id)
                    if current is None:
                        raise RuntimeError(f"Agent {agent.id} not found")
                    if managed_update_in_flight(current):
                        raise RuntimeError(f"Agent {agent.id} has a managed update in progress")
                    if storage_move_unfinished(current):
                        raise RuntimeError(f"Agent {agent.id} has a storage move that has not finished")
                    stopped = self._stop_agent_unchecked(current, actor)
                    started = self._start_agent_unchecked(stopped, actor)
                if started.status != AgentStatus.RUNNING:
                    failures.append((agent, RuntimeError(f"restart completed with status {started.status.value}")))
                    continue
                restarted.append(started)
            except Exception as exc:
                logger.exception("Maintenance rebuild failed for agent %s", agent.id)
                failures.append((agent, exc))
        return restarted, failures

    def live_agent_ids(self, organization_id: UUID) -> list[UUID]:
        """An Organization's non-deleted Agents. Background work only (the scheduled
        anomaly check): no caller and no authorization scope."""
        return self.repository.find_live_ids_by_org(organization_id)

    def live_agent_names(self, organization_id: UUID) -> dict[UUID, str]:
        """An Organization's non-deleted Agents' names, by id. No authorization scope: for
        a caller that already holds an Organization-wide Permission (the Organization's
        unusual activity list)."""
        return self.repository.find_live_names_by_org(organization_id)

    def agent_name(self, agent_id: UUID) -> str | None:
        """An Agent's name, or None once it is deleted. Background work only (the
        unusual activity alert): no caller and no authorization scope."""
        agent = self.repository.get_by_id(agent_id)
        return agent.name if agent is not None else None

    def agent_created_at(self, agent_id: UUID) -> dt.datetime | None:
        """When an Agent was created, or None once it is deleted. Background work only (the
        activity review, which starts no earlier): no caller and no authorization scope."""
        agent = self.repository.get_by_id(agent_id)
        return agent.created_at if agent is not None else None

    def agent_job_profile(self, agent_id: UUID) -> AgentJobProfile | None:
        """What an Agent is set up to do: its pinned template's name, description and
        instructions (IDENTITY.md then AGENTS.md, as written), the providers it is
        connected to and its skills' names. None once it is gone. Background work only
        (the anomaly check and activity review): no caller and no authorization scope."""
        agent = self.repository.get_by_id(agent_id)
        if agent is None:
            return None
        template = self.template_repository.get_pinned_template(agent)
        instructions = (
            "\n\n".join(text.strip() for text in (template.identity_md, template.agents_md) if text and text.strip())
            if template is not None
            else ""
        )
        return AgentJobProfile(
            name=template.template_name if template is not None else None,
            description=template.description if template is not None else None,
            instructions=instructions or None,
            integrations=tuple(
                sorted(
                    {
                        SecretProvider(secret.provider).value
                        for secret in self.repository.get_secrets_for_agent(agent_id)
                    }
                )
            ),
            skills=tuple(
                sorted(skill.name for _, skill in self.skill_repository.get_agent_skills_with_details(agent_id))
            ),
        )

    def count_active_agents(self, organization_id: UUID) -> int:
        """Number of non-deleted agents in an org. Used by other domains (e.g. org
        deletion) to decide whether an org can be safely torn down."""
        return self.repository.count_active_by_org(organization_id)

    def delete_agent(self, agent_id: UUID, context: CurrentUserContext, confirm_name: str | None = None) -> None:
        """Delete the Agent; with confirm_name, only while that is still its name."""
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_DELETE)
        ns = self.config.k8s_namespace

        self.restore_points.reconcile_agent(pod_agent_id(agent))
        with self.repository.lifecycle_lock(agent.id) as acquired:
            if not acquired:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Agent {agent_id} has a lifecycle operation already in progress",
                )
            current = self.repository.get_by_id(agent.id)
            if current is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent_id} not found")
            if confirm_name is not None and confirm_name != current.name:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=CONFIRM_NAME_MISMATCH_DETAIL
                )
            pod = self.pod_of(current)
            _refuse_during_managed_update(pod)
            refuse_during_storage_move(pod)
            if self.restore_points.has_blocking_operation(pod.id):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=RESTORE_POINT_IN_FLIGHT_DETAIL,
                )

            bots: list[Agent] = []
            if current.parent_agent_id is None:
                bots = self.repository.find_live_bots(current.id)
                name = f"agent-{current.id}"
                self.k8s.delete_deployment(name, ns)
                self.k8s.delete_service(name, ns)
                self.k8s.delete_pvc(name, ns)
                self.k8s.delete_secret(name, ns)
                self.k8s.delete_config_map(name, ns)
                # A Bot deleted while its Parent ran keeps its ConfigMap and Secret until the
                # Parent stops. A deleted Parent never stops again, so they go now.
                for bot in [*bots, *self.repository.find_deleted_bots(current.id)]:
                    self.k8s.delete_secret(f"agent-{bot.id}", ns)
                    self.k8s.delete_config_map(f"agent-{bot.id}", ns)
                self.restore_points.purge_agent(current.id)

            removed = [*bots, current]
            actor = resolve_actor_identity(context, agent.organization_id)
            actor_display = context.user.full_name or context.user.email
            delivery_ids = [
                delivery_id
                for target in removed
                for delivery_id in self.repository.soft_delete_with_event(
                    target, actor=actor, actor_display=actor_display
                ).delivery_ids
            ]
        self.event_delivery_dispatcher.enqueue_immediate(delivery_ids)

        for target in removed:
            if target.litellm_key_encrypted:
                try:
                    plaintext_key = decrypt_token(target.litellm_key_encrypted, self.config.agent_token_encryption_key)
                    self.litellm.block_key(plaintext_key)
                except Exception:
                    logger.warning("Could not block LiteLLM key for agent %s", target.id)

    def list_models(self, context: CurrentUserContext, catalog: bool = False) -> list[dict]:
        """Returns the Organization's pool as picker options: the allowlisted models of every live
        connection open to it, OpenRouter's from its catalogue and the others' from their stored
        models, or none while no connection is open to it.

        The Organization's resolved default model is flagged is_default and listed first, and is
        appended when missing while its connection is open, so the frontend and backend agree on
        which model an Agent inherits without a second request. It is normally already in the
        filtered list, since an Organization picks its default from its own allowlist; the append
        only fires for an Organization following a platform default its allowlist does not cover.
        """
        org_id = self._org_id(context)
        self.authorization.require_collection_scope(context, PermissionKey.AGENT_CREATE)
        if catalog:
            self.authorization.policy.require(
                context,
                org_id,
                PermissionKey.ORGANIZATION_UPDATE,
                detail="You don't have permission to view the full model catalog.",
            )
        open_connections = self.llm_provider_access.open_models(org_id)
        if not open_connections:
            return []

        allowed_models: list[str] = []
        if not catalog:
            listed_models = self.organization_lookup.get_allowed_models(org_id)
            if listed_models is None:
                raise HTTPException(status_code=404, detail="Organization not found")
            allowed_models = listed_models

        options: list[dict] = []
        for connection, models in open_connections:
            if connection.slug == OPENROUTER_SLUG:
                raw_catalog = self.openrouter.list_models()
                offered = raw_catalog if catalog else filter_models_by_allowlist(raw_catalog, allowed_models)
                options.extend(
                    {
                        "value": f"litellm/openrouter/{model['id']}",
                        "label": model["name"],
                        "contextLength": model.get("context_length"),
                        "pricing": model.get("pricing"),
                        "connection": connection.name,
                    }
                    for model in offered
                )
                continue
            for model in models:
                value = f"litellm/{connection.slug}/{model.model_id}"
                if catalog or is_model_allowed(value, allowed_models):
                    options.append(
                        {
                            "value": value,
                            "label": model.model_id,
                            "contextLength": None,
                            "pricing": {
                                "prompt": str(model.input_cost_per_token),
                                "completion": str(model.output_cost_per_token),
                            },
                            "connection": connection.name,
                        }
                    )

        default_value = self.agent_settings_lookup.resolve_default_model(org_id)
        default_connection = next(
            (
                connection
                for connection, _ in open_connections
                if default_value and pool_name(default_value).startswith(f"{connection.slug}/")
            ),
            None,
        )
        if default_connection is not None and not any(o["value"] == default_value for o in options):
            options.append(
                {
                    "value": default_value,
                    "label": pool_name(default_value).removeprefix(f"{default_connection.slug}/"),
                    "contextLength": None,
                    "pricing": None,
                    "connection": default_connection.name,
                }
            )

        # Stable sort puts the default first while preserving the pool's order.
        options.sort(key=lambda o: o["value"] != default_value)
        for option in options:
            option["isDefault"] = option["value"] == default_value
        return options

    def _backfill_google_client_credentials(self, decrypted: dict[SecretProvider, Any]) -> None:
        """Inject the server-owned OAuth client when a Google-backed secret omits it.

        Backfill only when empty so a user-supplied client (the one the refresh token
        was issued under) keeps working.
        """
        for provider in _GOOGLE_OAUTH_PROVIDERS:
            content = decrypted.get(provider)
            if isinstance(content, (GoogleWorkspaceContent, GmailContent)):
                if not content.client_id:
                    content.client_id = self.config.google_cloud_client_id
                if not content.client_secret:
                    content.client_secret = self.config.google_cloud_client_secret

    def _refuse_forgetting_granted_sites(self, agent_id: UUID) -> None:
        """Removing SharePoint would forget sites still granted to the Teams app, which its next
        agent could reach; an administrator's removal sign-in revokes them and disconnects it."""
        secret = self.repository.get_secret(agent_id, SecretProvider.SHAREPOINT)
        if secret is None or secret.content is None:
            return
        content = decrypt_content(SecretProvider.SHAREPOINT, secret.content, self.config.agent_token_encryption_key)
        if isinstance(content, SharePointContent) and content.mode == "selected_sites":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=SITES_STILL_GRANTED)

    def _validate_live_integration(self, provider: SecretProvider, content: Any) -> None:
        """Validate submitted credentials with the provider before they are persisted.

        The browser can be modified, so any client-side preflight is advisory only. This
        method receives the exact content from the current request and runs the provider
        validator before Agent creation allocates a LiteLLM key or opens its persistence
        transaction, and before an Agent update changes any credential. Providers without
        a live validator still receive schema validation;
        their credentials remain eligible for the existing on-demand validation endpoint.
        """
        provider = SecretProvider(provider)
        validator = PROVIDER_VALIDATORS.get(provider)
        if validator is None:
            return

        validation_content = content
        if provider in _GOOGLE_OAUTH_PROVIDERS and isinstance(content, (GoogleWorkspaceContent, GmailContent)):
            # The stored payload may intentionally omit the deployment-owned OAuth client;
            # validate with the same server-side backfill used during runtime materialization
            # without changing the caller's encrypted payload.
            validation_content = content.model_copy(deep=True)
            self._backfill_google_client_credentials({provider: validation_content})

        try:
            result = validator(validation_content)
        except Exception as exc:
            logger.warning(
                "Live integration validation raised for provider %s (%s)",
                provider.value,
                type(exc).__name__,
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"{PROVIDER_DISPLAY_NAMES[provider]} could not be validated; try again.",
            ) from exc

        if not result.valid:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(result.error or f"{PROVIDER_DISPLAY_NAMES[provider]} credential is invalid."),
            )

    def validate_integration(self, agent_id: UUID, provider: SecretProvider, context: CurrentUserContext) -> dict:
        """Validate an existing secret on demand. Never persists — returns result directly."""
        org_id = self._org_id(context)
        self.authorization.require_action(context, agent_id, PermissionKey.AGENT_SECRET_MANAGE)
        secret = self.repository.get_secret(agent_id, provider)
        if secret is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No {provider.value} credential configured for this agent",
            )
        validator = PROVIDER_VALIDATORS.get(provider)
        if validator is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"No validator available for {provider.value}",
            )
        if secret.shared_credential_id:
            shared = self.shared_credential_repository.get_by_ids_and_org([secret.shared_credential_id], org_id)
            if not shared:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Referenced shared credential no longer exists",
                )
            ciphertext = shared[0].content
        else:
            ciphertext = secret.content
        assert ciphertext is not None
        try:
            content = decrypt_content(provider, ciphertext, self.config.agent_token_encryption_key)
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"The stored {PROVIDER_DISPLAY_NAMES[provider]} integration settings are no longer valid "
                    f"({content_validation_problems(exc)}). Edit the integration and save it again."
                ),
            ) from exc
        self._backfill_google_client_credentials({provider: content})
        result = validator(content)  # type: ignore[arg-type]
        return format_validation_result(result)

    def get_runtime_diagnostics(self, agent_id: UUID, context: CurrentUserContext) -> AgentRuntimeDiagnosticsRead:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.ACTIVITY_READ)
        refuse_on_bot(agent)
        if agent.status != AgentStatus.RUNNING:
            return AgentRuntimeDiagnosticsRead(observed_at=dt.datetime.now(dt.UTC))
        try:
            return AgentRuntimeDiagnosticsRead.model_validate(
                self.k8s.get_runtime_diagnostics(f"agent-{agent.id}", self.config.k8s_namespace)
            )
        except Exception:
            logger.exception("Runtime diagnostics unavailable for agent %s", agent.id)
            raise HTTPException(status_code=503, detail="Runtime diagnostics are temporarily unavailable") from None

    def get_agent_health(self, agent_id: UUID, context: CurrentUserContext) -> AgentHealthRead:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.ACTIVITY_READ)

        if agent.status not in (AgentStatus.ERROR, AgentStatus.RUNNING):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Agent {agent_id} is not running",
            )

        health = self.agent_health(agent)
        if health is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"status": "error", "reason": "unreachable"},
            )
        return health

    def agent_health(self, agent: Agent) -> AgentHealthRead | None:
        """What the pod and the Agent's own healthz say, for an Agent already authorized.

        The callers authorize: the Organization route requires `activity.read` on the Agent,
        and the Platform resource usage page sits behind `require_platform_admin`. None means
        the healthz server could not be reached, which the Organization route answers with a
        503. A stopped Agent has no health and is not asked about.
        """
        if agent.status == AgentStatus.ERROR:
            return self._error_health(agent)

        name = f"agent-{pod_agent_id(agent)}"
        pod_status, pod_reason = self.k8s.get_pod_readiness(name, self.config.k8s_namespace)
        self._observe_integration_readiness(agent, pod_status)
        return self._health_from(agent, pod_status, pod_reason, lambda: self._fetch_healthz(name))

    def agents_health(self, agent_ids: Collection[UUID], context: CurrentUserContext) -> list[AgentHealthItemRead]:
        """``agent_health`` for a list of Agents, as the Team and Usage pages show them.

        Only the Agents the viewer may read activity for, and only running or failed ones;
        the rest are left out rather than refused. The pods' readiness comes from one cluster
        read and their healthz from parallel calls, so the list costs one request, not one
        per Agent. A pod that cannot be reached reads ``error`` with no reason: what the UI
        makes of the single-Agent route's 503, so a reason never surfaces as a banner.
        """
        scope = self.authorization.authorization_scope(context, PermissionKey.ACTIVITY_READ)
        agents = [
            agent
            for agent in self.repository.list_active_in_scope(agent_ids, scope)
            if agent.status in (AgentStatus.ERROR, AgentStatus.RUNNING)
        ]
        running = [agent for agent in agents if agent.status == AgentStatus.RUNNING]
        pod_of = {agent.id: f"agent-{pod_agent_id(agent)}" for agent in running}
        readiness = self.k8s.get_pods_readiness(set(pod_of.values()), self.config.k8s_namespace) if running else {}
        for agent in running:
            self._observe_integration_readiness(agent, readiness[pod_of[agent.id]][0])

        # Only the pods of the Agents the viewer may read, whatever else readiness holds.
        ready_pods = {pod for pod in set(pod_of.values()) if readiness[pod][0] == "ready"}
        futures = {pod: _HEALTHZ_FETCHES.submit(self._fetch_healthz, pod) for pod in ready_pods}
        wait_for_futures(futures.values(), timeout=_HEALTHZ_BATCH_DEADLINE_SECONDS)
        healthz = {pod: future.result() if future.done() else None for pod, future in futures.items()}

        items = []
        for agent in agents:
            if agent.status == AgentStatus.ERROR:
                health = self._error_health(agent)
            else:
                pod = pod_of[agent.id]
                pod_status, pod_reason = readiness[pod]
                health = self._health_from(agent, pod_status, pod_reason, lambda pod=pod: healthz.get(pod))
            health = health or AgentHealthRead(status="error")
            items.append(AgentHealthItemRead(agent_id=agent.id, status=health.status, reason=health.reason))
        return items

    @staticmethod
    def _error_health(agent: Agent) -> AgentHealthRead:
        stored = _stored_provisioning_error(agent)
        return AgentHealthRead(status="error", reason=stored.display_message if stored else None)

    def _fetch_healthz(self, pod_name: str) -> dict | None:
        """The pod's own healthz report, or None when it cannot be reached."""
        try:
            return self.k8s.fetch_agent_healthz(pod_name, self.config.k8s_namespace)
        except RuntimeError:
            return None
        except Exception:
            # The port-forward fallback asks the cluster for the pod, which can time out.
            logger.warning("Healthz unreachable for %s", pod_name, exc_info=True)
            return None

    def _health_from(
        self,
        agent: Agent,
        pod_status: str | None,
        pod_reason: str | None,
        healthz: Callable[[], dict | None],
    ) -> AgentHealthRead | None:
        """A running Agent's health from its pod's readiness, asking the pod's healthz (and
        for a Bot, whether its Parent serves it) only once the pod is ready."""
        if pod_status == "crashed":
            return AgentHealthRead(status="crashed", reason=friendly_pod_reason(pod_reason))
        if pod_status != "ready":
            return AgentHealthRead(status="initializing")

        data = healthz()
        if data is None:
            return None
        if agent.parent_agent_id is not None:
            if "served_bots" not in data:
                return AgentHealthRead(status="initializing")
            if str(agent.id) not in data["served_bots"]:
                return AgentHealthRead(status="error", reason=BOT_STARTUP_MESSAGE)
        return AgentHealthRead.model_validate(data)

    def runtime_restarts(self, agent: Agent) -> AgentRuntimeDiagnosticsRead | None:
        """Restarts and why the last one ended, without any log text.

        For an Agent already authorized by a caller outside the activity log boundary (the
        Platform view), so it never asks the cluster for logs. None when the cluster could
        not be asked.
        """
        if agent.status != AgentStatus.RUNNING:
            return AgentRuntimeDiagnosticsRead(observed_at=dt.datetime.now(dt.UTC))
        try:
            return AgentRuntimeDiagnosticsRead.model_validate(
                self.k8s.get_runtime_diagnostics(f"agent-{agent.id}", self.config.k8s_namespace, include_logs=False)
            )
        except Exception:
            logger.exception("Runtime diagnostics unavailable for agent %s", agent.id)
            return None
