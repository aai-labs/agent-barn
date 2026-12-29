import logging
from dataclasses import dataclass
from uuid import UUID

from injector import inject, singleton

from api.domains.llm_providers.access import connection_model_id, connection_slug
from api.domains.llm_providers.lookup import LlmProviderAccessLookup
from api.domains.llm_providers.models import OPENROUTER_SLUG
from api.infrastructure.litellm.client import LiteLLMClient, LiteLLMError, litellm_price_key
from api.infrastructure.openrouter.client import OpenRouterClient, OpenRouterError

logger = logging.getLogger(__name__)


@inject
@singleton
@dataclass
class ModelImageLookup:
    llm_provider_access: LlmProviderAccessLookup
    catalog: OpenRouterClient
    litellm: LiteLLMClient

    def accepts_images(self, model: str, organization_id: UUID) -> bool:
        """Whether the model reads images: as OpenRouter's catalogue says for its models, and as
        LiteLLM's model map says for another connection's. False when neither can say, so a start
        never fails on it."""
        try:
            if connection_slug(model) == OPENROUTER_SLUG:
                return self._catalogue_says(connection_model_id(model))
            return self._model_map_says(model, organization_id)
        except (OpenRouterError, LiteLLMError) as error:
            logger.warning("Could not read whether %s accepts images, so it gets none: %s", model, error)
            return False

    def _catalogue_says(self, model_id: str) -> bool:
        return any(
            entry["id"] == model_id and "image" in entry.get("input_modalities", [])
            for entry in self.catalog.list_models()
        )

    def _model_map_says(self, model: str, organization_id: UUID) -> bool:
        slug, model_id = connection_slug(model), connection_model_id(model)
        for connection, stored in self.llm_provider_access.open_models(organization_id):
            for entry in stored:
                if connection.slug == slug and entry.model_id == model_id:
                    key = entry.litellm_price_key or litellm_price_key(connection.provider_type, model_id)
                    price = self.litellm.get_model_prices().get(key) if key else None
                    return price is not None and price.supports_vision
        return False
