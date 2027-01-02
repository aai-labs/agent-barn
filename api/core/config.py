import ipaddress
from functools import lru_cache
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlparse
from uuid import UUID

from dotenv import load_dotenv
from pydantic import Field, PostgresDsn, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings

ROOT_ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
# How many Agents an Organization that isn't a trial may run when nothing else says.
DEFAULT_ORGANIZATION_AGENT_LIMIT = 10
DEFAULT_AGENT_IDLE_AUTOSTOP_DAYS = 7
load_dotenv(ROOT_ENV_PATH, override=False)

DEFAULT_POSTHOG_PROJECT_TOKEN = "phc_AjhfVLSegE5yXsARYYJsGJDC3bwBPdKfUD3dLvoLjbw7"
DEFAULT_POSTHOG_HOST = "https://eu.i.posthog.com"
LOCAL_HOSTNAMES = frozenset({"localhost"})
LOCAL_HOST_SUFFIXES = (".localhost",)
URL_SCHEME_SEPARATOR = "://"


class Config(BaseSettings):
    db_connection_url: PostgresDsn
    # Each process's own pool of connections to PgBouncer, which holds the real limit on
    # PostgreSQL connections (docs/architecture/connection-pooling.md). A process keeps
    # up to db_pool_size open while idle and opens up to db_max_overflow more under load.
    db_pool_size: int = Field(default=5, ge=1)
    db_max_overflow: int = Field(default=35, ge=0)
    secret_signing_key: str
    platform_admin_credentials: str
    platform_admin_full_name: str = "Super User"
    # Cloudflare Email Sending. The token needs the "Email Sending: Edit" permission and
    # must belong to the account identified by cloudflare_account_id.
    cloudflare_account_id: str | None = None
    cloudflare_api_token: str | None = None
    # Visible "From" address, e.g. noreply@mail.agentbarn.dev. Its domain MUST be onboarded
    # and Verified for Email Sending in that account or Cloudflare rejects the send.
    # Each environment sends from its own `mail.`-style subdomain so a damaged sending
    # reputation can't reach the root domain (website, logins) or another environment.
    sender_email: str | None = None
    email_from_name: str = "Agent Barn"
    agent_email_domain: str = ""
    agent_email_mailbox: str = "agent"
    email_inbound_secret: str = ""
    # Bytes of emailed files one Email Connection may store in any 24 hours; 0 keeps none.
    # An open sender policy lets anyone write into the Agent's storage, so this bounds it.
    email_attachment_daily_bytes: int = Field(default=100 * 1024 * 1024, ge=0)

    environment: str = "local"
    web_app_url: str = "http://localhost:3000"
    mcp_public_base_url: str = ""
    # Where Platform Administrators open the job engine's own dashboard, linked from
    # environment health. Empty: the environment gives it no address (port-forward only).
    job_engine_dashboard_url: str = ""
    access_token_expire_minutes: int | None = None
    refresh_token_expire_days: int | None = None

    k8s_kubeconfig_path: str | None = None
    k8s_namespace: str = "agent-farm"
    # StorageClass for PVCs the API provisions (agent pods). Empty falls through
    # to the cluster's default StorageClass.
    storage_class: str = ""
    # Whether that storage holds a volume to the size it asks for. local-path does not, so
    # an Agent can store more than its Agent Storage Size and the product says so. Set
    # true only for storage that enforces it (Ceph RBD, cloud disks).
    storage_enforces_size: bool = False

    # Empty endpoint disables files only. Data keys live encrypted in per-Agent journals.
    artifact_s3_endpoint_url: str = ""
    # Private Garage management authority: API provisioning and operator cleanup only.
    artifact_provisioner_url: str = ""
    artifact_provisioner_token: str = Field(default="", repr=False)
    artifact_runtime_base_url: str = "http://agentbarn-api:8000/api/v1/agent-artifacts/runtime"
    artifact_max_bytes: int = Field(default=25 * 1024 * 1024, ge=1, le=100 * 1024 * 1024)
    artifact_link_max_seconds: int = Field(default=3600, ge=900, le=86400)
    artifact_retention_days: int = Field(default=30, ge=1, le=3650)

    api_image: str = ""
    restore_point_size: str = "1Gi"
    restore_point_max_per_agent: int = Field(default=5, ge=1, le=50)
    restore_point_capture_timeout_seconds: int = Field(default=900, ge=60, le=7200)
    restore_point_restore_timeout_seconds: int = Field(default=1800, ge=60, le=7200)
    # 0 turns scheduled snapshots off.
    restore_point_schedule_interval_minutes: int = Field(default=360, ge=0, le=10080)
    restore_point_scheduled_max_per_agent: int = Field(default=4, ge=1, le=50)
    # Across all Agents. Each capture Job counts its memory limit against the namespace quota.
    restore_point_schedule_max_concurrent: int = Field(default=2, ge=1, le=20)
    # Where new restore point archives are stored: "pvc" (one volume each) or "garage"
    # (the Agent's restore point bucket). Existing restore points are always read from
    # where they were stored, so switching back is safe.
    restore_point_storage: Literal["pvc", "garage"] = "pvc"
    # Garage bucket quota per Agent, and the byte budget a capture Job is held to.
    restore_point_max_bytes_per_agent: int = Field(default=200 * 1024**3, ge=1024**3)
    # Free space Garage must keep after a capture, so restore points never crowd out artifacts.
    restore_point_garage_min_free_bytes: int = Field(default=20 * 1024**3, ge=0)
    # Garage's S3 endpoint as restore point Job pods reach it. Empty uses ARTIFACT_S3_ENDPOINT_URL.
    restore_point_s3_job_endpoint_url: str = ""
    # Moving restore points still on volumes into Garage, driven by reconciliation. Off
    # until an environment has switched new archives to Garage.
    restore_point_transfer_enabled: bool = False
    # Transfers running at once. Each Job's memory limit counts against the namespace quota.
    restore_point_transfer_max_concurrent: int = Field(default=1, ge=1, le=10)
    # Tries per restore point before its transfer stops and waits for an operator.
    restore_point_transfer_max_attempts: int = Field(default=5, ge=1, le=20)
    # Days a moved restore point keeps its old volume, so the move can be undone.
    # Never 0: a lost copy is recovered from that volume, and nothing else holds it.
    restore_point_transfer_pvc_grace_days: int = Field(default=7, ge=1, le=90)
    # How long a managed update waits for the new pod to report ready before it
    # rolls back, counted from when the start returns. It has to cover pulling
    # an image the node has never seen, init, the start script's installs, and
    # the probe's 30s initial delay. The readiness probe sets no upper bound of
    # its own: failures only mark the pod unready and probing goes on.
    agent_update_ready_timeout_seconds: int = Field(default=600, ge=30, le=3600)
    agent_update_ready_poll_seconds: int = Field(default=5, ge=0, le=60)

    openclaw_image: str = ""
    hermes_image: str = ""
    agent_token_encryption_key: str = ""
    litellm_api_key: str = ""
    litellm_base_url: str = ""
    litellm_secret_name: str = "litellm"
    agent_litellm_base_url: str = ""
    agent_image_pull_secret: str = ""
    # Callback address Agent pods use to report workflow step outcomes.
    workflow_runtime_base_url: str = "http://agentbarn-api:8000/workflow-runtime/v1"
    agent_default_model: str = "litellm/openrouter/z-ai/glm-5.2"
    organization_creation_limit: int = 5
    # Percentages of an Organization's limit at which it is notified. Empty falls back
    # to the default; 100 is always meaningful because it is the enforcement boundary.
    organization_llm_budget_alert_thresholds: str = "80,100"
    # Model spend limits (USD) a new Organization and a new Agent start with. Required:
    # nobody should be uncapped just because an administrator has not got to them yet.
    # A platform administrator changes an Organization's afterwards; the Organization
    # divides its own allowance among its Agents.
    organization_default_llm_budget_usd: float = Field(ge=0, allow_inf_nan=False)
    agent_default_llm_budget_usd: float = Field(ge=0, allow_inf_nan=False)
    # Idle autostop: the daily `agent-autostop` CronJob stops a running Agent nobody has used
    # for this many days (docs/features/agents.md#idle-autostop). The platform policy until a
    # Platform Administrator saves one in Platform settings; while it is on, its days are the
    # most any Organization gets. The bounds match the settings' (1 to 90 days).
    agent_idle_autostop_enabled: bool = True
    agent_idle_autostop_days: int = Field(default=DEFAULT_AGENT_IDLE_AUTOSTOP_DAYS, ge=1, le=90)
    # Whether the daily `agent-leftover-report` job also removes what it proves left behind by
    # deleted Agents (docs/features/agents.md#leftover-report). Off: it only reports.
    agent_leftover_cleanup_enabled: bool = False
    # Buying credit with Stripe. A Platform Administrator turns payments on in the billing
    # settings, which needs both. The webhook is served whenever its secret is set, so
    # payments made before payments were turned off, and their refunds and disputes, still land.
    stripe_secret_key: str | None = None
    stripe_webhook_secret: str | None = None
    # Lets an Owner subscribe to a paid Tier with a pretend payment, for demonstrations
    # without a payment provider. Off by default; never turn it on where customers pay.
    tiers_mock_payments: bool = False
    # How many Agents an Organization that is not a trial may run, unless a Platform
    # Administrator sets its own limit, until a Platform Administrator saves a default
    # on the platform settings page. Unset (or empty) is 10.
    organization_default_agent_limit: int = Field(default=DEFAULT_ORGANIZATION_AGENT_LIMIT, ge=1)
    # The API's own public base URL, used to show callers where to reach an Agent
    # Webhook or a Teams Connection. Deployments set it from API_HOST; locally it is
    # derived below, because the host port is the only thing that makes it up.
    api_external_url: str = ""
    # Host-side port the API is published on (compose maps it to 8000 in-container).
    api_port: int = 8000
    # Agent workloads and the API run in the same namespace, so the short Service
    # name is portable between staging and production.
    ingest_base_url: str = "http://agentbarn-api:8001/ingest/v1"
    # The credential gateway is a separate deployment because it sits on the request path
    # of every agent tool call; agent workloads reach it by Service name in-namespace.
    credential_gateway_base_url: str = "http://agentbarn-api-gateway:8003/gateway/v1"
    egress_proxy_url: str = "http://agentbarn-api-egress:3128"
    memory_base_url: str = "http://agentbarn-api-memory:8003/memory/v1"
    # Where the product API reaches the gateway's read-only viewer; Agents never use it.
    memory_view_base_url: str = "http://agentbarn-api-memory:8003/memory/view/v1"
    # Non-secret SHA-256 hashes of current and retired Hindsight LiteLLM keys.
    memory_litellm_key_hashes: str = ""

    memory_runtime_service_key: str = ""

    memory_default_model: str = "openrouter/openai/gpt-4.1-mini"
    # Used until a Platform Administrator chooses a Playbook Extraction model.
    playbook_default_model: str = "openrouter/openai/gpt-4.1-mini"
    # Used until a Platform Administrator chooses a decision model.
    decision_default_model: str = "openrouter/typesafe/jev-1.14"
    memory_litellm_active_key_hash: str = ""

    hindsight_base_url: str = ""
    hindsight_api_key: str = ""
    hindsight_request_timeout_seconds: int = Field(default=120, ge=1, le=600)
    # Gateway recall, whole-exchange deadlines. `low` budget is automatic recall, which
    # Hermes abandons after 8 s and OpenClaw after 10 s; a Hermes call still running
    # blocks its recall on later turns. `mid`/`high` is `agentbarn-memory recall`,
    # which waits 20 s.
    hindsight_recall_timeout_seconds: int = Field(default=10, ge=1, le=600)
    hindsight_explicit_recall_timeout_seconds: int = Field(default=18, ge=1, le=600)
    communications_base_url: str = (
        "http://agentbarn-api-communications.agent-farm.svc.cluster.local:8002/communications/v1"
    )
    # Where the API relays runtime-owned Teams activities. Local Docker/k3d
    # cannot resolve cluster DNS, so compose overrides this with a port-forward.
    teams_runtime_webhook_url: str = "http://agent-{agent_id}.{namespace}.svc.cluster.local:3978/api/messages"
    agent_trigger_url: str = (
        "http://agent-{agent_id}.{namespace}.svc.cluster.local:{port}/agent-triggers/v1/invocations"
    )
    skip_slack_token_validation: bool = False
    skip_telegram_token_validation: bool = False
    skip_discord_token_validation: bool = False
    skip_teams_token_validation: bool = False
    # Shown to Teams administrators reviewing a generated app package. Must be
    # publicly reachable or Teams rejects the upload.
    teams_publisher_name: str = "Agent Barn"
    teams_publisher_website_url: str = "https://agentbarn.dev"
    teams_privacy_url: str = "https://aai-labs.com/privacy"
    teams_terms_url: str = "https://aai-labs.com/terms"
    slack_directory_cache_ttl_seconds: int = 600
    # Content-free Communication journal history is pruned by Communications
    # maintenance after this many days.
    communication_journal_retention_days: int = Field(default=31, ge=1, le=3650)
    # Agent Barn's own Telegram bot, shared by every Agent on the agentbarn_telegram
    # Platform. The platform is offered only when both are set. The API reads only
    # the bot's id from the token; the Communications process alone calls Telegram
    # with it, and Agents get a per-Connection stand-in.
    agentbarn_telegram_bot_token: str = ""
    agentbarn_telegram_bot_username: str = ""
    # Where the Communications process delivers a linked user's updates to their
    # Agent's Telegram webhook. Local Docker/k3d cannot resolve cluster DNS.
    agentbarn_telegram_runtime_webhook_url: str = "http://agent-{agent_id}.{namespace}.svc.cluster.local:8443/telegram"
    # Calls per second Agents may make through the shared bot: in total, kept under
    # Telegram's limit of about 30, and per Organization, so no one Organization can
    # use up the bot for the others.
    agentbarn_telegram_bot_rate_per_second: float = Field(default=25, gt=0)
    agentbarn_telegram_organization_rate_per_second: float = Field(default=5, gt=0)

    # Socket timeout for Slack Web API calls. Large sweeps (e.g. users.list can be
    # ~320KB) are slow over a poor link; too tight a timeout cuts the body off
    # mid-stream (IncompleteRead). Generous default; in-cluster latency is low.
    slack_request_timeout_seconds: int = 30

    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_models_cache_ttl_seconds: int = 3600
    # TTL for the credits poll behind agentbarn_openrouter_credits_remaining
    # (GET /key with the inference key above; no management key involved).
    openrouter_credits_cache_ttl_seconds: int = 300

    # The in-namespace Prometheus (helm/monitoring) that stores each Agent's CPU and
    # memory. Empty means resource usage reports "not configured", which is the normal
    # local state until `make dev-monitoring`. Prometheus requires basic auth; the
    # password is the monitoring release's MONITORING_WEB_PASSWORD.
    prometheus_url: str = ""
    prometheus_username: str = "monitoring"
    prometheus_password: str = ""
    prometheus_timeout_seconds: float = Field(default=5, gt=0, le=30)

    # Whether environment health reads each node's kubelet for how full volumes are. Set it
    # only where the API's account is granted `get nodes/stats` (k8s/kubelet-stats-reader.yaml,
    # which deploy.sh applies with KUBELET_STATS_SERVICE_ACCOUNT): without the grant every
    # load would send the API's token to each node only to be refused.
    kubelet_stats_enabled: bool = False

    # Threads the product API runs sync routes and dependencies on (AnyIO's default is
    # 40). A request waiting on the cluster, a pod or Prometheus holds one while it waits,
    # so too few lets a burst of slow calls queue every other request behind them. Database
    # sessions are opened per repository call, not per request, so a waiting thread holds
    # no connection and this can exceed the connection pool.
    api_thread_limit: int = Field(default=100, ge=1, le=400)

    redis_url: str = "redis://localhost:6379/0"

    # Comma-separated glob patterns (fnmatch) matched against OpenRouter model
    # ids to limit what the model picker offers, e.g. "z-ai/glm-5.2,openai/gpt-5*".
    # Empty allows the full catalogue.
    agent_model_allowlist: str = ""

    # Shared Google OAuth 2.0 "Web application" client used by the "Authenticate
    # with Google" flow when a user connects the Gmail skill. The refresh token is
    # minted per-agent; these app-owned credentials are never shown to users and are
    # injected into the agent's aai-cli gmail-work profile at start time.
    google_cloud_client_id: str = ""
    google_cloud_client_secret: str = ""

    onedrive_sync_client_id: str = ""
    onedrive_sync_client_secret: str = ""

    agent_firecrawl_base_url: str = ""
    agent_firecrawl_api_key: str = ""

    analytics_enabled: bool = True
    analytics_posthog_host: str = DEFAULT_POSTHOG_HOST
    analytics_posthog_project_token: str = DEFAULT_POSTHOG_PROJECT_TOKEN

    @field_validator("analytics_enabled", mode="before")
    @classmethod
    def blank_switch_is_off(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return False
        return value

    @property
    def is_analytics_enabled(self) -> bool:
        return self.analytics_enabled and bool(self.analytics_posthog_project_token.strip())

    @property
    def web_app_host(self) -> str:
        url = self.web_app_url.strip()
        if URL_SCHEME_SEPARATOR not in url:
            url = f"//{url}"
        try:
            host = urlparse(url).hostname or ""
        except ValueError:
            return ""
        return host.rstrip(".").lower()

    @property
    def mcp_base_url(self) -> str:
        return (self.mcp_public_base_url.strip() or self.web_app_url.strip()).rstrip("/")

    @property
    def oauth_issuer(self) -> str:
        return f"{self.mcp_base_url}/api/v1/oauth"

    def organization_mcp_url(self, organization_id: UUID) -> str:
        return f"{self.mcp_base_url}/api/v1/organizations/{organization_id}/mcp"

    def protected_resource_metadata_url(self, organization_id: UUID) -> str:
        return f"{self.mcp_base_url}/.well-known/oauth-protected-resource/api/v1/organizations/{organization_id}/mcp"

    @property
    def is_local_installation(self) -> bool:
        host = self.web_app_host
        if not host or host in LOCAL_HOSTNAMES or host.endswith(LOCAL_HOST_SUFFIXES):
            return True
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            return False
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        return address.is_loopback or address.is_unspecified

    @model_validator(mode="after")
    def local_api_external_url(self) -> Self:
        """Fill the API's public URL for local runs, where it is always this host.

        Left empty elsewhere on purpose: a deployment that forgot to set it should
        show no URL rather than hand a caller a localhost one that silently fails.
        """
        if not self.api_external_url and self.environment == "local":
            self.api_external_url = f"http://localhost:{self.api_port}"
        return self

    @model_validator(mode="after")
    def agent_default_within_organization_default(self) -> Self:
        """An Agent's limit may never exceed its Organization's, so a default that did
        would put every new Agent in breach from its first call."""
        if self.agent_default_llm_budget_usd > self.organization_default_llm_budget_usd:
            raise ValueError("AGENT_DEFAULT_LLM_BUDGET_USD must not exceed ORGANIZATION_DEFAULT_LLM_BUDGET_USD")
        return self

    @model_validator(mode="after")
    def webhook_secret_has_the_secret_key(self) -> Self:
        """The webhook is served whenever its secret is set, payments on or off, and it
        reads each refund's status from Stripe: without the key every refund would fail."""
        if (self.stripe_webhook_secret or "").strip() and not (self.stripe_secret_key or "").strip():
            raise ValueError("STRIPE_WEBHOOK_SECRET needs STRIPE_SECRET_KEY")
        return self

    @property
    def payments_configured(self) -> bool:
        """Whether this deployment has what payments need, so they may be turned on:
        without both keys, every purchase or every payment it confirms would fail."""
        return bool((self.stripe_secret_key or "").strip() and (self.stripe_webhook_secret or "").strip())

    @field_validator("organization_default_agent_limit", mode="before")
    @classmethod
    def empty_agent_limit_is_the_default(cls, value: object) -> object:
        """Deployments pass the variable through even when it is not set."""
        if value is None or (isinstance(value, str) and not value.strip()):
            return DEFAULT_ORGANIZATION_AGENT_LIMIT
        return value

    @field_validator("agent_leftover_cleanup_enabled", mode="before")
    @classmethod
    def empty_leftover_cleanup_is_off(cls, value: object) -> object:
        """An empty variable is the default, off."""
        if value is None or (isinstance(value, str) and not value.strip()):
            return False
        return value

    @field_validator("agent_idle_autostop_enabled", "agent_idle_autostop_days", mode="before")
    @classmethod
    def empty_idle_autostop_is_the_default(cls, value: object, info: ValidationInfo) -> object:
        """Deployments pass the variables through even when they are not set."""
        if value is None or (isinstance(value, str) and not value.strip()):
            return True if info.field_name == "agent_idle_autostop_enabled" else DEFAULT_AGENT_IDLE_AUTOSTOP_DAYS
        return value

    @field_validator("organization_llm_budget_alert_thresholds", mode="before")
    @classmethod
    def valid_thresholds(cls, value: object) -> object:
        """Validated at construction, not on use: a malformed list should refuse to
        boot rather than silently alert nobody."""
        if not isinstance(value, str) or not value.strip():
            return "80,100"
        try:
            parsed = sorted({int(part.strip()) for part in value.split(",")})
        except ValueError as error:
            raise ValueError("Budget alert thresholds must be whole numbers, comma separated") from error
        if not parsed or parsed[0] < 1 or parsed[-1] > 100:
            raise ValueError("Budget alert thresholds must be between 1 and 100")
        # 100 is the enforcement boundary, not a notification preference. Omitting it
        # would leave an exhausted Organization with a banner saying so and no mail:
        # only the highest crossed threshold fires, and a lower one is already spent.
        if parsed[-1] != 100:
            parsed.append(100)
        return ",".join(str(threshold) for threshold in parsed)

    @property
    def llm_budget_alert_thresholds(self) -> list[int]:
        """Sorted and de-duplicated by the validator above."""
        return [int(part) for part in self.organization_llm_budget_alert_thresholds.split(",")]

    @property
    def is_agent_memory_available(self) -> bool:
        """The chart sets this key on the API only when it deploys Agent Memory (`memory.enabled`)."""
        return bool(self.memory_runtime_service_key)

    @property
    def memory_cost_key_hashes(self) -> frozenset[str]:
        return frozenset(part.strip() for part in self.memory_litellm_key_hashes.split(",") if part.strip())

    @property
    def is_email_delivery_enabled(self) -> bool:
        return bool(
            (self.cloudflare_account_id or "").strip()
            and (self.cloudflare_api_token or "").strip()
            and (self.sender_email or "").strip()
        )

    @property
    def is_agent_email_enabled(self) -> bool:
        return bool(
            self.is_email_delivery_enabled
            and self.agent_email_domain.strip()
            and self.agent_email_mailbox.strip()
            and self.email_inbound_secret.strip()
        )

    @property
    def is_onedrive_sync_enabled(self) -> bool:
        return bool(self.onedrive_sync_client_id.strip() and self.onedrive_sync_client_secret.strip())


@lru_cache
def get_config() -> Config:
    config = Config()
    return config
