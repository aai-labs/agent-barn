"""The Integration Plugin seam: one class per tool-Integration provider.

An Integration varies along two independent axes — the credential/provider and the
agent-side CLI that reaches it — so provider behavior lives here and CLI materialization
lives behind ``RuntimeToolAdapter``. See
``docs/adr/2026-09-02-integration-plugin-and-runtime-tool-adapter-seams.md``.

Plugins are imported by both the API (at agent start) and, once it exists, the credential
gateway (per request). They therefore depend only on credential models, stdlib, and the
HTTP client — never on routes, the SQLAlchemy session, or the Kubernetes client.
"""

from __future__ import annotations

import enum
from abc import ABC
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from api.domains.agents.models import SecretContent, SecretProvider
from api.infrastructure.integration_validators.result import IntegrationValidationResult


class TokenBrokerService(str, enum.Enum):
    SHAREPOINT = "sharepoint"


class EgressMode(str, enum.Enum):
    """How a provider's real credential reaches the upstream service.

    See ``docs/adr/2026-09-02-credential-gateway-egress-modes.md``.
    """

    #: The gateway substitutes the real authorization on a forwarded request. The
    #: credential never enters the agent pod.
    GATEWAY_PROXY = "gateway_proxy"
    #: The gateway mints a short-lived upstream token the pod uses directly. The pod
    #: never holds a renewable grant.
    TOKEN_BROKER = "token_broker"
    #: The gateway answers the agent's request itself through the plugin's ``serve``, for
    #: a credential that cannot be narrowed (a Gmail app password) or a protocol that is
    #: not HTTP. Nothing is forwarded or minted: the pod holds only its gateway token.
    GATEWAY_SERVED = "gateway_served"
    #: The credential is materialized into the pod. Retained as the rollout fallback
    #: and as the recorded escape hatch for a CLI whose auth cannot be redirected.
    DIRECT = "direct"


@dataclass(frozen=True)
class OutboundRequest:
    """One upstream HTTP request a ``GATEWAY_PROXY`` plugin may re-authorize.

    The gateway has already stripped the agent's gateway token before a plugin sees
    this, so a plugin never has to remove it.
    """

    method: str
    path: str
    headers: dict[str, str] = field(default_factory=dict)
    query: dict[str, str] = field(default_factory=dict)
    sensitive_headers: frozenset[str] = frozenset()

    def with_headers(self, headers: dict[str, str], *, sensitive: bool = False) -> OutboundRequest:
        sensitive_headers = self.sensitive_headers
        if sensitive:
            sensitive_headers |= frozenset(name.lower() for name in headers)
        return OutboundRequest(
            self.method,
            self.path,
            {**self.headers, **headers},
            dict(self.query),
            sensitive_headers,
        )

    def with_query(self, query: dict[str, str]) -> OutboundRequest:
        return OutboundRequest(
            self.method,
            self.path,
            dict(self.headers),
            {**self.query, **query},
            self.sensitive_headers,
        )


@dataclass(frozen=True)
class MintedToken:
    """A short-lived upstream credential produced by a ``TOKEN_BROKER`` plugin."""

    value: str
    #: Seconds of remaining validity at the moment of minting. The pod re-fetches rather
    #: than tracking wall-clock expiry, so a relative lifetime avoids clock-skew bugs.
    expires_in: int
    scopes: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ServedRequest:
    """One agent request a ``GATEWAY_SERVED`` plugin answers itself.

    The shape of aai-cli's Custom API request object, which an isolated ``custom_api``
    profile posts to the gateway. ``url`` is an address inside the profile's base URL,
    not a host the gateway contacts.
    """

    method: str
    url: str
    query: Mapping[str, object] = field(default_factory=dict)
    body: object = None


@dataclass(frozen=True)
class ServedResponse:
    """The provider's answer, returned to aai-cli as ``{status, body}``."""

    status: int
    #: Any JSON value.
    body: Any
    #: The host the plugin contacted for this answer. None when it answered without contacting one.
    contacted_host: str | None = None


class UpstreamAuthenticationError(Exception):
    """A plugin could not obtain the short-lived authorization needed to proxy."""


@dataclass(frozen=True)
class RuntimeArtifacts:
    """What a ``RuntimeToolAdapter`` contributes to one agent's pod.

    Deliberately carries no Kubernetes types, matching the existing pure string/dict
    builder convention in ``agents/aai_cli_artifacts.py`` and ``agents/gog_artifacts.py``.
    """

    #: Config-file contents keyed by an adapter-defined logical name.
    files: dict[str, str] = field(default_factory=dict)
    #: Environment for the pod Secret. May carry credential material.
    env: dict[str, str] = field(default_factory=dict)
    #: Block appended to AGENTS.md, which both runtimes auto-load.
    policy_md: str = ""


