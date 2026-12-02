import logging
from dataclasses import dataclass

from fastapi import HTTPException
from injector import inject, singleton
from sqlmodel import Session

from api.core.config import Config
from api.domains.agent_settings.models import PlatformDefaultModelRead
from api.domains.agent_settings.platform_models import PlatformDefaultModelOption, PlatformDefaultModelUpdate
from api.domains.agent_settings.platform_repository import PlatformAgentSettingsRepository
from api.domains.auth.models import CurrentUserContext
from api.domains.events import EventDeliveryDispatcher
from api.domains.llm_providers.access import ModelNotStored, UnknownConnection, connection_slug
from api.domains.llm_providers.lookup import LlmProviderAccessLookup
from api.domains.llm_providers.models import OPENROUTER_SLUG
from api.domains.llm_providers.service import MAX_NAMED_ORGANIZATIONS
from api.domains.platform_admin.service import PlatformAdminService
from api.infrastructure.openrouter.client import OpenRouterClient, OpenRouterError

logger = logging.getLogger(__name__)

NOT_LISTED = "Choose one of the listed models."
CATALOGUE_UNAVAILABLE = "The model catalog is unavailable."
NO_LONGER_STORED = "{model} is no longer one of {connection}'s models. Nothing was saved."
STRANDED = "{connection} isn't open to {names}, whose Agents follow the platform default. Nothing was saved."


def _stranded(connection: str, names: list[str]) -> str:
    named = ", ".join(names[:MAX_NAMED_ORGANIZATIONS])
    more = len(names) - MAX_NAMED_ORGANIZATIONS
    rest = f" and {more} more organization{'' if more == 1 else 's'}" if more > 0 else ""
    return STRANDED.format(connection=connection, names=f"{named}{rest}")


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
    dispatcher: EventDeliveryDispatcher

    def read(self, context: CurrentUserContext) -> PlatformDefaultModelRead:
        self.authority.require_platform_admin(context.user)
        return self.repository.read(self.config.agent_default_model)

    def models(self, context: CurrentUserContext) -> list[PlatformDefaultModelOption]:
        """The platform pool: every live connection with a key, whoever it is open to, OpenRouter's
        catalogue unless it can't be read, then the others' stored models."""
        self.authority.require_platform_admin(context.user)
        return self._options(with_catalogue=True, catalogue_required=False)

    def update(self, data: PlatformDefaultModelUpdate, context: CurrentUserContext) -> PlatformDefaultModelRead:
        """Refused with 503 for an OpenRouter model while the catalogue can't be read, 422 for a model
        outside the pool, and 409 when, under the locks, the model is gone or an Organization would be
        stranded."""
        self.authority.require_platform_admin(context.user)
        on_openrouter = connection_slug(data.model) == OPENROUTER_SLUG
        options = self._options(with_catalogue=on_openrouter, catalogue_required=on_openrouter)
        option = next((option for option in options if option.value == data.model), None)
        if option is None:
            raise HTTPException(422, NOT_LISTED)

        def in_transaction(session: Session) -> None:
            try:
                stranded = self.llm_provider_access.require_platform_default(session, data.model)
            except UnknownConnection, ModelNotStored:
                raise HTTPException(
                    409, NO_LONGER_STORED.format(model=data.model, connection=option.connection)
                ) from None
            if stranded:
                raise HTTPException(409, _stranded(option.connection, stranded))

        result, ids = self.repository.set_model(
            data.model,
            self.config.agent_default_model,
            context.user.id,
            context.user.full_name or context.user.email,
            in_transaction,
        )
        self.dispatcher.enqueue_immediate(ids)
        return result

    def _options(self, *, with_catalogue: bool, catalogue_required: bool) -> list[PlatformDefaultModelOption]:
        options: list[PlatformDefaultModelOption] = []
        for connection, models in self.llm_provider_access.live_models():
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
