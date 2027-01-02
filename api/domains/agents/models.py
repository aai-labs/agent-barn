import enum
import ipaddress
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, NamedTuple, Self
from urllib.parse import urlsplit
from uuid import UUID

import sqlalchemy as sa
from fastapi import Query
from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict, Field, ValidationError, field_validator, model_validator
from pydantic_core import PydanticCustomError
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Column, Enum, Index, col
from sqlmodel import Field as SqlField

from api.domains.agent_sizes.models import AgentSizeOption
from api.domains.agent_storage_sizes.models import AgentStorageSizeOption
from api.domains.agents.google_workspace_scopes import GMAIL_READONLY_SCOPE, required_service_scopes
from api.domains.agents.provisioning_errors import AgentProvisioningErrorCategory
from api.domains.custom_api.models import CustomApiConnectionsApply
from api.domains.rbac.catalog import PermissionKey
from api.domains.usage.models import SuspensionReason
from api.domains.users.organization_users.models import OrganizationRole
from api.infrastructure.crypto import decrypt_token, encrypt_token
from api.infrastructure.postgres.models import BaseModel

ACTIVE_CAPTURE_PREDICATE = "status IN ('PENDING', 'CAPTURING')"


class AgentStatus(str, enum.Enum):
    STOPPED = "STOPPED"
    RUNNING = "RUNNING"
    ERROR = "ERROR"


class RestorePointStatus(str, enum.Enum):
    PENDING = "PENDING"
    CAPTURING = "CAPTURING"
    RESTORING = "RESTORING"
    READY = "READY"
    FAILED = "FAILED"
    DELETING = "DELETING"


class RestorePointOrigin(str, enum.Enum):
    MANUAL = "MANUAL"
    PRE_RESTORE = "PRE_RESTORE"
    PRE_RESET = "PRE_RESET"
    PRE_UPGRADE = "PRE_UPGRADE"
    SCHEDULED = "SCHEDULED"
    PRE_STORAGE_MOVE = "PRE_STORAGE_MOVE"


class StorageMoveStep(str, enum.Enum):
    """Where a move of an Agent's data to a volume of another size has got to.

    Recorded before each step starts, so a move whose process died says what may
    have happened to the volume. See docs/features/agent-storage-sizes.md.
    """

    # The Agent is stopped and its files are being archived. The old volume is untouched.
    CAPTURING = "CAPTURING"
    # The old volume is being deleted and created again at the new size. From here
    # until the restore succeeds, the files may exist only in the backup.
    REPLACING = "REPLACING"
    # The archive is being extracted onto the new volume.
    RESTORING = "RESTORING"
    # The files are back; the size is being recorded and the Agent started again.
    STARTING = "STARTING"
    # The new volume could not take the files, so the volume is being put back at its old size
    # and the files restored onto it. A move that stops here cannot finish, only recover.
    RECOVERING = "RECOVERING"


class StorageMoveOutcome(str, enum.Enum):
    """How an Agent's last storage move ended."""

    SUCCEEDED = "SUCCEEDED"
    # The Agent could not be stopped for the move. Nothing changed; it keeps running as it was.
    NOT_STOPPED = "NOT_STOPPED"
    # The backup could not be taken. Nothing changed; the Agent keeps its volume.
    BACKUP_FAILED = "BACKUP_FAILED"
    # The files would not fit the new size. Nothing changed; the Agent keeps its volume.
    TOO_LARGE = "TOO_LARGE"
    # The files could not be moved. The Agent keeps a volume at its old size with its files.
    MOVE_FAILED = "MOVE_FAILED"


class RestorePointStorage(str, enum.Enum):
    """Where a restore point's archive is kept. Each row is read from where it was stored."""

    PVC = "PVC"
    GARAGE = "GARAGE"


class RestorePointArchiveFormat(str, enum.Enum):
    TAR_GZ = "TAR_GZ"
    TAR_ZST = "TAR_ZST"


class ManagedUpdateOutcome(str, enum.Enum):
    """How an Agent's last managed update ended."""

    SUCCEEDED = "SUCCEEDED"
    # The automatic backup could not be taken. The Agent was stopped but not changed.
    BACKUP_FAILED = "BACKUP_FAILED"
    # The new version never became healthy and, with no backup, nothing was rolled back.
    # The Agent was stopped.
    UPDATE_FAILED = "UPDATE_FAILED"
    # The new version never became healthy; the backup and the old image are back.
    ROLLED_BACK = "ROLLED_BACK"
    # The rollback did not finish. The backup holds the pre-update state.
    ROLLBACK_FAILED = "ROLLBACK_FAILED"


# Bounds for an Agent's own Hermes turn limit. The lower bound keeps a run able to
# answer at all; the upper one keeps a runaway run inside one spend-limit window.
MAX_TURNS_MIN = 1
MAX_TURNS_MAX = 500
AGENT_TRIGGER_PORT = 8082
BOT_TRIGGER_BASE_PORT = 8100
BOT_LIVE_BASE_PORT = 8110


class CommandApprovalMode(str, enum.Enum):
    MANUAL = "manual"
    AUTO = "auto"
    OFF = "off"


class AgentType(str, enum.Enum):
    OPENCLAW = "openclaw"
    HERMES = "hermes"


class AgentTemplateOverrideSourceType(str, enum.Enum):
    PLATFORM = "platform"
    ORGANIZATION = "organization"


class AgentTemplatePinType(str, enum.Enum):
    SHARED = "shared"
    OVERRIDE = "override"


# --- Integration secrets ---


class SecretProvider(str, enum.Enum):
    GITHUB = "github"
    JIRA = "jira"
    CONFLUENCE = "confluence"
    BITBUCKET = "bitbucket"
    GITLAB = "gitlab"
    FIRECRAWL = "firecrawl"
    PIPEDRIVE = "pipedrive"
    GOOGLE_WORKSPACE = "google_workspace"
    SHAREPOINT = "sharepoint"
    APOLLO = "apollo"
    MERKYS = "merkys"
    GMAIL = "gmail"
    GMAIL_APP_PASSWORD = "gmail_app_password"


# Google services a google_workspace credential may cover, as named by the gog CLI.
# The OAuth scope and runtime-policy maps are checked against this allowlist in tests.
GOOGLE_WORKSPACE_SERVICES: tuple[str, ...] = ("gmail", "calendar", "drive", "sheets")


# Predefined display labels — NOT user-entered; the backend stamps these by provider.
PROVIDER_DISPLAY_NAMES: dict[SecretProvider, str] = {
    SecretProvider.GITHUB: "GitHub credential",
    SecretProvider.JIRA: "Jira credential",
    SecretProvider.CONFLUENCE: "Confluence credential",
    SecretProvider.BITBUCKET: "Bitbucket credential",
    SecretProvider.GITLAB: "GitLab credential",
    SecretProvider.FIRECRAWL: "Firecrawl credential",
    SecretProvider.PIPEDRIVE: "Pipedrive credential",
    SecretProvider.GOOGLE_WORKSPACE: "Google Workspace credential",
    SecretProvider.SHAREPOINT: "SharePoint credential",
    SecretProvider.APOLLO: "Apollo credential",
    SecretProvider.MERKYS: "Merkys credential",
    SecretProvider.GMAIL: "Gmail credential",
    SecretProvider.GMAIL_APP_PASSWORD: "Gmail app password",
}


class SecretContent(PydanticBaseModel):
    """Base for per-provider credential payloads, validated on read/write."""

    model_config = ConfigDict(extra="forbid")


class _RepoListCompat(SecretContent):
    """Upgrades legacy singular `repo` -> `repos: list[str]` on read, so old
    encrypted blobs (repo: "single-string") decrypt transparently."""

    @model_validator(mode="before")
    @classmethod
    def _coerce_legacy_repo(cls, data):
        if isinstance(data, dict) and "repo" in data and "repos" not in data:
            data = dict(data)
            legacy = data.pop("repo")
            data["repos"] = [legacy] if legacy else []
        return data


class GithubContent(_RepoListCompat):
    token: str
    owner: str
    repos: list[str] = Field(default_factory=list)
    org: str


# One DNS label under atlassian.net. Anything looser lets characters such as a backslash,
# "%2f" or a space ride along in a host that only ends with the suffix.
_ATLASSIAN_SITE_HOST = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?\.atlassian\.net$")
ATLASSIAN_SITE_URL_ERROR = "Enter your Atlassian Cloud site, like https://your-domain.atlassian.net."


def atlassian_site_origin(site_url: str) -> str:
    """Reduce a Jira/Confluence site URL to its ``https://<name>.atlassian.net`` origin.

    The API server, the agent's aai-cli and the credential gateway all send the account's
    email and API token to this host, so nothing but an Atlassian Cloud site is accepted:
    any other host, a port or userinfo would let a typed URL move them. A path, query or
    fragment cannot, and a URL pasted from the browser has them, so they are dropped.
    """
    try:
        parsed = urlsplit(site_url.strip())
        port = parsed.port
    except ValueError:
        raise ValueError(ATLASSIAN_SITE_URL_ERROR) from None
    hostname = (parsed.hostname or "").lower()
    if (
        parsed.scheme.lower() != "https"
        or not _ATLASSIAN_SITE_HOST.fullmatch(hostname)
        or parsed.username is not None
        or parsed.password is not None
        or port is not None
    ):
        raise ValueError(ATLASSIAN_SITE_URL_ERROR)
    return f"https://{hostname}"


def _atlassian_site_origin_field(value: str) -> str:
    try:
        return atlassian_site_origin(value)
    except ValueError:
        # A custom error keeps pydantic's "Value error, " prefix out of what the user reads.
        raise PydanticCustomError("atlassian_site_url", ATLASSIAN_SITE_URL_ERROR) from None


def content_validation_problems(exc: ValidationError) -> str:
    """Field paths and messages of a content validation failure, without the rejected values."""
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc'])}: {e['msg'].removeprefix('Value error, ')}"
        for e in exc.errors(include_input=False)
    )


class JiraContent(SecretContent):
    site_url: str
    use_scoped_token: bool = False
    email: str
    api_token: str
    # Populated at save time for scoped tokens: the API Gateway URL (site_url
    # doesn't accept scoped tokens directly) needs the resolved cloud ID.
    cloud_id: str = ""

    @field_validator("site_url")
    @classmethod
    def _validate_site_url(cls, value: str) -> str:
        return _atlassian_site_origin_field(value)


class ConfluenceContent(SecretContent):
    site_url: str
    use_scoped_token: bool = False
    email: str
    api_token: str
    # Populated at save time for scoped tokens: the API Gateway URL (site_url
    # doesn't accept scoped tokens directly) needs the resolved cloud ID.
    cloud_id: str = ""

    @field_validator("site_url")
    @classmethod
    def _validate_site_url(cls, value: str) -> str:
        return _atlassian_site_origin_field(value)


class BitbucketContent(_RepoListCompat):
    workspace: str
    repos: list[str] = Field(default_factory=list)
    email: str
    api_token: str