class IntegrationPlugin[ContentT: SecretContent](ABC):
    """One tool-Integration provider: its credential, validation, and egress behavior.

    Generic over the provider's credential model so a plugin's overrides can name their
    concrete content type (``GithubContent``) instead of widening to ``SecretContent``.
    """

    #: Canonical lowercase key. Matches the stored ``SecretProvider`` value.
    key: str
    #: The enum member this plugin owns. Retained while ``SecretProvider`` is still the
    #: persisted column type; the registry checks that ``key`` and ``provider`` agree.
    provider: SecretProvider
    #: Backend-stamped label; never user-entered.
    display_name: str
    schema_version: int = 1
    credentials_model: type[ContentT]
    egress_mode: EgressMode = EgressMode.DIRECT
    # A durable broker needs a domain service with storage locks, not a pure plugin call.
    token_broker_service: TokenBrokerService | None = None
    #: Which agent-side CLI reaches this provider. Must resolve to a registered adapter.
    runtime_tool: str
    #: Whether an org-scoped Shared Credential may carry this provider. OAuth-based
    #: providers are excluded because their consent is per-agent.
    shared_credential_eligible: bool = False
    #: Saving a Shared Credential asks the live provider first. Set where only the provider
    #: can tell that a setting the user picked is wrong, such as the Atlassian token type:
    #: whoever later attaches the credential to an Agent may not be able to edit it.
    shared_credential_live_validated: bool = False
    #: Bundled skill slugs auto-mounted when this provider is configured.
    bundled_skill_slugs: tuple[str, ...] = ()
    #: Seconds the gateway waits on this provider's upstream before giving up. Providers
    #: whose calls run long (an LLM answering a question) raise it.
    upstream_timeout_seconds: int = 30
    #: Most requests the gateway keeps in flight to this provider per process. Each one holds
    #: a thread from a shared pool, so a slow provider is capped to leave room for the rest.
    max_concurrent_upstream: int | None = None
    #: The upstream host comes from the credential rather than from this plugin, so the
    #: gateway may only reach it at a public address, checked on every hop.
    upstream_public_only: bool = False
    #: The provider's paths hold URL-encoded segments, such as GitLab's ``group%2Fapp``,
    #: that mean something different once decoded.
    preserve_encoded_path: bool = False

    def validate_external(self, content: ContentT) -> IntegrationValidationResult | None:
        """Check the credential against the live provider.

        ``None`` means this provider has no live validator, which keeps it
        schema-validated only — the existing contract for the calendars and Firecrawl.
        """
        del content
        return None

    def validate_direct_content(self, content: ContentT) -> None:
        """Raise ``ValueError`` if this credential cannot be materialized directly.

        A gateway-capable plugin defaults to resolving its upstream, because a credential
        that names no usable upstream (for example a scoped Atlassian token with no cloud id)
        must fail rather than silently skip its profile. A plugin whose gateway route is
        narrower than its direct route overrides this.
        """
        if self.egress_mode == EgressMode.GATEWAY_PROXY:
            self.upstream_base_url(content)

    # --- GATEWAY_PROXY seam ---

    def upstream_base_url(self, content: ContentT) -> str:
        """Absolute base URL the gateway forwards to for this credential."""
        raise NotImplementedError(f"{self.key} is not a {EgressMode.GATEWAY_PROXY.value} provider")

    def apply_upstream_auth(self, content: ContentT, request: OutboundRequest) -> OutboundRequest:
        """Attach the real upstream authorization to a forwarded request.

        A method rather than a declarative scheme table: bearer, basic, custom header,
        query parameter, and request signing all cost the same amount of interface here.
        """
        raise NotImplementedError(f"{self.key} is not a {EgressMode.GATEWAY_PROXY.value} provider")

    # --- TOKEN_BROKER seam ---

    def mint_upstream_token(self, content: ContentT) -> MintedToken:
        """Mint a short-lived upstream token for the agent pod to use directly.

        Synchronous to match ``apply_upstream_auth``, which also performs provider I/O.
        The gateway runs both off the event loop.
        """
        raise NotImplementedError(f"{self.key} is not a {EgressMode.TOKEN_BROKER.value} provider")

    # --- GATEWAY_SERVED seam ---

    def serve(self, content: ContentT, request: ServedRequest) -> ServedResponse:
        """Answer an agent's request with the credential, without it leaving the gateway.

        Owns everything provider-specific: which requests exist, the upstream I/O, and
        mapping failures to a status the agent can read. Refuse anything not explicitly
        supported. Synchronous, like the other seams; the gateway runs it off the event loop.
        """
        raise NotImplementedError(f"{self.key} is not a {EgressMode.GATEWAY_SERVED.value} provider")
