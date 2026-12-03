import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from fastapi import HTTPException
from injector import inject, singleton
from pydantic import BaseModel

from api.domains.llm_providers.lookup import LlmProviderAccessLookup
from api.domains.llm_providers.models import (
    OPENROUTER_SLUG,
    LlmProviderConnection,
    LlmProviderModel,
)
from api.infrastructure.litellm.client import LiteLLMClient, LiteLLMError, LiteLLMModelPrice
from api.infrastructure.openrouter.client import OpenRouterClient, OpenRouterError

logger = logging.getLogger(__name__)

type StoredFilter = Callable[[LlmProviderConnection, LlmProviderModel, Mapping[str, LiteLLMModelPrice]], bool]

CATALOGUE_UNAVAILABLE = "The model catalog is unavailable."


class PlatformModelOption(BaseModel):
    value: str
    label: str
    connection: str


def _every_model(_: dict) -> bool:
    return True


@inject
@singleton
@dataclass
class PlatformModelPool:
    llm_provider_access: LlmProviderAccessLookup
    catalog: OpenRouterClient
    litellm: LiteLLMClient

    def options(
        self,
        *,
        with_catalogue: bool,
        catalogue_required: bool,
        gateway_prefix: str = "",
        platform_features_only: bool = False,
        sort_catalogue: bool = False,
        catalogue: Callable[[], list[dict]] | None = None,
        catalogue_filter: Callable[[dict], bool] = _every_model,
        stored_filter: StoredFilter | None = None,
        price_map_required: bool = False,
    ) -> list[PlatformModelOption]:
        """Every live connection's models with a key, OpenRouter's catalogue first unless it is skipped
        or can't be read, then the others' stored models. Raises 503 when the catalogue is required and
        can't be read. With `stored_filter`, LiteLLM's model map is read once, when a connection other
        than OpenRouter has models; while it can't be read the stored models are left out, or 503 is
        raised when `price_map_required`. `catalogue` reads OpenRouter's catalogue in place of
        `list_models`."""
        options: list[PlatformModelOption] = []
        prices: Mapping[str, LiteLLMModelPrice] | None = None
        for connection, models in self.llm_provider_access.live_models():
            if platform_features_only and not connection.platform_features:
                continue
            if connection.slug == OPENROUTER_SLUG:
                if not with_catalogue:
                    continue
                try:
                    entries = (catalogue or self.catalog.list_models)()
                except OpenRouterError as e:
                    if catalogue_required:
                        raise HTTPException(503, CATALOGUE_UNAVAILABLE) from None
                    logger.warning("OpenRouter catalog unavailable, leaving its models out of the platform pool: %s", e)
                    continue
                listed = sorted(entries, key=lambda model: model["id"]) if sort_catalogue else entries
                options.extend(
                    PlatformModelOption(
                        value=f"{gateway_prefix}{OPENROUTER_SLUG}/{model['id']}",
                        label=model["name"],
                        connection=connection.name,
                    )
                    for model in listed
                    if catalogue_filter(model)
                )
                continue
            if stored_filter is not None and models and prices is None:
                prices = self._price_map(required=price_map_required)
            options.extend(
                PlatformModelOption(
                    value=f"{gateway_prefix}{connection.slug}/{model.model_id}",
                    label=model.model_id,
                    connection=connection.name,
                )
                for model in models
                if stored_filter is None or stored_filter(connection, model, prices or {})
            )
        return options

    def _price_map(self, *, required: bool) -> Mapping[str, LiteLLMModelPrice]:
        try:
            return self.litellm.get_model_prices()
        except LiteLLMError as e:
            if required:
                raise HTTPException(503, CATALOGUE_UNAVAILABLE) from None
            logger.warning("LiteLLM model map unavailable, leaving stored models out of the platform pool: %s", e)
            return {}
