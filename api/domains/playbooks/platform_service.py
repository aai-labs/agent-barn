from collections.abc import Mapping
from dataclasses import dataclass

from fastapi import HTTPException
from injector import inject, singleton
from sqlmodel import Session

from api.core.config import Config
from api.domains.auth.models import CurrentUserContext
from api.domains.events import EventDeliveryDispatcher
from api.domains.llm_providers.access import ModelNotStored, ProviderNotOpen, UnknownConnection, connection_slug
from api.domains.llm_providers.lookup import LlmProviderAccessLookup
from api.domains.llm_providers.models import OPENROUTER_SLUG, LlmProviderConnection, LlmProviderModel
from api.domains.llm_providers.platform_pool import PlatformModelOption, PlatformModelPool
from api.domains.platform_admin.service import PlatformAdminService
from api.domains.playbooks.platform_models import PlatformPlaybookSettingsRead, PlatformPlaybookSettingsUpdate
from api.domains.playbooks.platform_repository import PlatformPlaybookRepository
from api.infrastructure.litellm.client import LiteLLMModelPrice, litellm_price_key

NOT_LISTED = "Choose a supported model from the catalog."
NO_LONGER_OFFERED = "{model} is no longer offered by {connection}. Nothing was saved."


# Extraction asks for a JSON object answer.
def _catalogue_answers_json(model: dict) -> bool:
    return "text" in model.get("output_modalities", []) and "response_format" in model.get("supported_parameters", [])


def _stored_answers_json(
    connection: LlmProviderConnection, model: LlmProviderModel, prices: Mapping[str, LiteLLMModelPrice]
) -> bool:
    key = model.litellm_price_key or litellm_price_key(connection.provider_type, model.model_id)
    price = prices.get(key) if key else None
    return price is not None and price.supports_response_schema


@inject
@singleton
@dataclass
class PlatformPlaybookService:
    """The model every Organization's Playbook Extractions use.

    Runs are billed to the source Agent's own LiteLLM key. Before its first model call a
    run sets that key's model list, which includes this model, and goes on if that fails.
    Organization model allowlists do not apply.
    """

    repository: PlatformPlaybookRepository
    authority: PlatformAdminService
    pool: PlatformModelPool
    llm_provider_access: LlmProviderAccessLookup
    config: Config
    dispatcher: EventDeliveryDispatcher

    def current_model(self) -> str:
        return self.repository.read(self.config.playbook_default_model).model

    def read(self, context: CurrentUserContext) -> PlatformPlaybookSettingsRead:
        self.authority.require_platform_admin(context.user)
        return self.repository.read(self.config.playbook_default_model)

    def models(self, context: CurrentUserContext) -> list[PlatformModelOption]:
        """OpenRouter's text models that accept response_format unless its catalogue can't be read, then
        the stored models LiteLLM's map says support structured responses, unless it can't be read,
        among the live connections with a key and platform features on."""
        self.authority.require_platform_admin(context.user)
        return self._options(with_catalogue=True, catalogue_required=False, price_map_required=False)

    def update(self, data: PlatformPlaybookSettingsUpdate, context: CurrentUserContext) -> PlatformPlaybookSettingsRead:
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

        def in_transaction(session: Session) -> None:
            try:
                self.llm_provider_access.require_platform_model(session, data.model)
            except UnknownConnection, ModelNotStored, ProviderNotOpen:
                raise HTTPException(
                    409, NO_LONGER_OFFERED.format(model=data.model, connection=option.connection)
                ) from None

        result, ids = self.repository.set_model(
            data.model,
            self.config.playbook_default_model,
            context.user.id,
            context.user.full_name or context.user.email,
            in_transaction,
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
            catalogue_filter=_catalogue_answers_json,
            stored_filter=_stored_answers_json,
            price_map_required=price_map_required,
        )
