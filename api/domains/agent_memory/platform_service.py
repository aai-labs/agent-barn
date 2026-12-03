from collections.abc import Mapping
from dataclasses import dataclass

from fastapi import HTTPException
from injector import inject, singleton
from sqlmodel import Session

from api.core.config import Config
from api.domains.agent_memory.platform_models import PlatformMemorySettingsRead, PlatformMemorySettingsUpdate
from api.domains.agent_memory.platform_repository import PlatformMemoryRepository
from api.domains.auth.models import CurrentUserContext
from api.domains.events import EventDeliveryDispatcher
from api.domains.llm_providers.access import ModelNotStored, ProviderNotOpen, UnknownConnection, connection_slug
from api.domains.llm_providers.lookup import LlmProviderAccessLookup
from api.domains.llm_providers.models import OPENROUTER_SLUG, LlmProviderConnection, LlmProviderModel
from api.domains.llm_providers.platform_pool import PlatformModelOption, PlatformModelPool
from api.domains.platform_admin.service import PlatformAdminService
from api.infrastructure.litellm.client import LiteLLMClient, LiteLLMError, LiteLLMModelPrice, litellm_price_key

NOT_LISTED = "Choose a supported memory-processing model from the catalog."
NO_LONGER_OFFERED = "{model} is no longer offered by {connection}. Nothing was saved."


# Hindsight needs text, structured responses, and function tools.
def _catalogue_supports_memory(model: dict) -> bool:
    parameters = model.get("supported_parameters", [])
    return (
        "text" in model.get("output_modalities", [])
        and "tools" in parameters
        and bool({"response_format", "structured_outputs"}.intersection(parameters))
    )


def _stored_supports_memory(
    connection: LlmProviderConnection, model: LlmProviderModel, prices: Mapping[str, LiteLLMModelPrice]
) -> bool:
    key = model.litellm_price_key or litellm_price_key(connection.provider_type, model.model_id)
    price = prices.get(key) if key else None
    return price is not None and price.supports_function_calling and price.supports_response_schema


@inject
@singleton
@dataclass
class PlatformMemoryService:
    repository: PlatformMemoryRepository
    authority: PlatformAdminService
    pool: PlatformModelPool
    llm_provider_access: LlmProviderAccessLookup
    litellm: LiteLLMClient
    config: Config
    dispatcher: EventDeliveryDispatcher

    def read(self, context: CurrentUserContext) -> PlatformMemorySettingsRead:
        self.authority.require_platform_admin(context.user)
        return self.repository.read(self.config.memory_default_model)

    def models(self, context: CurrentUserContext) -> list[PlatformModelOption]:
        """OpenRouter's models with text, tools and structured responses unless its catalogue can't be
        read, then the stored models LiteLLM's map says support tools and structured responses, unless
        it can't be read, among the live connections with a key and platform features on."""
        self.authority.require_platform_admin(context.user)
        return self._options(with_catalogue=True, catalogue_required=False, price_map_required=False)

    def update(self, data: PlatformMemorySettingsUpdate, context: CurrentUserContext) -> PlatformMemorySettingsRead:
        """Refused with 503 while the catalogue an OpenRouter model needs, or the map a stored model
        needs, can't be read, 422 for a model not listed, and 409 when, under the connection's lock, it
        is no longer offered or its connection's platform features are off."""
        self.authority.require_platform_admin(context.user)
        on_openrouter = connection_slug(data.model) == OPENROUTER_SLUG
        options = self._options(
            with_catalogue=on_openrouter, catalogue_required=on_openrouter, price_map_required=not on_openrouter
        )
        option = next((option for option in options if option.value == data.model), None)
        if option is None:
            raise HTTPException(422, NOT_LISTED)
        hashes = self.config.memory_cost_key_hashes
        active = self.config.memory_litellm_active_key_hash or (next(iter(hashes)) if len(hashes) == 1 else "")
        if not active or active not in hashes:
            raise HTTPException(503, "The active Agent Memory model key is not configured.")

        def prepare(session: Session, previous: str) -> None:
            try:
                self.llm_provider_access.require_platform_model(session, data.model)
            except UnknownConnection, ModelNotStored, ProviderNotOpen:
                raise HTTPException(
                    409, NO_LONGER_OFFERED.format(model=data.model, connection=option.connection)
                ) from None
            try:
                self.litellm.allow_memory_models(active, [self.config.memory_default_model, previous, data.model])
            except LiteLLMError:
                raise HTTPException(
                    503, "The memory model could not be enabled. Your setting was not changed."
                ) from None

        result, ids = self.repository.set_model(
            data.model,
            self.config.memory_default_model,
            context.user.id,
            context.user.full_name or context.user.email,
            prepare,
        )
        self.dispatcher.enqueue_immediate(ids)
        return result

    def _options(
        self, *, with_catalogue: bool, catalogue_required: bool, price_map_required: bool
    ) -> list[PlatformModelOption]:
        return self.pool.options(
            with_catalogue=with_catalogue,
            catalogue_required=catalogue_required,
            platform_features_only=True,
            catalogue_filter=_catalogue_supports_memory,
            stored_filter=_stored_supports_memory,
            price_map_required=price_map_required,
        )
