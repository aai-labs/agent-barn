import logging
from dataclasses import dataclass

from injector import inject, singleton

from api.core.config import Config
from api.domains.agent_settings.models import PlatformDefaultModelRead
from api.domains.agent_settings.platform_models import PlatformDefaultModelOption
from api.domains.agent_settings.platform_repository import PlatformAgentSettingsRepository
from api.domains.auth.models import CurrentUserContext
from api.domains.llm_providers.lookup import LlmProviderAccessLookup
from api.domains.llm_providers.models import OPENROUTER_SLUG
from api.domains.platform_admin.service import PlatformAdminService
from api.infrastructure.openrouter.client import OpenRouterClient, OpenRouterError

logger = logging.getLogger(__name__)


@inject
@singleton
@dataclass
class PlatformDefaultModelService:
    """The model Agents of Organizations without their own default run on."""

    repository: PlatformAgentSettingsRepository
    authority: PlatformAdminService
    catalog: OpenRouterClient
    llm_provider_access: LlmProviderAccessLookup
    config: Config

    def read(self, context: CurrentUserContext) -> PlatformDefaultModelRead:
        self.authority.require_platform_admin(context.user)
        return self.repository.read(self.config.agent_default_model)

    def models(self, context: CurrentUserContext) -> list[PlatformDefaultModelOption]:
        """The platform pool: OpenRouter's catalogue, unless it can't be read, then every other live
        connection's stored models, whoever each connection is open to."""
        self.authority.require_platform_admin(context.user)
        options: list[PlatformDefaultModelOption] = []
        for connection, models in self.llm_provider_access.live_models():
            if connection.slug == OPENROUTER_SLUG:
                try:
                    catalogue = self.catalog.list_models()
                except OpenRouterError as e:
                    logger.warning("OpenRouter catalog unavailable, leaving its models out of the platform pool: %s", e)
                    continue
                options.extend(
                    PlatformDefaultModelOption(
                        value=f"litellm/{OPENROUTER_SLUG}/{model['id']}",
                        label=model["name"],
                        connection=connection.name,
                    )
                    for model in sorted(catalogue, key=lambda model: model["id"])
                )
                continue
            options.extend(
                PlatformDefaultModelOption(
                    value=f"litellm/{connection.slug}/{model.model_id}",
                    label=model.model_id,
                    connection=connection.name,
                )
                for model in models
            )
        return options
