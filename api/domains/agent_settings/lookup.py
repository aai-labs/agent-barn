from dataclasses import dataclass
from uuid import UUID

from injector import inject, singleton
from sqlmodel import Session

from api.core.config import Config
from api.domains.agent_settings.models import IdleAutostopPolicy, PlatformIdleAutostopRead
from api.domains.agent_settings.platform_repository import (
    PlatformAgentSettingsRepository,
    PlatformIdleAutostopRepository,
)
from api.domains.agent_settings.repository import AgentSettingsRepository


@inject
@singleton
@dataclass
class AgentSettingsLookupService:
    """Read-only Agent Settings resolution for other domains' services.

    Lives in its own module importing nothing but the repositories and config, so the
    services AgentSettingsService itself depends on (AgentService, for Agent counts,
    and OrganizationService, for the allowlist invariant) can inject it without an
    import cycle. Mirrors OrganizationLookupService.
    """

    repository: AgentSettingsRepository
    platform_repository: PlatformAgentSettingsRepository
    platform_idle_autostop_repository: PlatformIdleAutostopRepository
    config: Config

    def volume_alerts_enabled(self, organization_id: UUID) -> bool:
        """Whether the Organization's Owners and Admins are emailed when an Agent's storage is
        close to full: on unless the Organization turned it off."""
        settings = self.repository.get_for_org(organization_id)
        return settings is None or settings.volume_alerts_enabled is not False

    def get_default_model(self, organization_id: UUID) -> str | None:
        """The Organization's own default, or None when it follows the platform."""
        settings = self.repository.get_for_org(organization_id)
        return settings.default_model if settings else None

    def resolve_default_model(self, organization_id: UUID) -> str:
        """The model an Agent without an explicit override runs on.

        Falls back to the platform default model rather than snapshotting it, so an
        Organization that never set a default follows platform upgrades.
        Never raises: a missing Organization resolves to the platform default, and
        callers that care about existence check it separately.
        """
        return self.get_default_model(organization_id) or self.platform_default_model()

    def platform_default_model(self) -> str:
        """The platform default model an Organization without its own default follows: the one a
        Platform Administrator saved, else AGENT_DEFAULT_MODEL."""
        return self.platform_repository.read(self.config.agent_default_model).model

    def hold_platform_default(self, session: Session) -> str:
        """As `platform_default_model`, read in the caller's transaction after taking the platform
        default lock shared, held until that transaction ends. Take it before any connection lock."""
        return self.platform_repository.hold_platform_default(session, self.config.agent_default_model)

    def get_default_agent_llm_budget(self, organization_id: UUID) -> float | None:
        """The Organization's own default Agent spend limit, or None when it follows
        the platform's."""
        settings = self.repository.get_for_org(organization_id)
        return settings.default_agent_llm_budget_usd if settings else None

    def resolve_default_agent_llm_budget(self, organization_id: UUID) -> float:
        """The limit an Agent without one of its own is held to (before the
        Organization's own limit caps it). Tracks AGENT_DEFAULT_LLM_BUDGET_USD while
        the Organization has not chosen, like the default model does."""
        own = self.get_default_agent_llm_budget(organization_id)
        return own if own is not None else self.config.agent_default_llm_budget_usd

    def configured_idle_autostop(self) -> PlatformIdleAutostopRead:
        """Idle autostop for the platform until a Platform Administrator saves it:
        AGENT_IDLE_AUTOSTOP_ENABLED / AGENT_IDLE_AUTOSTOP_DAYS."""
        return PlatformIdleAutostopRead(
            enabled=self.config.agent_idle_autostop_enabled, max_idle_days=self.config.agent_idle_autostop_days
        )

    def platform_idle_autostop(self) -> PlatformIdleAutostopRead:
        """Idle autostop for the platform: what a Platform Administrator saved, else the config."""
        return self.platform_idle_autostop_repository.read(self.configured_idle_autostop())

    def resolve_idle_autostop(self, organization_id: UUID) -> IdleAutostopPolicy:
        """The idle autostop policy the sweep applies to the Organization's Agents.

        While the platform has it on, it is on, and the window is the Organization's own held
        to at most the platform's: an Organization cannot keep an idle Agent longer than the
        platform allows, and a choice made before the platform lowered its window is kept but
        not exceeded. While the platform has it off, it is on only where the Organization
        turned it on. Either way an Organization without a window of its own uses the platform's.
        """
        platform = self.platform_idle_autostop()
        settings = self.repository.get_for_org(organization_id)
        own_enabled = settings.idle_autostop_enabled if settings else None
        own_days = settings.idle_autostop_days if settings else None
        days = platform.max_idle_days if own_days is None else own_days
        if platform.enabled:
            return IdleAutostopPolicy(enabled=True, idle_days=min(days, platform.max_idle_days))
        return IdleAutostopPolicy(enabled=own_enabled is True, idle_days=days)