class GitlabContent(_RepoListCompat):
    # Unlike GitHub and Bitbucket, GitLab is self-hosted as often as not, so the origin is
    # part of the credential. It is reduced to a bare https origin because the API server,
    # the agent's aai-cli and the credential gateway all send the token there. Whether the
    # host is public is decided when it resolves, not here: see `public_http`.
    base_url: str = "https://gitlab.com"
    token: str = Field(min_length=1)
    repos: list[str] = Field(default_factory=list)

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        value = value.strip()
        if not value:
            return "https://gitlab.com"
        parsed = urlsplit(value)
        try:
            _ = parsed.port
        except ValueError as exc:
            raise ValueError("base_url has an invalid port") from exc
        host = (parsed.hostname or "").lower()
        if (
            parsed.scheme != "https"
            or not host
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("base_url must be an https origin such as https://gitlab.example.com")
        if host == "localhost" or host.endswith(".localhost"):
            raise ValueError("base_url must not point at localhost")
        return f"https://{parsed.netloc.lower()}"

    @field_validator("token")
    @classmethod
    def _validate_token(cls, value: str) -> str:
        token = value.strip()
        if not token or any(ch.isspace() for ch in token):
            raise ValueError("token must not be empty or contain whitespace")
        return token


class GoogleWorkspaceContent(SecretContent):
    """Credential for the gog CLI: one refresh token covering several Google services.

    Unlike the per-service Google providers above, one consent covers every service in
    ``services``. ``scopes`` records what Google actually granted (the token response's
    ``scope``), which is what the validator compares against on re-check — the user can
    uncheck individual scopes on the consent screen, so requested != granted.

    ``client_id``/``client_secret`` are optional: empty means the
    server-owned client is backfilled from config at agent-start time.
    """

    email: str = Field(min_length=1)
    services: list[str]
    scopes: list[str] = Field(default_factory=list)
    refresh_token: str
    read_only: bool = False
    client_id: str = ""
    client_secret: str = ""

    @field_validator("services")
    @classmethod
    def _validate_services(cls, value: list[str]) -> list[str]:
        if not value:
            raise ValueError("at least one service is required")
        unknown = [s for s in value if s not in GOOGLE_WORKSPACE_SERVICES]
        if unknown:
            raise ValueError(
                f"unsupported service(s): {', '.join(unknown)}. Supported: {', '.join(GOOGLE_WORKSPACE_SERVICES)}"
            )
        # Deduplicate while keeping the caller's order so the stored list, the consent
        # scopes, and GOG_TOKEN_JSON all agree.
        return list(dict.fromkeys(value))

    @model_validator(mode="after")
    def _validate_granted_scopes(self) -> Self:
        if not self.scopes:
            return self
        missing = sorted(required_service_scopes(self.services, self.read_only) - set(self.scopes))
        if missing:
            raise ValueError(
                "scopes do not cover the selected Google services at the configured access level: " + ", ".join(missing)
            )
        return self


class GmailContent(SecretContent):
    """Credential for aai-cli's Gmail profile: one read-only Gmail grant.

    Separate from Google Workspace: it covers Gmail alone, is always read-only, and is
    reached through aai-cli rather than gog. ``scopes`` records what Google granted.
    ``client_id``/``client_secret`` are optional: empty means the server-owned client
    is backfilled from config at agent-start time, which is the one-click path.
    """

    email: str = Field(min_length=1)
    scopes: list[str] = Field(default_factory=list)
    refresh_token: str
    client_id: str = ""
    client_secret: str = ""

    @model_validator(mode="after")
    def _validate_granted_scopes(self) -> Self:
        if self.scopes and GMAIL_READONLY_SCOPE not in self.scopes:
            raise ValueError(f"scopes do not include read-only Gmail access ({GMAIL_READONLY_SCOPE})")
        return self


class GrantedSite(PydanticBaseModel):
    """One SharePoint site the agent's Teams app was granted under ``Sites.Selected``."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1)
    site_id: str = Field(min_length=1)
    # The grant on the site, kept so a later administrator sign-in can revoke it.
    permission_id: str = Field(min_length=1)


class SharePointContent(SecretContent):
    """SharePoint for an agent, on the agent's Microsoft Teams app. One of two modes.

    ``delegated``: a person signed in as a public client (PKCE, no secret), so the refresh
    token here refreshes without the Teams app's secret; aai-cli's ``microsoft_delegated``
    profile does exactly that and stores each rotated token itself.

    ``selected_sites``: an administrator signed in once to grant the Teams app access to
    ``sites`` under ``Sites.Selected``. Nothing from that sign-in is kept; ``email`` is the
    administrator's account. The pod fetches short-lived app-only tokens from the API, which
    mints them with the Teams app's secret, read server-side.

    Neither mode stores the Teams app's secret (``extra="forbid"`` on SecretContent).
    """

    mode: Literal["delegated", "selected_sites"] = "delegated"
    # Strings rather than UUIDs: encrypt_content JSON-serialises model_dump(), which a UUID
    # object would break. Validated and normalised below.
    connection_id: str
    tenant_id: str = Field(min_length=1)
    client_id: str = Field(min_length=1)
    email: str = Field(min_length=1)
    scopes: list[str] = Field(default_factory=list)
    read_only: bool = False
    refresh_token: str | None = Field(default=None, min_length=1)
    # New for every delegated sign-in. The pod writes the refresh token into aai-cli's store
    # only when this changes, so a restart keeps aai-cli's rotated token and a reconnect
    # replaces it.
    sign_in_id: str | None = None
    sites: list[GrantedSite] = Field(default_factory=list)
    broker_access_token: str | None = Field(default=None, repr=False)
    broker_expires_at: float | None = None
    store_revision: str | None = None
    subject_id: str | None = None

    @field_validator("connection_id", "sign_in_id")
    @classmethod
    def _validate_uuid(cls, value: str | None) -> str | None:
        return None if value is None else str(UUID(value))

    @model_validator(mode="after")
    def _validate_mode(self) -> Self:
        if self.mode == "delegated":
            if self.refresh_token is None or self.sign_in_id is None:
                raise ValueError("a delegated SharePoint sign-in needs refresh_token and sign_in_id")
            if self.sites:
                raise ValueError("a delegated SharePoint sign-in holds no granted sites")
        else:
            if not self.sites:
                raise ValueError("selected-sites SharePoint needs at least one granted site")
            if self.refresh_token is not None or self.sign_in_id is not None:
                raise ValueError("selected-sites SharePoint keeps no token from the administrator's sign-in")
        return self


class FirecrawlContent(SecretContent):
    api_key: str
    # Self-hosted override. Kept for backward-compatible decryption of already-stored
    # content (SecretContent forbids extra fields) but no longer read by anything —
    # FirecrawlPlugin.upstream_base_url ignores it. See that plugin for why.
    base_url: str = ""


_PIPEDRIVE_DOMAIN_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


class PipedriveContent(SecretContent):
    api_token: str
    # Bare subdomain, e.g. "aai-labs" (-> https://aai-labs.pipedrive.com). Optional: a
    # Pipedrive personal API token is self-identifying, so the global
    # https://api.pipedrive.com endpoint works for any account without this.
    domain: str = ""

    @field_validator("domain")
    @classmethod
    def _validate_domain(cls, value: str) -> str:
        # The API server and the agent's aai-cli both build https://{domain}.pipedrive.com,
        # so anything beyond one DNS label ("evil.example#") would move the request, and
        # the token, to another host. A pasted company URL is reduced to its label first.
        label = value.strip().lower().removeprefix("https://").removeprefix("http://").rstrip("/")
        label = label.removesuffix(".pipedrive.com")
        if label and not _PIPEDRIVE_DOMAIN_LABEL.fullmatch(label):
            raise ValueError('domain must be the company subdomain only, e.g. "aai-labs"')
        return label


class ApolloContent(SecretContent):
    # No base URL: an Apollo API key is only ever sent to Apollo's own API host, so a
    # configurable endpoint would only be a way to move the key somewhere else.
    api_token: str = Field(min_length=1)


class MerkysContent(SecretContent):
    # Unlike Apollo, Merkys has no single public host: each deployment (cloud or on-prem)
    # has its own, so the origin is part of the credential. It is reduced to a bare https
    # origin because the API server, the agent's aai-cli and the credential gateway all
    # send the key there; a path, userinfo or query would let a pasted URL move it.
    base_url: str
    api_key: str = Field(min_length=1)

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        parsed = urlsplit(value.strip())
        try:
            port = parsed.port
        except ValueError:
            raise ValueError("base_url has an invalid port") from None
        if (
            parsed.scheme.lower() != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("base_url must be an https origin such as https://merkys.example.com")
        host = parsed.hostname.lower()
        # A typo guard, not SSRF protection: a hostname or a short or decimal IP form can still
        # resolve to these addresses. The validator limits what a probe can learn instead.
        if host == "localhost" or host.endswith(".localhost"):
            raise ValueError("base_url must not point at localhost")
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None  # a DNS name
        if address is not None:
            # Private ranges stay allowed: an on-prem Merkys is often reached over a VPN.
            if address.is_loopback or address.is_link_local or address.is_unspecified:
                raise ValueError("base_url must not be a loopback or link-local address")
            host = f"[{host}]" if address.version == 6 else host
        return f"https://{host}" + (f":{port}" if port else "")

    @field_validator("api_key")
    @classmethod
    def _validate_api_key(cls, value: str) -> str:
        key = value.strip()
        if not key or any(ch.isspace() for ch in key):
            raise ValueError("api_key must not be empty or contain whitespace")
        return key


class GmailAppPasswordContent(SecretContent):
    """A Gmail address and Google app password, read over IMAP by the credential gateway.

    An app password cannot be limited to reading, so it never enters the agent pod: the
    gateway signs in on the agent's behalf and only opens the mailbox read-only. There is
    no host field, so the password can only ever be sent to Gmail.
    """

    email: str = Field(min_length=3)
    app_password: str = Field(min_length=1)

    @field_validator("email", mode="before")
    @classmethod
    def _trim_email(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("email")
    @classmethod
    def _require_address(cls, value: str) -> str:
        local, _, domain = value.partition("@")
        if not local or "." not in domain:
            raise ValueError("email must be an email address")
        return value

    @field_validator("app_password", mode="before")
    @classmethod
    def _drop_display_spaces(cls, value: object) -> object:
        # Google displays the password in groups of four; the spaces are not part of it.
        return "".join(value.split()) if isinstance(value, str) else value


PROVIDER_CONTENT_MODELS: dict[SecretProvider, type[SecretContent]] = {
    SecretProvider.GITHUB: GithubContent,
    SecretProvider.JIRA: JiraContent,
    SecretProvider.CONFLUENCE: ConfluenceContent,
    SecretProvider.BITBUCKET: BitbucketContent,
    SecretProvider.GITLAB: GitlabContent,
    SecretProvider.FIRECRAWL: FirecrawlContent,
    SecretProvider.PIPEDRIVE: PipedriveContent,
    SecretProvider.GOOGLE_WORKSPACE: GoogleWorkspaceContent,
    SecretProvider.SHAREPOINT: SharePointContent,
    SecretProvider.APOLLO: ApolloContent,
    SecretProvider.MERKYS: MerkysContent,
    SecretProvider.GMAIL: GmailContent,
    SecretProvider.GMAIL_APP_PASSWORD: GmailAppPasswordContent,
}


# Providers whose credential only their sign-in writes: the refresh token must come from a
# sign-in on the named app, checked for tenant and permissions. Saving content directly would
# skip those checks or point a sign-in at another app.
SIGN_IN_ONLY_PROVIDERS: frozenset[SecretProvider] = frozenset({SecretProvider.SHAREPOINT})


def validate_content(provider: SecretProvider, raw: dict) -> SecretContent:
    """Validate a raw content dict against the provider's schema (raises on bad shape)."""
    return PROVIDER_CONTENT_MODELS[provider].model_validate(raw)


def encrypt_content(content: SecretContent, key: str) -> str:
    """Serialize and Fernet-encrypt the whole content payload into a single blob."""
    return encrypt_token(json.dumps(content.model_dump()), key)


def decrypt_content(provider: SecretProvider, ciphertext: str, key: str) -> SecretContent:
    """Decrypt the blob and re-validate it against the provider's schema."""
    return validate_content(provider, json.loads(decrypt_token(ciphertext, key)))


class Agent(BaseModel, table=True):
    __tablename__: str = "agent"

    __table_args__ = (
        Index("ix_agent_organization_deleted", "organization_id", "deleted_at"),
        sa.Index("ix_agent_status", "status"),
        sa.UniqueConstraint(
            "id",
            "organization_id",
            name="uq_agent_id_organization",
        ),
        # An active agent pins exactly one shared or Agent-owned template
        # version. Soft-deleted agents retain their pin for history and may be
        # detached when an old shared lineage is purged.
        sa.CheckConstraint(
            "deleted_at IS NOT NULL OR ((platform_template_id IS NOT NULL)::integer "
            "+ (agent_template_id IS NOT NULL)::integer "
            "+ (agent_template_override_version_id IS NOT NULL)::integer = 1)",
            name="ck_agent_template_pin_state",
        ),
        sa.CheckConstraint("llm_budget_usd IS NULL OR llm_budget_usd >= 0", name="check_agent_llm_budget_non_negative"),
        sa.ForeignKeyConstraint(
            ["parent_agent_id", "organization_id"],
            ["agent.id", "agent.organization_id"],
            name="fk_agent_parent_agent",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("(parent_agent_id IS NULL) = (bot_slot IS NULL)", name="ck_agent_bot_slot_with_parent"),
        sa.CheckConstraint("bot_slot IS NULL OR bot_slot BETWEEN 1 AND 10", name="ck_agent_bot_slot_range"),
        sa.CheckConstraint("parent_agent_id IS NULL OR parent_agent_id <> id", name="ck_agent_not_own_parent"),
        sa.Index(
            "uq_agent_live_bot_slot",
            "parent_agent_id",
            "bot_slot",
            unique=True,
            postgresql_where=sa.text("parent_agent_id IS NOT NULL AND deleted_at IS NULL"),
        ),
    )

    organization_id: UUID = SqlField(foreign_key="organization.id", nullable=False, ondelete="CASCADE")
    parent_agent_id: UUID | None = SqlField(default=None, nullable=True)
    bot_slot: int | None = SqlField(default=None, sa_column=Column(sa.SmallInteger, nullable=True))
    created_by_user_id: UUID | None = SqlField(
        default=None,
        foreign_key="user.id",
        nullable=True,
        ondelete="SET NULL",
        index=True,
    )
    general_access_role_id: UUID | None = SqlField(
        default=None,
        foreign_key="agent_access_roles.id",
        nullable=True,
        ondelete="RESTRICT",
    )
    name: str = SqlField(nullable=False, max_length=255)
    litellm_key_encrypted: str = SqlField(nullable=False, default="")
    # Only a digest is persisted; the fresh plaintext key belongs to the runtime Secret.
    memory_key_hash: str | None = SqlField(default=None, nullable=True, max_length=64, unique=True, index=True)
    status: AgentStatus = SqlField(
        default=AgentStatus.STOPPED,
        sa_column=Column(Enum(AgentStatus), nullable=False, server_default="STOPPED"),
    )
    deleted_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    # Shared Template pin: active agents set exactly one of the shared or
    # Agent-owned pin columns (enforced by ck_agent_template_pin_state).
    platform_template_id: UUID | None = SqlField(
        default=None,
        foreign_key="platform_template.id",
        nullable=True,
        ondelete="RESTRICT",
    )
    agent_template_override_version_id: UUID | None = SqlField(
        default=None,
        foreign_key="agent_template_override_version.id",
        nullable=True,
        ondelete="RESTRICT",
    )
    agent_template_id: UUID | None = SqlField(
        default=None,
        foreign_key="agent_template.id",
        nullable=True,
        ondelete="RESTRICT",
    )
    model: str = SqlField(nullable=False, default="")
    # The model this Agent's running pod was started on. The runtime reads its config
    # once at container start, so this stays put while `model` and the Organization
    # default move underneath it. Empty means "not running".
    running_model: str = SqlField(
        default="",
        sa_column=Column(sa.String(), nullable=False, server_default=""),
    )
    # Null for stopped Agents and pods started before explicit runtime versions.
    running_runtime_image: str | None = SqlField(default=None, sa_column=Column(sa.String(), nullable=True))
    running_runtime_manifest: dict | None = SqlField(default=None, sa_column=Column(JSONB, nullable=True))
    running_config_version: int | None = SqlField(default=None, nullable=True)
    # Older writers still stamp this column during a rolling deploy.
    running_config_digest: str = SqlField(
        default="",
        sa_column=Column(sa.String(64), nullable=False, server_default=""),
    )
    # The length of the AGENTS.md the running pod was given: the Template's own plus every
    # section the platform appends. None means "not running". OpenClaw truncates a longer
    # file than its bootstrap limit without an error, so this is what tells the Agent page.
    running_agents_md_chars: int | None = SqlField(default=None, nullable=True)
    # The Agent Size the Organization, or a Platform Administrator, chose. None follows the
    # platform default, so moving the default moves every Agent that never chose. See
    # docs/features/agent-sizes.md.
    agent_size_id: UUID | None = SqlField(
        default=None,
        foreign_key="agent_sizes.id",
        nullable=True,
        ondelete="RESTRICT",
        index=True,
    )
    # A Platform Administrator set `agent_size_id`; the Organization cannot change it until
    # the override is cleared.
    agent_size_set_by_platform: bool = SqlField(
        default=False,
        sa_column=Column(sa.Boolean, nullable=False, server_default=sa.false()),
    )
    # The Agent Storage Size the Organization, or a Platform Administrator, chose. None
    # follows the platform default. See docs/features/agent-storage-sizes.md.
    agent_storage_size_id: UUID | None = SqlField(
        default=None,
        foreign_key="agent_storage_sizes.id",
        nullable=True,
        ondelete="RESTRICT",
        index=True,
    )
    # A Platform Administrator set `agent_storage_size_id`; the Organization cannot change
    # it until the override is cleared.
    agent_storage_size_set_by_platform: bool = SqlField(
        default=False,
        sa_column=Column(sa.Boolean, nullable=False, server_default=sa.false()),
    )
    # What the Agent's volume asks for, read from the volume each time the Agent starts.
    # None until it has been. A smaller size moves the files to a new volume (storage_move.py).
    provisioned_storage_bytes: int | None = SqlField(
        default=None,
        sa_column=Column(sa.BigInteger(), nullable=True),
    )
    # How full the Agent's volume was when the volume alerts last looked (volume_alerts.py,
    # AF-543), for its storage tile and notice. Used and available as `df` counts them; both
    # None when it could not be measured, with why in `volume_not_measured` (a
    # NotMeasuredReason value). `volume_measured_at` is when the figure was taken: for a
    # stopped Agent, the last figure it reported before it stopped.
    volume_used_bytes: int | None = SqlField(default=None, sa_column=Column(sa.BigInteger(), nullable=True))
    volume_available_bytes: int | None = SqlField(default=None, sa_column=Column(sa.BigInteger(), nullable=True))
    volume_measured_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    volume_not_measured: str | None = SqlField(default=None, nullable=True, max_length=32)
    # The highest level ("warning" or "critical") alerted since the volume was last below
    # the warning level; None re-arms the alert.
    volume_alerted_level: str | None = SqlField(default=None, nullable=True, max_length=16)
    # The container requests and limits the running pod was started with, as
    # `RunningResources`; None means "not running". Like `running_model`, it stays put
    # while the size changes underneath it, which is how a pending size is told apart.
    running_resources: dict[str, int] | None = SqlField(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    # The Organization turned Browser on: at its next start an Agent on a size with enough
    # memory gets a headless Chrome, installed onto its volume (OpenClaw) or carried by its
    # image (Hermes). See docs/features/agent-browser.md.
    browser_enabled: bool = SqlField(
        default=False,
        sa_column=Column(sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    # Whether the running pod was started with the browser; None means "not running". Like
    # `running_resources`, it stays put while the setting changes, which is how a pending
    # change is told apart.
    running_browser: bool | None = SqlField(
        default=None,
        sa_column=Column(sa.Boolean(), nullable=True),
    )
    # The tools a listen-in turn may use: None means all of the Agent's tools, a list only
    # those, plus the tool the Agent posts with. See docs/architecture/runtime-and-deployment.md
    # (Mention gating).
    listen_in_allowed_tools: list[str] | None = SqlField(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    # What the running pod was started with, as {"allowed_tools": None | [...]}; None means
    # "not running", which a None list alone could not tell apart from "all tools".
    running_listen_in_tools: dict | None = SqlField(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    # The exact runtime image this Agent starts on. Empty means "follow the
    # platform pin" (config.openclaw_image / config.hermes_image). Only a
    # managed update's rollback sets it, to the image the pod ran before the
    # update, so the rolled-back Agent stays on the runtime that worked for it.
    # The next managed update clears it again before starting the new image.
    pinned_runtime_image: str = SqlField(
        default="",
        sa_column=Column(sa.String(255), nullable=False, server_default=""),
    )
    # Refreshed by a running managed update; NULL when none is running. A value
    # older than MANAGED_UPDATE_STALE_SECONDS means the process running it died,
    # so the Agent is no longer blocked. See `managed_update_in_flight`.
    managed_update_heartbeat_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    # How the last managed update ended, the backup it took, and — for a backup
    # that failed — why. Cleared when the next managed update starts.
    managed_update_outcome: ManagedUpdateOutcome | None = SqlField(
        default=None,
        sa_column=Column(sa.String(20), nullable=True),
    )
    managed_update_restore_point_id: UUID | None = SqlField(default=None, nullable=True)
    managed_update_failure_reason: str | None = SqlField(default=None, nullable=True, max_length=500)
    # A move of the Agent's data to a volume of another size (AF-500). The heartbeat
    # works as the managed update's does; the step is cleared once the files are back,
    # so a step with a stale heartbeat is a move that was interrupted.
    storage_move_heartbeat_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    storage_move_step: StorageMoveStep | None = SqlField(
        default=None,
        sa_column=Column(sa.String(20), nullable=True),
    )
    # The storage size the move is for; None moves to the default. Applied to
    # `agent_storage_size_id` only once the move succeeds.
    storage_move_target_size_id: UUID | None = SqlField(
        default=None,
        foreign_key="agent_storage_sizes.id",
        nullable=True,
        ondelete="RESTRICT",
    )
    # The move was asked for by a Platform Administrator, so it sets the override.
    storage_move_by_platform: bool = SqlField(
        default=False,
        sa_column=Column(sa.Boolean, nullable=False, server_default=sa.false()),
    )
    # The Agent was running when the move began, so it is started again afterwards.
    storage_move_restart: bool = SqlField(
        default=False,
        sa_column=Column(sa.Boolean, nullable=False, server_default=sa.false()),
    )
    # How many times the resume sweep has taken this move over. It stops at
    # STORAGE_MOVE_MAX_AUTOMATIC_RESUMES; a new move, or finishing one by hand, starts again at 0.
    storage_move_auto_resumes: int = SqlField(
        default=0,
        sa_column=Column(sa.Integer, nullable=False, server_default="0"),
    )
    # How the last move ended, the backup it took, and why it failed. Cleared when the
    # next move starts.
    storage_move_outcome: StorageMoveOutcome | None = SqlField(
        default=None,
        sa_column=Column(sa.String(20), nullable=True),
    )
    storage_move_restore_point_id: UUID | None = SqlField(default=None, nullable=True)
    storage_move_failure_reason: str | None = SqlField(default=None, nullable=True, max_length=500)
    agent_type: AgentType = SqlField(
        default=AgentType.OPENCLAW,
        sa_column=Column(sa.String(20), nullable=False, server_default="openclaw"),
    )
    # Provisioning failure, as normalized by provisioning_errors.py. `last_error` is
    # the one-line display rendering (summary + detail); `last_error_code` names the
    # category the read boundary rebuilds the rest from, and its absence on a row
    # that has `last_error` marks pre-normalization text that was never sanitized.
    last_error: str | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.Text,
    )
    last_error_code: str | None = SqlField(default=None, nullable=True, max_length=100)
    last_error_detail: str | None = SqlField(default=None, nullable=True, max_length=500)
    failure_emailed_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    exits_seen_until: datetime = SqlField(
        default_factory=lambda: datetime.now(UTC),
        sa_column=Column(sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    unready_since: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    crashed_since: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )

    ingest_key_encrypted: str | None = SqlField(default=None, nullable=True)
    communication_key_encrypted: str | None = SqlField(default=None, nullable=True)
    approval_mode: CommandApprovalMode = SqlField(
        default=CommandApprovalMode.AUTO,
        sa_column=Column(sa.String(10), nullable=False, server_default="auto"),
    )
    verbose_mode: bool = SqlField(
        default=False,
        sa_column=Column(sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    # How many turns one Hermes run may take before the runtime stops it. NULL
    # follows the platform default (builders/hermes.py). Hermes-only, like
    # verbose_mode: OpenClaw has no equivalent runtime setting.
    max_turns: int | None = SqlField(default=None, nullable=True)
    # Opt-in Agent Memory. Turning it off stops recall and retain but keeps stored memories.
    memory_enabled: bool = SqlField(
        default=False,
        sa_column=Column(sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    # Suspended: stopped, it can't start and doesn't count toward the Agent Limit until it is
    # resumed. Everything it has is kept.
    suspended_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    suspension_reason: SuspensionReason | None = SqlField(
        default=None,
        sa_column=Column(
            sa.Enum(
                SuspensionReason,
                native_enum=False,
                create_constraint=False,
                length=16,
                values_callable=lambda members: [member.value for member in members],
            ),
            nullable=True,
        ),
    )
    # Quarantined for critical unusual activity: stopped, it can't start until an Owner or
    # Admin resolves the activity and releases it. Unlike a suspension it keeps its place in
    # the Agent Limit, so a release always has room.
    quarantined_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    # The flagged activity that caused it (an Anomaly's id).
    quarantined_by_anomaly_id: UUID | None = SqlField(default=None, nullable=True)
    # Memory turned off without being deleted; turning it on again resumes it.
    memory_suspended_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    memory_suspension_reason: SuspensionReason | None = SqlField(
        default=None,
        sa_column=Column(
            sa.Enum(
                SuspensionReason,
                native_enum=False,
                create_constraint=False,
                length=16,
                values_callable=lambda members: [member.value for member in members],
            ),
            nullable=True,
        ),
    )
    file_sync_enabled: bool = SqlField(
        default=True,
        sa_column=Column(sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    # The Agent's own spend limit (USD), enforced on its LiteLLM key. NULL follows the
    # Organization's default Agent limit. Never above the Organization's own limit.
    llm_budget_usd: float | None = SqlField(default=None, nullable=True)
    # Spend snapshot and alert state, refreshed on a schedule — the same shape and
    # reasoning as the Organization's: surfaces read this, never the proxy, and NULL
    # spend means "not yet observed", never zero.
    llm_spend_usd: float | None = SqlField(default=None, nullable=True)
    llm_spend_observed_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    llm_budget_renews_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    llm_alerted_threshold: int | None = SqlField(default=None, nullable=True)
    llm_alert_key: str | None = SqlField(default=None, nullable=True, max_length=128)

    def suspend(self, reason: SuspensionReason, now: datetime) -> None:
        """Stopping it is the caller's: a suspended Agent only refuses to start."""
        self.suspended_at = now
        self.suspension_reason = reason

    def resume(self) -> None:
        self.suspended_at = None
        self.suspension_reason = None

    @property
    def held(self) -> bool:
        """Kept from running: suspended or quarantined. Every start refuses it."""
        return self.suspended_at is not None or self.quarantined_at is not None

    def suspend_memory(self, reason: SuspensionReason, now: datetime) -> None:
        self.memory_enabled = False
        self.memory_suspended_at = now
        self.memory_suspension_reason = reason

    def resume_memory(self) -> None:
        """Turning memory on again is the caller's; this only clears the suspension."""
        self.memory_suspended_at = None
        self.memory_suspension_reason = None


# A managed update refreshes its heartbeat on every poll while it waits. It runs
# as a background task in one API process; if that process dies, nothing clears
# the heartbeat, so one this old is treated as no update at all. Long enough to
# cover the slowest single step between beats (a stop or a start).
MANAGED_UPDATE_STALE_SECONDS = 120

# The same for a storage move, which beats while it waits on its Jobs.
STORAGE_MOVE_STALE_SECONDS = 120

# The resume sweep takes over only a move whose task let go of it, or whose heartbeat is older
# than this: far longer than the longest step a running move takes between beats (a stop, a start,
# a volume replaced), so it never runs one beside its own task. It tries a move this many times,
# then leaves it for someone to finish.
STORAGE_MOVE_ABANDONED_SECONDS = 900
STORAGE_MOVE_MAX_AUTOMATIC_RESUMES = 3


def takes_agent_limit_place(organization_id: UUID) -> tuple:
    """SQL predicates for the Agents that take a place in an Organization's Agent Limit: its
    live Parent Agents that aren't on hold. A Bot runs in its Parent Agent's pod, so it takes
    none, and a held Agent gives its place up."""
    return (
        col(Agent.organization_id) == organization_id,
        col(Agent.deleted_at).is_(None),
        col(Agent.suspended_at).is_(None),
        col(Agent.parent_agent_id).is_(None),
    )


def pod_agent_id(agent: Agent) -> UUID:
    return agent.parent_agent_id or agent.id


def trigger_target(agent: Agent) -> tuple[UUID, int]:
    if agent.bot_slot is None:
        return agent.id, AGENT_TRIGGER_PORT
    return pod_agent_id(agent), BOT_TRIGGER_BASE_PORT + agent.bot_slot


def managed_update_in_flight(agent: Agent) -> bool:
    """True while a managed update is running for this Agent."""
    beat = agent.managed_update_heartbeat_at
    return beat is not None and beat > datetime.now(UTC) - timedelta(seconds=MANAGED_UPDATE_STALE_SECONDS)


def storage_move_in_flight(agent: Agent) -> bool:
    """True while a storage move is running for this Agent."""
    return _storage_move_beating(agent.storage_move_step, agent.storage_move_heartbeat_at)


def _storage_move_beating(step: StorageMoveStep | None, beat: datetime | None) -> bool:
    return (
        step is not None
        and beat is not None
        and beat > datetime.now(UTC) - timedelta(seconds=STORAGE_MOVE_STALE_SECONDS)
    )


def storage_move_unfinished(agent: Agent) -> bool:
    """True while a storage move has not finished, running or interrupted.

    An interrupted move may have left the Agent's files only in its backup."""
    return agent.storage_move_step is not None


class AgentAccess(BaseModel, table=True):
    __tablename__: str = "agent_access"
    __table_args__ = (
        sa.UniqueConstraint(
            "membership_id",
            "agent_id",
            name="uq_agent_access_membership_agent",
        ),
        sa.ForeignKeyConstraint(
            ["membership_id", "organization_id"],
            ["user_organization.id", "user_organization.organization_id"],
            name="fk_agent_access_membership_organization",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["agent_id", "organization_id"],
            ["agent.id", "agent.organization_id"],
            name="fk_agent_access_agent_organization",
            ondelete="CASCADE",
        ),
        sa.Index("ix_agent_access_membership", "membership_id"),
        sa.Index("ix_agent_access_agent", "agent_id"),
        sa.Index("ix_agent_access_role", "access_role_id"),
    )

    organization_id: UUID = SqlField(
        foreign_key="organization.id",
        nullable=False,
        ondelete="CASCADE",
    )
    membership_id: UUID = SqlField(nullable=False)
    agent_id: UUID = SqlField(nullable=False)
    access_role_id: UUID = SqlField(
        foreign_key="agent_access_roles.id",
        nullable=False,
        ondelete="RESTRICT",
    )


class AgentSecret(BaseModel, table=True):
    __tablename__: str = "agent_secret"

    __table_args__ = (
        sa.UniqueConstraint("agent_id", "provider", name="uq_agent_secret_agent_provider"),
        sa.CheckConstraint(
            "(shared_credential_id IS NULL AND content IS NOT NULL) OR "
            "(shared_credential_id IS NOT NULL AND content IS NULL)",
            name="ck_agent_secret_content_xor_shared",
        ),
        sa.Index("ix_agent_secret_shared_credential_id", "shared_credential_id"),
    )

    agent_id: UUID = SqlField(foreign_key="agent.id", nullable=False, ondelete="CASCADE")
    provider: SecretProvider = SqlField(sa_column=Column(sa.String(), nullable=False))
    secret_name: str = SqlField(nullable=False, max_length=255)  # predefined label
    content: str | None = SqlField(
        sa_column=Column(sa.Text(), nullable=True)
    )  # Fernet-encrypted JSON blob; NULL when shared_credential_id is set
    shared_credential_id: UUID | None = SqlField(
        default=None,
        foreign_key="shared_credential.id",
        nullable=True,
        ondelete="RESTRICT",
    )


class AgentSkill(BaseModel, table=True):
    __tablename__: str = "agent_skill"

    __table_args__ = (
        sa.UniqueConstraint("agent_id", "skill_id", name="uq_agent_skill_agent_skill"),
        sa.ForeignKeyConstraint(
            ["skill_id", "pinned_version"],
            ["skill_version.skill_id", "skill_version.version"],
            ondelete="NO ACTION",
            name="fk_agent_skill_pinned_version",
        ),
    )

    agent_id: UUID = SqlField(foreign_key="agent.id", nullable=False, ondelete="CASCADE")
    skill_id: UUID = SqlField(foreign_key="skill.id", nullable=False, ondelete="CASCADE")
    # The exact skill version this agent mounts at start. Skills are pinned
    # explicitly (like template pins): publishing a newer version never moves an
    # existing pin, and recovering from a bad version means re-pinning to an
    # older one. Backfilled to each skill's then-latest at migration.
    pinned_version: int = SqlField(nullable=False)


class AgentLogSnapshot(BaseModel, table=True):
    __tablename__: str = "agent_log_snapshot"

    __table_args__ = (
        Index(
            "ix_agent_log_snapshot_agent_ended",
            "agent_id",
            sa.text("session_ended_at DESC"),
        ),
    )

    agent_id: UUID = SqlField(foreign_key="agent.id", nullable=False, ondelete="CASCADE")
    session_started_at: datetime = SqlField(
        nullable=False,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    session_ended_at: datetime = SqlField(
        nullable=False,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    log_text: str = SqlField(sa_column=Column(sa.Text(), nullable=False))
    byte_size: int = SqlField(nullable=False)


class AgentRestorePoint(BaseModel, table=True):
    __tablename__: str = "agent_restore_point"

    __table_args__ = (
        Index(
            "ix_agent_restore_point_agent_created",
            "agent_id",
            sa.text("created_at DESC"),
        ),
        Index(
            "uq_agent_restore_point_active_capture",
            "agent_id",
            unique=True,
            postgresql_where=sa.text(ACTIVE_CAPTURE_PREDICATE),
        ),
    )

    agent_id: UUID = SqlField(foreign_key="agent.id", nullable=False, ondelete="CASCADE")
    created_by_user_id: UUID | None = SqlField(
        default=None,
        foreign_key="user.id",
        nullable=True,
        ondelete="SET NULL",
    )
    label: str | None = SqlField(default=None, nullable=True, max_length=120)
    status: RestorePointStatus = SqlField(
        default=RestorePointStatus.PENDING,
        sa_column=Column(Enum(RestorePointStatus), nullable=False, server_default="PENDING"),
    )
    origin: RestorePointOrigin = SqlField(
        default=RestorePointOrigin.MANUAL,
        sa_column=Column(Enum(RestorePointOrigin), nullable=False, server_default="MANUAL"),
    )
    agent_type: AgentType = SqlField(sa_column=Column(sa.String(20), nullable=False))
    storage_backend: RestorePointStorage = SqlField(
        default=RestorePointStorage.PVC,
        sa_column=Column(Enum(RestorePointStorage), nullable=False, server_default="PVC"),
    )
    # Set for PVC rows. A row moved into Garage keeps it until its old volume is released.
    pvc_name: str | None = SqlField(default=None, nullable=True, max_length=253)
    # The archive's key inside the Agent's restore-point bucket. Set for Garage rows.
    object_key: str | None = SqlField(default=None, nullable=True, max_length=255)
    archive_format: RestorePointArchiveFormat | None = SqlField(
        default=None,
        sa_column=Column(Enum(RestorePointArchiveFormat), nullable=True),
    )
    # Hex SHA-256 of the archive bytes, checked before a restore wipes the volume.
    archive_sha256: str | None = SqlField(default=None, nullable=True, max_length=64)
    # The most a capture into Garage was allowed to write. Set aside from Garage's free space
    # while it runs, which can't show those bytes yet.
    archive_reserved_bytes: int | None = SqlField(default=None, sa_column=Column(sa.BigInteger(), nullable=True))
    # When reconciliation last found the archive still in Garage.
    verified_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    # The Job copying this PVC row's archive into Garage, while one runs.
    transfer_job_name: str | None = SqlField(default=None, nullable=True, max_length=253)
    transfer_attempts: int = SqlField(default=0, nullable=False, sa_column_kwargs={"server_default": "0"})
    transfer_error: str | None = SqlField(default=None, nullable=True, max_length=500)
    # When the latest transfer started, which the retry backoff counts from.
    transfer_attempted_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    # When a PVC row's archive was moved into Garage. Its old volume is kept for the
    # grace period counted from here, so the move can be undone.
    transferred_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    # When the old volume of a row moved into Garage was deleted. Set while the row still
    # names that volume, its deletion has begun and the move can no longer be undone.
    pvc_released_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    job_name: str | None = SqlField(default=None, nullable=True, max_length=253)
    archive_bytes: int | None = SqlField(default=None, sa_column=Column(sa.BigInteger(), nullable=True))
    file_count: int | None = SqlField(default=None, nullable=True)
    # Files that shrank (zero-padded) or vanished while a live capture read them.
    changed_file_count: int | None = SqlField(default=None, nullable=True)
    skipped_file_count: int | None = SqlField(default=None, nullable=True)
    # What the archive's files take once extracted, in whole blocks; the archive is compressed.
    content_bytes: int | None = SqlField(default=None, sa_column=Column(sa.BigInteger(), nullable=True))
    config_manifest: dict[str, Any] = SqlField(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False),
    )
    failure_reason: str | None = SqlField(default=None, nullable=True, max_length=500)
    # Set when a restore is asked to bring the recorded configuration back with it.
    # The configuration is written only after the Job confirms the volume is back,
    # so the intent has to outlive the request that made it.
    reapply_configuration: bool = SqlField(default=False, nullable=False, sa_column_kwargs={"server_default": "false"})
    # Set when the user chose to restore without a safety copy. A failed or lost restore
    # then leaves this archive restorable, since nothing else holds the Agent's old files.
    backup_skipped_by_user: bool = SqlField(default=False, nullable=False, sa_column_kwargs={"server_default": "false"})
    # Why the recorded configuration did not land, once the volume already has.
    configuration_error: str | None = SqlField(default=None, nullable=True, max_length=500)
    # Who asked for the restore, which is who authorized the configuration write that
    # follows it. Not the same person as the one who captured the restore point.
    restored_by_user_id: UUID | None = SqlField(
        default=None,
        foreign_key="user.id",
        nullable=True,
        ondelete="SET NULL",
    )
    restored_by_display: str | None = SqlField(default=None, nullable=True, max_length=255)
    captured_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )


class AgentLifecycleEmailReceipt(BaseModel, table=True):
    """Idempotency record: a recipient has already been emailed for an Event Delivery.

    Keyed by (delivery_id, recipient_email) rather than event_id alone because a single
    delivery attempt can fan out to several recipients, and a retry must only re-notify
    the recipients that failed last time.
    """

    __tablename__: str = "agent_lifecycle_email_receipt"

    __table_args__ = (
        sa.UniqueConstraint(
            "delivery_id", "recipient_email", name="uq_agent_lifecycle_email_receipt_delivery_recipient"
        ),
    )

    delivery_id: UUID = SqlField(foreign_key="event_delivery.id", nullable=False, ondelete="CASCADE")
    recipient_email: str = SqlField(nullable=False, max_length=320)


class AgentTemplateSkill(BaseModel, table=True):
    __tablename__: str = "agent_template_skill"

    __table_args__ = (
        sa.UniqueConstraint("template_id", "skill_id", name="uq_agent_template_skill"),
        sa.Index("ix_agent_template_skill_template", "template_id"),
        sa.ForeignKeyConstraint(
            ["skill_id", "skill_version"],
            ["skill_version.skill_id", "skill_version.version"],
            ondelete="RESTRICT",
            name="fk_agent_template_skill_version",
        ),
    )

    template_id: UUID = SqlField(foreign_key="agent_template.id", nullable=False, ondelete="CASCADE")
    skill_id: UUID = SqlField(foreign_key="skill.id", nullable=False, ondelete="RESTRICT")
    skill_version: int = SqlField(nullable=False)
    # Rows on the same template sharing a non-NULL group_key form an "at least
    # one of" requirement group (e.g. GitHub OR Bitbucket). NULL means the
    # skill is a standalone AND-required skill, as it always was before groups.
    group_key: str | None = SqlField(default=None, nullable=True, max_length=100)


class AgentTemplateOverrideDraft(BaseModel, table=True):
    __tablename__: str = "agent_template_override_draft"

    __table_args__ = (
        sa.UniqueConstraint("agent_id", name="uq_agent_template_override_draft_agent"),
        sa.ForeignKeyConstraint(
            ["agent_id", "organization_id"],
            ["agent.id", "agent.organization_id"],
            name="fk_agent_template_override_draft_agent_organization",
            ondelete="CASCADE",
        ),
        sa.Index("ix_agent_template_override_draft_organization", "organization_id"),
    )

    organization_id: UUID = SqlField(foreign_key="organization.id", nullable=False, ondelete="CASCADE")
    agent_id: UUID = SqlField(nullable=False)
    created_by_user_id: UUID | None = SqlField(
        default=None,
        foreign_key="user.id",
        nullable=True,
        ondelete="SET NULL",
    )
    source_type: AgentTemplateOverrideSourceType = SqlField(
        sa_column=Column(sa.String(20), nullable=False),
    )
    source_template_key: str = SqlField(nullable=False, max_length=255)
    source_template_version: int = SqlField(nullable=False)
    source_platform_template_id: UUID | None = SqlField(
        default=None,
        foreign_key="platform_template.id",
        nullable=True,
        ondelete="SET NULL",
    )
    source_agent_template_id: UUID | None = SqlField(
        default=None,
        foreign_key="agent_template.id",
        nullable=True,
        ondelete="SET NULL",
    )
    template_name: str = SqlField(nullable=False, max_length=255)
    description: str | None = SqlField(default=None, nullable=True, max_length=500)
    soul_md: str = SqlField(nullable=False)
    identity_md: str = SqlField(nullable=False)
    user_md: str = SqlField(nullable=False)
    tools_md: str = SqlField(nullable=False)
    agents_md: str = SqlField(nullable=False)
    boot_md: str = SqlField(nullable=False)
    bootstrap_md: str = SqlField(nullable=False)
    heartbeat_md: str = SqlField(nullable=False)


class AgentTemplateOverrideVersion(BaseModel, table=True):
    __tablename__: str = "agent_template_override_version"

    __table_args__ = (
        sa.UniqueConstraint("agent_id", "version", name="uq_agent_template_override_version_agent_version"),
        sa.ForeignKeyConstraint(
            ["agent_id", "organization_id"],
            ["agent.id", "agent.organization_id"],
            name="fk_agent_template_override_version_agent_organization",
            ondelete="CASCADE",
        ),
        sa.Index("ix_agent_template_override_version_organization", "organization_id"),
        sa.Index("ix_agent_template_override_version_agent", "agent_id"),
    )

    organization_id: UUID = SqlField(foreign_key="organization.id", nullable=False, ondelete="CASCADE")
    agent_id: UUID = SqlField(nullable=False)
    version: int = SqlField(nullable=False)
    created_by_user_id: UUID | None = SqlField(
        default=None,
        foreign_key="user.id",
        nullable=True,
        ondelete="SET NULL",
    )
    source_type: AgentTemplateOverrideSourceType = SqlField(
        sa_column=Column(sa.String(20), nullable=False),
    )
    source_template_key: str = SqlField(nullable=False, max_length=255)
    source_template_version: int = SqlField(nullable=False)
    source_platform_template_id: UUID | None = SqlField(
        default=None,
        foreign_key="platform_template.id",
        nullable=True,
        ondelete="SET NULL",
    )
    source_agent_template_id: UUID | None = SqlField(
        default=None,
        foreign_key="agent_template.id",
        nullable=True,
        ondelete="SET NULL",
    )
    template_name: str = SqlField(nullable=False, max_length=255)
    description: str | None = SqlField(default=None, nullable=True, max_length=500)
    soul_md: str = SqlField(nullable=False)
    identity_md: str = SqlField(nullable=False)
    user_md: str = SqlField(nullable=False)
    tools_md: str = SqlField(nullable=False)
    agents_md: str = SqlField(nullable=False)
    boot_md: str = SqlField(nullable=False)
    bootstrap_md: str = SqlField(nullable=False)
    heartbeat_md: str = SqlField(nullable=False)


class AgentTemplateOverrideDraftSkill(BaseModel, table=True):
    __tablename__: str = "agent_template_override_draft_skill"

    __table_args__ = (
        sa.UniqueConstraint("draft_id", "skill_id", name="uq_agent_template_override_draft_skill"),
        sa.Index("ix_agent_template_override_draft_skill_draft", "draft_id"),
        sa.ForeignKeyConstraint(
            ["skill_id", "skill_version"],
            ["skill_version.skill_id", "skill_version.version"],
            ondelete="RESTRICT",
            name="fk_agent_template_override_draft_skill_version",
        ),
    )

    draft_id: UUID = SqlField(
        foreign_key="agent_template_override_draft.id",
        nullable=False,
        ondelete="CASCADE",
    )
    skill_id: UUID = SqlField(foreign_key="skill.id", nullable=False, ondelete="RESTRICT")
    skill_version: int = SqlField(nullable=False)
    group_key: str | None = SqlField(default=None, nullable=True, max_length=100)


class AgentTemplateOverrideVersionSkill(BaseModel, table=True):
    __tablename__: str = "agent_template_override_version_skill"

    __table_args__ = (
        sa.UniqueConstraint("version_id", "skill_id", name="uq_agent_template_override_version_skill"),
        sa.Index("ix_agent_template_override_version_skill_version", "version_id"),
        sa.ForeignKeyConstraint(
            ["skill_id", "skill_version"],
            ["skill_version.skill_id", "skill_version.version"],
            ondelete="RESTRICT",
            name="fk_agent_template_override_version_skill_version",
        ),
    )

    version_id: UUID = SqlField(
        foreign_key="agent_template_override_version.id",
        nullable=False,
        ondelete="CASCADE",
    )
    skill_id: UUID = SqlField(foreign_key="skill.id", nullable=False, ondelete="RESTRICT")
    skill_version: int = SqlField(nullable=False)
    group_key: str | None = SqlField(default=None, nullable=True, max_length=100)


class PlatformTemplateSkill(BaseModel, table=True):
    __tablename__: str = "platform_template_skill"

    __table_args__ = (
        sa.UniqueConstraint("template_id", "skill_id", name="uq_platform_template_skill"),
        sa.Index("ix_platform_template_skill_template", "template_id"),
        sa.ForeignKeyConstraint(
            ["skill_id", "skill_version"],
            ["skill_version.skill_id", "skill_version.version"],
            ondelete="RESTRICT",
            name="fk_platform_template_skill_version",
        ),
    )

    template_id: UUID = SqlField(foreign_key="platform_template.id", nullable=False, ondelete="CASCADE")
    skill_id: UUID = SqlField(foreign_key="skill.id", nullable=False, ondelete="RESTRICT")
    skill_version: int = SqlField(nullable=False)
    # Rows on the same template sharing a non-NULL group_key form an "at least
    # one of" requirement group (e.g. GitHub OR Bitbucket). NULL means the
    # skill is a standalone AND-required skill, as it always was before groups.
    group_key: str | None = SqlField(default=None, nullable=True, max_length=100)


class PlatformTemplateDraftSkill(BaseModel, table=True):
    __tablename__: str = "platform_template_draft_skill"

    # Mirrors PlatformTemplateSkill: the required-skill selection currently
    # staged on a Draft Template Version, carried over to platform_template_skill
    # on publish.
    __table_args__ = (
        sa.UniqueConstraint("draft_id", "skill_id", name="uq_platform_template_draft_skill"),
        sa.Index("ix_platform_template_draft_skill_draft", "draft_id"),
        sa.ForeignKeyConstraint(
            ["skill_id", "skill_version"],
            ["skill_version.skill_id", "skill_version.version"],
            ondelete="RESTRICT",
            name="fk_platform_template_draft_skill_version",
        ),
    )

    draft_id: UUID = SqlField(foreign_key="platform_template_draft.id", nullable=False, ondelete="CASCADE")
    skill_id: UUID = SqlField(foreign_key="skill.id", nullable=False, ondelete="RESTRICT")
    skill_version: int = SqlField(nullable=False)
    # None for a standalone (AND-required) skill; otherwise the key of the
    # "at least one of" group this skill belongs to on this draft.
    group_key: str | None = SqlField(default=None, nullable=True, max_length=100)


class AgentTemplateDraftSkill(BaseModel, table=True):
    __tablename__: str = "agent_template_draft_skill"

    # Mirrors AgentTemplateSkill: the required-skill selection currently staged
    # on an organization's Draft Template Version, carried over to
    # agent_template_skill on publish.
    __table_args__ = (
        sa.UniqueConstraint("draft_id", "skill_id", name="uq_agent_template_draft_skill"),
        sa.Index("ix_agent_template_draft_skill_draft", "draft_id"),
        sa.ForeignKeyConstraint(
            ["skill_id", "skill_version"],
            ["skill_version.skill_id", "skill_version.version"],
            ondelete="RESTRICT",
            name="fk_agent_template_draft_skill_version",
        ),
    )

    draft_id: UUID = SqlField(foreign_key="agent_template_draft.id", nullable=False, ondelete="CASCADE")
    skill_id: UUID = SqlField(foreign_key="skill.id", nullable=False, ondelete="RESTRICT")
    skill_version: int = SqlField(nullable=False)
    # None for a standalone (AND-required) skill; otherwise the key of the
    # "at least one of" group this skill belongs to on this draft.
    group_key: str | None = SqlField(default=None, nullable=True, max_length=100)


class AgentSecretCreate(PydanticBaseModel):  # no secret_name — backend stamps it
    provider: SecretProvider
    content: dict

    @model_validator(mode="after")
    def validate_provider_content(self) -> AgentSecretCreate:
        if self.provider in SIGN_IN_ONLY_PROVIDERS:
            raise ValueError(
                f"{PROVIDER_DISPLAY_NAMES[self.provider]} is connected by signing in, not by saving content"
            )
        validate_content(self.provider, self.content)
        return self


class AgentSharedCredentialAttach(PydanticBaseModel):
    shared_credential_id: UUID


class SkillVersionPin(PydanticBaseModel):
    """An explicit skill version pin for an agent assignment."""

    skill_id: UUID
    version: int = Field(ge=1)


class AgentNameSuggestionRead(PydanticBaseModel):
    first_name: str


class AgentDefinition(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    # Template reference. The agent pins to template_version if given, else to
    # the lineage's latest version.
    template_key: str = Field(min_length=1, max_length=255)
    template_version: int | None = None
    model: str | None = None
    # Integration credentials (optional)
    secrets: list[AgentSecretCreate] = Field(default_factory=list)
    shared_credentials: list[AgentSharedCredentialAttach] = Field(default_factory=list)
    # Custom org skills to assign on creation (optional)
    skill_ids: list[UUID] = Field(default_factory=list)
    # Optional explicit version pins for skills in skill_ids. Skills without a
    # pin here are pinned to their latest version at creation time.
    skill_versions: list[SkillVersionPin] = Field(default_factory=list)
    approval_mode: CommandApprovalMode = CommandApprovalMode.AUTO
    verbose_mode: bool = False

    @model_validator(mode="after")
    def validate_unique_secret_providers(self) -> Self:
        providers = [s.provider for s in self.secrets]
        if len(providers) != len(set(providers)):
            raise ValueError("Duplicate secret providers are not allowed")
        return self


class AgentCreate(AgentDefinition):
    agent_type: AgentType = AgentType.OPENCLAW
    # None follows the platform default; see AgentRead.effective_max_turns.
    max_turns: int | None = Field(default=None, ge=MAX_TURNS_MIN, le=MAX_TURNS_MAX)
    file_sync_enabled: bool = True
    # None, or the default's id, follows the platform default. Anything else needs
    # agent.size.manage and a size the Organization may choose.
    agent_size_id: UUID | None = None
    # The same, for the storage size.
    agent_storage_size_id: UUID | None = None


class BotCreate(AgentDefinition):
    pass


class IntegrationPolicyUpdate(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: SecretProvider
    isolated: bool


class AgentUpdate(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    # Template re-pin: point the agent at a different (key, version). Both must
    # be provided together. Per-agent markdown editing is no longer supported —
    # persona changes happen by editing templates in the catalog.
    template_key: str | None = Field(default=None, min_length=1, max_length=255)
    template_version: int | None = None
    model: str | None = None
    skill_ids: list[UUID] = Field(default_factory=list)
    removed_skill_ids: list[UUID] = Field(default_factory=list)
    # Version pins for newly added skills and for re-pinning skills the agent
    # already has (skills not in skill_ids). Every entry must reference a skill
    # the agent ends up with.
    skill_versions: list[SkillVersionPin] = Field(default_factory=list)
    # Integration credentials: upsert (add/replace) + explicit removal.
    # Providers not mentioned in either list are left untouched.
    secrets: list[AgentSecretCreate] | None = None
    shared_credentials: list[AgentSharedCredentialAttach] | None = None
    removed_secret_providers: list[SecretProvider] | None = None
    # Opt in to a server-owned validate/stop/save/start operation.
    restart: bool = False
    policies: list[IntegrationPolicyUpdate] = Field(default_factory=list)
    custom_api: CustomApiConnectionsApply | None = None
    approval_mode: CommandApprovalMode | None = None
    verbose_mode: bool | None = None
    # Unset leaves the limit alone; an explicit null returns the Agent to the
    # platform default, as `model: null` does for the model.
    max_turns: int | None = Field(default=None, ge=MAX_TURNS_MIN, le=MAX_TURNS_MAX)

    @model_validator(mode="before")
    @classmethod
    def reject_legacy_template_slug(cls, values: object) -> object:
        if isinstance(values, dict) and "template_slug" in values:
            raise ValueError("template_slug is no longer supported; use template_key")
        return values

    @model_validator(mode="before")
    @classmethod
    def reject_null_approval_mode(cls, values: object) -> object:
        if isinstance(values, dict) and values.get("approval_mode", ...) is None:
            raise ValueError("approval_mode must be omitted rather than null")
        return values

    @model_validator(mode="before")
    @classmethod
    def reject_null_verbose_mode(cls, values: object) -> object:
        if isinstance(values, dict) and values.get("verbose_mode", ...) is None:
            raise ValueError("verbose_mode must be omitted rather than null")
        return values

    @model_validator(mode="after")
    def validate_skill_operations(self) -> AgentUpdate:
        overlap = set(self.skill_ids) & set(self.removed_skill_ids)
        if overlap:
            ids = ", ".join(str(i) for i in overlap)
            raise ValueError(f"Skill ID(s) cannot be both added and removed: {ids}")
        return self

    @model_validator(mode="after")
    def validate_template_repin(self) -> AgentUpdate:
        if (self.template_key is None) != (self.template_version is None):
            raise ValueError("template_key and template_version must be provided together")
        return self

    @model_validator(mode="after")
    def validate_secret_operations(self) -> AgentUpdate:
        if self.restart and self.model_fields_set - {
            "restart",
            "secrets",
            "shared_credentials",
            "removed_secret_providers",
            "policies",
            "custom_api",
        }:
            raise ValueError("Restart on PATCH is supported for integration changes only")
        policies = [policy.provider for policy in self.policies]
        if len(policies) != len(set(policies)):
            raise ValueError("Duplicate isolation policy providers are not allowed")
        if self.custom_api and (self.custom_api.restart or any(create.restart for create in self.custom_api.creates)):
            raise ValueError("Use the top-level restart choice")
        upserts = [s.provider for s in self.secrets or []]
        if len(upserts) != len(set(upserts)):
            raise ValueError("Duplicate secret providers are not allowed")
        removed = set(self.removed_secret_providers or [])
        overlap = removed & set(upserts)
        if overlap:
            names = ", ".join(p.value for p in overlap)
            raise ValueError(f"Provider(s) cannot be both updated and removed: {names}")
        return self


class AgentOverrideAuthorRead(PydanticBaseModel):
    user_id: UUID | None
    email: str | None
    full_name: str | None


class AgentTemplateOverrideSkillGroup(PydanticBaseModel):
    group_key: str = Field(min_length=1, max_length=100)
    skill_ids: list[UUID] = Field(min_length=1)


class AgentTemplateOverrideRequiredSkillRead(PydanticBaseModel):
    id: UUID
    organization_id: UUID | None
    name: str
    source: str
    required_providers: list[str]
    tools_pointer: str | None
    version: int
    group_key: str | None = None
    created_at: datetime
    updated_at: datetime


def _validate_override_skill_groups(
    standalone_ids: list[UUID],
    groups: list[AgentTemplateOverrideSkillGroup],
) -> None:
    seen_group_keys: set[str] = set()
    seen_in_groups: set[UUID] = set()
    for group in groups:
        if group.group_key in seen_group_keys:
            raise ValueError(f"Duplicate required-skill group_key: {group.group_key}")
        seen_group_keys.add(group.group_key)
        for skill_id in group.skill_ids:
            if skill_id in seen_in_groups:
                raise ValueError(f"Skill {skill_id} cannot belong to more than one required-skill group")
            seen_in_groups.add(skill_id)
    overlap = set(standalone_ids) & seen_in_groups
    if overlap:
        raise ValueError(
            f"Skills cannot be both standalone required and part of a group: {sorted(str(s) for s in overlap)}"
        )


class AgentTemplateOverrideDraftUpdate(PydanticBaseModel):
    expected_updated_at: datetime
    template_name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=500)
    soul_md: str | None = None
    identity_md: str | None = None
    user_md: str | None = None
    tools_md: str | None = None
    agents_md: str | None = None
    boot_md: str | None = None
    bootstrap_md: str | None = None
    heartbeat_md: str | None = None
    required_skill_ids: list[UUID] | None = None
    required_skill_groups: list[AgentTemplateOverrideSkillGroup] | None = None

    @model_validator(mode="after")
    def validate_not_empty(self) -> AgentTemplateOverrideDraftUpdate:
        fields = set(self.model_fields_set) - {"expected_updated_at"}
        if not fields:
            raise ValueError("At least one draft field must be provided")
        if "template_name" in fields and self.template_name is None:
            raise ValueError("template_name cannot be null when updating a draft")
        non_nullable_fields = {
            "soul_md",
            "identity_md",
            "user_md",
            "tools_md",
            "agents_md",
            "boot_md",
            "bootstrap_md",
            "heartbeat_md",
        }
        null_fields = sorted(field for field in fields if field in non_nullable_fields and getattr(self, field) is None)
        if null_fields:
            raise ValueError(f"Draft fields cannot be null: {', '.join(null_fields)}")
        if self.required_skill_ids is not None and self.required_skill_groups is not None:
            _validate_override_skill_groups(self.required_skill_ids, self.required_skill_groups)
        return self


class AgentTemplateOverridePublish(PydanticBaseModel):
    expected_updated_at: datetime


class AgentOverrideEdit(PydanticBaseModel):
    """Edits to an Agent's Override Draft; `draft_updated_at` is required once a draft exists."""

    model_config = ConfigDict(extra="forbid")

    draft_updated_at: datetime | None = None
    template_name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=500)
    soul_md: str | None = None
    identity_md: str | None = None
    user_md: str | None = None
    tools_md: str | None = None
    agents_md: str | None = None
    boot_md: str | None = None
    bootstrap_md: str | None = None
    heartbeat_md: str | None = None
    publish: bool = False


class AgentTemplateSelection(PydanticBaseModel):
    """A configuration selection: the template pin, and optionally the skill pins
    and runtime settings that must hold with it.

    Required skill pins are validated against the assignments the Agent *will* have,
    so a template and its own skills have to arrive in one request.
    """

    selection_type: Literal["platform", "organization", "override"]
    template_key: str | None = Field(default=None, min_length=1, max_length=255)
    template_version: int | None = Field(default=None, ge=1)
    override_version: int | None = Field(default=None, ge=1)
    expected_agent_updated_at: datetime

    # Same vocabulary as AgentUpdate: additive assignment plus explicit removal.
    skill_ids: list[UUID] = Field(default_factory=list)
    removed_skill_ids: list[UUID] = Field(default_factory=list)
    skill_versions: list[SkillVersionPin] = Field(default_factory=list)

    # Unset means "leave as it is"; a null model or max_turns clears the override, as in AgentUpdate.
    model: str | None = None
    approval_mode: CommandApprovalMode | None = None
    verbose_mode: bool | None = None
    max_turns: int | None = Field(default=None, ge=MAX_TURNS_MIN, le=MAX_TURNS_MAX)

    # These columns are not nullable; only `model` and `max_turns` give null a meaning.
    @model_validator(mode="before")
    @classmethod
    def reject_null_approval_mode(cls, values: object) -> object:
        if isinstance(values, dict) and values.get("approval_mode", ...) is None:
            raise ValueError("approval_mode must be omitted rather than null")
        return values

    @model_validator(mode="before")
    @classmethod
    def reject_null_verbose_mode(cls, values: object) -> object:
        if isinstance(values, dict) and values.get("verbose_mode", ...) is None:
            raise ValueError("verbose_mode must be omitted rather than null")
        return values

    @model_validator(mode="after")
    def validate_target(self) -> AgentTemplateSelection:
        if self.selection_type in {"platform", "organization"}:
            if self.template_key is None or self.template_version is None or self.override_version is not None:
                raise ValueError(
                    "Shared template selection requires template_key and template_version, and no override_version"
                )
        elif self.override_version is None or self.template_key is not None or self.template_version is not None:
            raise ValueError("Override selection requires override_version, and no template_key or template_version")
        overlap = set(self.skill_ids) & set(self.removed_skill_ids)
        if overlap:
            raise ValueError("A Skill cannot be both assigned and removed in the same selection")
        return self


class AgentTemplateOverrideSnapshotRead(PydanticBaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    agent_id: UUID
    version: int | None
    template_key: str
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
    source_type: AgentTemplateOverrideSourceType
    source_template_key: str
    source_template_version: int
    source_platform_template_id: UUID | None
    source_agent_template_id: UUID | None
    created_by_user_id: UUID | None
    author: AgentOverrideAuthorRead | None = None
    required_skills: list[AgentTemplateOverrideRequiredSkillRead] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class AgentConfigurationVersionRead(AgentTemplateOverrideSnapshotRead):
    state: Literal["active", "published"] = "published"
    pin_type: AgentTemplatePinType = AgentTemplatePinType.SHARED
    template_source: str | None = None


class AgentTemplateOverrideDraftRead(AgentTemplateOverrideSnapshotRead):
    version: int | None = None
    state: Literal["draft"] = "draft"
    pin_type: AgentTemplatePinType = AgentTemplatePinType.OVERRIDE


class AgentTemplateOverrideVersionRead(AgentTemplateOverrideSnapshotRead):
    version: int
    state: Literal["published"] = "published"
    pin_type: AgentTemplatePinType = AgentTemplatePinType.OVERRIDE


class AgentConfigurationRead(PydanticBaseModel):
    agent_id: UUID
    active: AgentConfigurationVersionRead
    draft: AgentTemplateOverrideDraftRead | None = None
    source_update: AgentConfigurationVersionRead | None = None
    shared_versions: list[AgentConfigurationVersionRead] = Field(default_factory=list)
    override_versions: list[AgentTemplateOverrideVersionRead] = Field(default_factory=list)


class AgentOverrideEditRead(PydanticBaseModel):
    """The edited draft, or the version it became when published."""

    draft: AgentTemplateOverrideDraftRead | None = None
    published: AgentTemplateOverrideVersionRead | None = None


class IntegrationIsolationRead(PydanticBaseModel):
    desired: bool
    supported_modes: list[Literal["direct", "isolated"]]
    direct_description: str
    isolated_description: str
    switch_available: bool = False
    applied: bool | None = None
    generation: UUID | None = None
    pending: bool = True
    last_verified: bool | None = None
    reconnect_required: bool = False


class IntegrationIsolationUpdate(PydanticBaseModel):
    isolated: bool
    restart: bool = False


class AgentSecretRead(PydanticBaseModel):  # label + provider only — no secret values
    model_config = ConfigDict(from_attributes=True)

    provider: SecretProvider
    secret_name: str
    shared_credential_id: UUID | None = None
    shared_credential_name: str | None = None
    isolation: IntegrationIsolationRead | None = None
    source: Literal["agent_secret", "shared_credential", "platform_default"] = "agent_secret"


class AgentAccessRoleRead(PydanticBaseModel):
    id: UUID
    name: str
    permissions: list[PermissionKey]
    is_locked: bool


class AgentAccessCandidateRead(PydanticBaseModel):
    user_id: UUID
    email: str
    full_name: str | None = None
    organization_role: OrganizationRole
    is_pending: bool
    is_creator: bool


class AgentAccessMemberRead(AgentAccessCandidateRead):
    access_role: AgentAccessRoleRead


class AgentGeneralAccessRead(PydanticBaseModel):
    role: AgentAccessRoleRead | None


class AgentAccessSettingsAssignmentUpdate(PydanticBaseModel):
    user_id: UUID
    access_role_id: UUID


class AgentAccessSettingsUpdate(PydanticBaseModel):
    general_access_role_id: UUID | None = None
    assignments: list[AgentAccessSettingsAssignmentUpdate] = Field(default_factory=list)


class AgentAccessSettingsRead(PydanticBaseModel):
    general_access: AgentGeneralAccessRead
    assignments: list[AgentAccessMemberRead]


class AgentAssignedSkillRead(PydanticBaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    source: str
    # Which of the three owning tiers this Skill belongs to — not derived from a
    # shared SkillScope enum (api.domains.skills.models already imports from this
    # module, so importing back would cycle); the caller computes it from the
    # same organization_id/agent_id presence rule skills.models.SkillRead uses.
    scope: Literal["platform", "organization", "agent"]
    required_providers: list[str]
    tools_pointer: str | None
    created_at: datetime
    updated_at: datetime
    required: bool = False
    # The exact skill version this agent is pinned to (explicit, like templates).
    version: int
    update_available: bool = False
    source_skill_id: UUID | None = None
    source_skill_version: int | None = None


AgentModelSource = Literal["default", "override"]


class AgentManagedUpdateRequest(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    skip_backup: bool = False


class AgentManagedUpdateRead(PydanticBaseModel):
    """How the Agent's last managed update ended."""

    outcome: ManagedUpdateOutcome
    #: The automatic backup the update took, when it got that far.
    restore_point_id: UUID | None = None
    #: Why the backup failed; set only for BACKUP_FAILED.
    failure_reason: str | None = None


class AgentStorageMoveRead(PydanticBaseModel):
    """A move of the Agent's data to a volume of another size: running, interrupted, or how
    the last one ended."""

    #: The move is running. Lifecycle and restore point actions are refused until it ends.
    in_progress: bool
    #: The move stopped before the files were back, and has to be finished.
    interrupted: bool
    step: StorageMoveStep | None = None
    outcome: StorageMoveOutcome | None = None
    #: The size the move is for, while it runs or was interrupted.
    target_storage_size: AgentStorageSizeOption | None = None
    #: The backup the move took, when it got that far.
    restore_point_id: UUID | None = None
    failure_reason: str | None = None


def storage_move_read(
    *,
    step: StorageMoveStep | None,
    heartbeat_at: datetime | None,
    outcome: StorageMoveOutcome | None,
    target_storage_size: AgentStorageSizeOption | None,
    restore_point_id: UUID | None,
    failure_reason: str | None,
) -> AgentStorageMoveRead | None:
    """An Agent's storage move as read: None when it has never moved. `target_storage_size` is
    only reported while the move is unfinished."""
    if step is None and outcome is None:
        return None
    in_progress = _storage_move_beating(step, heartbeat_at)
    return AgentStorageMoveRead(
        in_progress=in_progress,
        interrupted=step is not None and not in_progress,
        step=step,
        outcome=outcome,
        target_storage_size=target_storage_size if step is not None else None,
        restore_point_id=restore_point_id,
        failure_reason=failure_reason,
    )


class AgentProvisioningErrorRead(PydanticBaseModel):
    """A failed start, as shown to anyone who can read the Agent.

    Every field is derived from the stored category or rebuilt from validated
    fragments; no cluster text reaches this DTO. See `provisioning_errors.py`.
    """

    model_config = ConfigDict(extra="forbid")

    code: str
    category: AgentProvisioningErrorCategory
    summary: str
    detail: str | None = None


class AgentsMdOverLimitRead(PydanticBaseModel):
    """A running Agent's AGENTS.md is longer than its runtime injects whole."""

    #: The length of the AGENTS.md the running pod was given.
    characters: int
    #: The runtime's per-file limit; past it the middle of the file is cut.
    limit: int


class AgentCreatorRead(PydanticBaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    full_name: str | None
    email: str


RestartReason = Literal["model", "size", "browser", "listen_in_tools", "mcp_servers"]


class RuntimeChangeRead(PydanticBaseModel):
    id: str
    summary: str
    category: str
    priority: Literal["required", "recommended"]


class AgentRead(PydanticBaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    status: AgentStatus
    agent_type: AgentType
    organization_id: UUID
    parent_agent_id: UUID | None = None
    template_key: str
    template_version: int
    template_pin_type: AgentTemplatePinType = AgentTemplatePinType.SHARED
    override_version: int | None = None
    # The stored value: empty means the Agent follows its Organization's default.
    model: str
    # Resolved for the caller so no client re-derives inheritance, and so an
    # inheriting Agent can name the model it will actually run.
    model_source: AgentModelSource
    #: What this Agent would start on now.
    effective_model: str
    #: What its running pod actually started on; "" when it is not running.
    running_model: str
    #: Set only when a running Agent's resolved model has moved since it started, so a
    #: surface can say what a restart would switch it to without recomputing the rule.
    pending_model: str
    #: The stored choice: null means the Agent follows the platform default size.
    agent_size_id: UUID | None = None
    #: The size it would start on now: its chosen one, else the default.
    agent_size: AgentSizeOption | None = None
    #: True only when a running Agent's pod started with other resources than
    #: `agent_size` gives, so a restart would change them.
    pending_size: bool = False
    #: A Platform Administrator set the size; the Organization cannot change it.
    agent_size_set_by_platform: bool = False
    #: The Organization turned Browser on for this Agent.
    browser_enabled: bool = False
    #: True only when a running Agent's pod started with or without the browser and a
    #: restart would change that.
    pending_browser: bool = False
    #: Browser is on, but the Agent's size has less memory than a browser needs, so its next
    #: start gives it no browser.
    browser_size_too_small: bool = False
    #: Browser is on, but the OpenClaw Agent's storage size has less room than a browser needs,
    #: so its next start gives it no browser.
    browser_storage_too_small: bool = False
    #: The tools a listen-in turn may use: null means all of the Agent's tools, a list only
    #: those, plus the tool the Agent posts with.
    listen_in_allowed_tools: list[str] | None = None
    #: True only when a running Agent's pod started with other listen-in tools, so a restart
    #: would change them.
    pending_listen_in_tools: bool = False
    #: The stored storage choice: null means the Agent follows the platform default.
    agent_storage_size_id: UUID | None = None
    #: The storage size it gets now: its chosen one, else the default.
    agent_storage_size: AgentStorageSizeOption | None = None
    #: A Platform Administrator set the storage size; the Organization cannot change it.
    agent_storage_size_set_by_platform: bool = False
    #: What its volume asks for, as last read; null until it has started.
    provisioned_storage_bytes: int | None = None
    #: How full its volume was when last measured, as `df` counts it; both null when it
    #: could not be, with why in `volume_not_measured`, or before it was first measured.
    volume_used_bytes: int | None = None
    volume_available_bytes: int | None = None
    #: When: for a stopped Agent, the last figure it reported before it stopped.
    volume_measured_at: datetime | None = None
    volume_not_measured: str | None = None
    runtime_changes: list[RuntimeChangeRead] = Field(default_factory=list)
    restart_required: bool = False
    restart_reasons: list[RestartReason] = Field(default_factory=list)
    update_available: bool = False
    #: A managed update is running. Lifecycle and restore point actions are
    #: refused until it ends; a client polls until this goes back to false.
    update_in_progress: bool = False
    last_managed_update: AgentManagedUpdateRead | None = None
    #: Set only while a running OpenClaw Agent's AGENTS.md is over OpenClaw's bootstrap
    #: limit, so part of its Template never reaches the model; cleared at its next start
    #: if it fits.
    agents_md_over_limit: AgentsMdOverLimitRead | None = None
    storage_move: AgentStorageMoveRead | None = None
    secrets: list[AgentSecretRead] = Field(default_factory=list)
    skills: list[AgentAssignedSkillRead] = Field(default_factory=list)
    configured_platform_keys: list[str] = Field(default_factory=list)
    #: Platforms whose Connections this Agent's runtime runs natively. A change to
    #: one of them takes effect only after the Agent restarts.
    native_platform_keys: list[str] = Field(default_factory=list)
    approval_mode: CommandApprovalMode
    verbose_mode: bool
    #: The Agent's own turn limit; null when it follows the platform default.
    max_turns: int | None = None
    #: The limit a Hermes run actually gets: the Agent's own, or the platform default.
    effective_max_turns: int
    memory_enabled: bool = False
    #: When it was suspended, and why; it can't start until resumed.
    suspended_at: datetime | None = None
    suspension_reason: SuspensionReason | None = None
    memory_suspended_at: datetime | None = None
    memory_suspension_reason: SuspensionReason | None = None
    #: When it was stopped for critical unusual activity; it can't start until released.
    quarantined_at: datetime | None = None
    last_error: AgentProvisioningErrorRead | None = None
    allowed_actions: list[PermissionKey] = Field(default_factory=list)
    creator: AgentCreatorRead | None = None
    #: Latest recorded inbound or outbound message, withheld without activity.read.
    last_message_at: datetime | None = None
    #: Latest message or successful model call, so background-only work counts.
    #: Withheld without activity.read.
    last_activity_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class AgentSummaryRead(PydanticBaseModel):
    """An Agent as a list screen shows it: a cut of `AgentRead` with the same values.

    The full read runs to kilobytes per Agent (secrets, skills, size, template and update
    state) and a dozen queries per page; a team list needs none of it.
    """

    id: UUID
    name: str
    status: AgentStatus
    agent_type: AgentType
    parent_agent_id: UUID | None = None
    created_at: datetime
    suspended_at: datetime | None = None
    quarantined_at: datetime | None = None
    creator: AgentCreatorRead | None = None
    last_activity_at: datetime | None = None
    configured_platform_keys: list[str] = Field(default_factory=list)
    model_source: AgentModelSource
    effective_model: str
    running_model: str
    pending_model: str
    allowed_actions: list[PermissionKey] = Field(default_factory=list)


class AgentFilter(PydanticBaseModel):
    status: AgentStatus | None = None
    parent_agent_id: UUID | None = None
    include_bots: bool = False


class AgentJobProfile(NamedTuple):
    """What an Agent is set up to do, for background work that judges its activity: its
    pinned template's name, description and instructions, the providers it is connected
    to and its skills' names. No credentials."""

    name: str | None
    description: str | None
    instructions: str | None
    integrations: tuple[str, ...]
    skills: tuple[str, ...]


class PlatformAgentIdentity(NamedTuple):
    """An Agent as the Platform view may name it: identity and lifecycle, nothing more.

    A fixed column list rather than the Agent row, per the Platform oversight ADR's
    explicit-allowlist rule.
    """

    id: UUID
    name: str
    status: AgentStatus
    organization_id: UUID
    organization_name: str
    created_at: datetime | None = None


class PlatformFailedAgent(NamedTuple):
    """An Agent in ERROR as the Platform view may show it: identity and the stored failure.

    The failure columns are read only to be rebuilt through `persisted_provisioning_error`,
    which keeps the category's fixed copy and a detail that matches its grammar.
    """

    id: UUID
    name: str
    organization_id: UUID
    organization_name: str
    last_error_code: str | None
    last_error_detail: str | None
    last_error: str | None
    updated_at: datetime


class PlatformAgentRow(NamedTuple):
    """An Agent as the Platform Agents page reads it: identity, lifecycle and its size.

    A fixed column list, like `PlatformAgentIdentity`; `running_resources` is read only to
    tell whether a size is pending and never leaves the service.
    """

    id: UUID
    name: str
    status: AgentStatus
    agent_type: AgentType
    created_at: datetime
    organization_id: UUID
    organization_name: str
    agent_size_id: UUID | None
    agent_size_set_by_platform: bool
    running_resources: dict[str, int] | None
    agent_storage_size_id: UUID | None
    agent_storage_size_set_by_platform: bool
    provisioned_storage_bytes: int | None
    storage_move_step: StorageMoveStep | None
    storage_move_heartbeat_at: datetime | None
    storage_move_target_size_id: UUID | None
    storage_move_outcome: StorageMoveOutcome | None
    storage_move_restore_point_id: UUID | None
    storage_move_failure_reason: str | None


class PlatformBotRow(NamedTuple):
    """A Bot as its Parent Agent's row on the Platform Agents page names it."""

    id: UUID
    name: str
    status: AgentStatus
    parent_agent_id: UUID


class PlatformBotRead(PydanticBaseModel):
    """A Bot named on its Parent Agent's row on the Platform Agents page."""

    id: UUID
    name: str
    status: AgentStatus


class PlatformAgentRead(PydanticBaseModel):
    """One Agent on the Platform Agents page, as Platform Oversight Data.

    Identity, lifecycle and the size it runs on; never its configuration, so this is not
    `AgentRead` with fields removed. `agent_size` is the size it would start on now, and
    `pending_size` says a running Agent's pod was started on another.
    """

    id: UUID
    name: str
    status: AgentStatus
    agent_type: AgentType
    created_at: datetime
    organization_id: UUID
    organization_name: str
    agent_size_id: UUID | None
    agent_size: AgentSizeOption
    agent_size_set_by_platform: bool
    pending_size: bool
    agent_storage_size_id: UUID | None = None
    agent_storage_size: AgentStorageSizeOption | None = None
    agent_storage_size_set_by_platform: bool = False
    #: What its volume asks for, as last read; null until it has started.
    provisioned_storage_bytes: int | None = None
    #: A move of its data to another size: running, interrupted, or how the last one ended.
    storage_move: AgentStorageMoveRead | None = None
    #: Its live Bots, in slot order; they run in its pod. Only the list fills them in.
    bots: list[PlatformBotRead] = Field(default_factory=list)


class AgentRuntimeDiagnosticsRead(PydanticBaseModel):
    observed_at: datetime
    available: bool = False
    pod_created_at: datetime | None = None
    restart_count: int = 0
    ready: bool = False
    waiting_reason: str | None = None
    termination_reason: str | None = None
    exit_code: int | None = None
    finished_at: datetime | None = None
    current_logs: list[str] = Field(default_factory=list)
    previous_logs: list[str] = Field(default_factory=list)
    current_logs_available: bool = False
    previous_logs_available: bool = False


class AgentHealthRead(PydanticBaseModel):
    status: str
    reason: str | None = None


class AgentHealthItemRead(AgentHealthRead):
    agent_id: UUID


def get_agent_filter(
    status: AgentStatus | None = Query(default=None),
    include_bots: bool = Query(default=False),
) -> AgentFilter:
    return AgentFilter(status=status, include_bots=include_bots)


class AgentLogsRead(PydanticBaseModel):
    model_config = ConfigDict(from_attributes=True)

    lines: list[str]
    source: str
    has_snapshots: bool = False
    snapshot_id: UUID | None = None
    session_started_at: datetime | None = None
    session_ended_at: datetime | None = None


class AgentLogHistoryRead(PydanticBaseModel):
    model_config = ConfigDict(from_attributes=True)

    lines: list[str]
    has_more: bool
    session_ended_at: datetime | None = None
    next_snapshot_id: UUID | None = None


class AgentLlmBudgetState(str, enum.Enum):
    OK = "ok"
    WARNING = "warning"
    EXHAUSTED = "exhausted"
    # Spend has never been observed: we do not know it is fine, only that we have not
    # looked yet.
    UNKNOWN = "unknown"


# Where an Agent's limit in force comes from: its own, the Organization's default for
# Agents, or the Organization's own limit holding either of those down.
AgentLlmBudgetSource = Literal["agent", "default", "organization"]


class AgentLlmBudgetRead(PydanticBaseModel):
    """An Agent's spend limit and what it has spent against it.

    Readable by anyone who may read the Agent's costs (`cost.read` on the Agent).
    """

    # The limit in force on the Agent's key.
    limit_usd: float
    # The Agent's own limit, or None when it follows the Organization's default.
    own_limit_usd: float | None = None
    # Where `limit_usd` comes from: the Agent's own limit, or the default. A default
    # or own limit above the Organization's is held to the Organization's instead.
    source: AgentLlmBudgetSource
    # What an Agent without a limit of its own gets, for "use default ($X)". Only for
    # callers who may change the limit (`can_manage`); None otherwise.
    default_limit_usd: float | None = None
    # The ceiling an Agent's own limit may not exceed: the Organization's limit. Only
    # for callers who may change the limit (`can_manage`); None otherwise.
    organization_limit_usd: float | None = None
    window: str
    state: AgentLlmBudgetState
    spend_usd: float | None = None
    renews_at: datetime | None = None
    can_manage: bool = False


class AgentLlmBudgetListItem(PydanticBaseModel):
    """One row of the Organization's Agent spend-limit overview."""

    agent_id: UUID
    agent_name: str
    limit_usd: float
    own_limit_usd: float | None = None
    source: AgentLlmBudgetSource
    state: AgentLlmBudgetState
    spend_usd: float | None = None


class AgentLlmBudgetUpdate(PydanticBaseModel):
    """An Agent's own spend limit. Null follows the Organization's default."""

    model_config = ConfigDict(extra="forbid")

    budget_usd: float | None = Field(ge=0, allow_inf_nan=False)
