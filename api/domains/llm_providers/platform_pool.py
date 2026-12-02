import logging
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import HTTPException
from injector import inject, singleton
from pydantic import BaseModel

from api.domains.llm_providers.lookup import LlmProviderAccessLookup
from api.domains.llm_providers.models import OPENROUTER_SLUG, OrganizationAccess
from api.infrastructure.openrouter.client import OpenRouterClient, OpenRouterError

logger = logging.getLogger(__name__)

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

    def options(
        self,
        *,
        with_catalogue: bool,
        catalogue_required: bool,
        gateway_prefix: str = "",
        all_organizations_only: bool = False,
        sort_catalogue: bool = False,
        catalogue_filter: Callable[[dict], bool] = _every_model,
    ) -> list[PlatformModelOption]:
        """Every live connection's models with a key, OpenRouter's catalogue first unless it is skipped
        or can't be read, then the others' stored models. Raises 503 when the catalogue is required and
        can't be read."""
        options: list[PlatformModelOption] = []
        for connection, models in self.llm_provider_access.live_models():
            if all_organizations_only and connection.organization_access != OrganizationAccess.ALL:
                continue
            if connection.slug == OPENROUTER_SLUG:
                if not with_catalogue:
                    continue
                try:
                    catalogue = self.catalog.list_models()
                except OpenRouterError as e:
                    if catalogue_required:
                        raise HTTPException(503, CATALOGUE_UNAVAILABLE) from None
                    logger.warning("OpenRouter catalog unavailable, leaving its models out of the platform pool: %s", e)
                    continue
                listed = sorted(catalogue, key=lambda model: model["id"]) if sort_catalogue else catalogue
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
            options.extend(
                PlatformModelOption(
                    value=f"{gateway_prefix}{connection.slug}/{model.model_id}",
                    label=model.model_id,
                    connection=connection.name,
                )
                for model in models
            )
        return options
