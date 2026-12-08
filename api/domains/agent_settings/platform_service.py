from dataclasses import dataclass

from fastapi import HTTPException
from injector import inject, singleton
from sqlmodel import Session

from api.core.config import Config
from api.domains.agent_settings.lookup import AgentSettingsLookupService
from api.domains.agent_settings.models import (
    PlatformDefaultModelRead,
    PlatformIdleAutostopRead,
    PlatformIdleAutostopUpdate,
)
from api.domains.agent_settings.platform_models import PlatformDefaultModelUpdate
from api.domains.agent_settings.platform_repository import (
    PlatformAgentSettingsRepository,
    PlatformIdleAutostopRepository,
)
from api.domains.auth.models import CurrentUserContext
from api.domains.events import EventDeliveryDispatcher
from api.domains.llm_providers.access import ModelNotStored, UnknownConnection, connection_slug
from api.domains.llm_providers.lookup import LlmProviderAccessLookup
from api.domains.llm_providers.models import OPENROUTER_SLUG
from api.domains.llm_providers.platform_pool import PlatformModelOption, PlatformModelPool
from api.domains.platform_admin.service import PlatformAdminService

_GATEWAY_PREFIX = "litellm/"
NOT_LISTED = "Choose one of the listed models."
NO_LONGER_STORED = "{model} is no longer one of {connection}'s models. Nothing was saved."


@inject
@singleton
@dataclass
class PlatformDefaultModelService:
    """The model Agents of Organizations without their own default run on."""

    repository: PlatformAgentSettingsRepository
    authority: PlatformAdminService
    pool: PlatformModelPool
    llm_provider_access: LlmProviderAccessLookup
    config: Config
    dispatcher: EventDeliveryDispatcher

    def read(self, context: CurrentUserContext) -> PlatformDefaultModelRead:
        self.authority.require_platform_admin(context.user)
        return self.repository.read(self.config.agent_default_model)

    def models(self, context: CurrentUserContext) -> list[PlatformModelOption]:
        """The platform pool: every live connection with a key, whoever it is open to, OpenRouter's
        catalogue unless it can't be read, then the others' stored models."""
        self.authority.require_platform_admin(context.user)
        return self._options(with_catalogue=True, catalogue_required=False)

    def update(self, data: PlatformDefaultModelUpdate, context: CurrentUserContext) -> PlatformDefaultModelRead:
        """Refused with 503 for an OpenRouter model while the catalogue can't be read, 422 for a model
        outside the pool, and 409 when, under the locks, the model is gone."""
        self.authority.require_platform_admin(context.user)
        on_openrouter = connection_slug(data.model) == OPENROUTER_SLUG
        options = self._options(with_catalogue=on_openrouter, catalogue_required=on_openrouter)
        option = next((option for option in options if option.value == data.model), None)
        if option is None:
            raise HTTPException(422, NOT_LISTED)

        def in_transaction(session: Session) -> None:
            try:
                self.llm_provider_access.require_platform_default(session, data.model)
            except UnknownConnection, ModelNotStored:
                raise HTTPException(
                    409, NO_LONGER_STORED.format(model=data.model, connection=option.connection)
                ) from None

        result, ids = self.repository.set_model(
            data.model,
            self.config.agent_default_model,
            context.user.id,
            context.user.full_name or context.user.email,
            in_transaction,
        )
        self.dispatcher.enqueue_immediate(ids)
        return result

    def _options(self, *, with_catalogue: bool, catalogue_required: bool) -> list[PlatformModelOption]:
        return self.pool.options(
            with_catalogue=with_catalogue,
            catalogue_required=catalogue_required,
            gateway_prefix=_GATEWAY_PREFIX,
            sort_catalogue=True,
        )


@inject
@singleton
@dataclass
class PlatformIdleAutostopService:
    """Idle autostop for every Organization. A change is applied by the next sweep; nothing is
    stopped here, and an Organization's own choices are kept and held beneath it when read."""

    repository: PlatformIdleAutostopRepository
    lookup: AgentSettingsLookupService
    authority: PlatformAdminService
    dispatcher: EventDeliveryDispatcher

    def read(self, context: CurrentUserContext) -> PlatformIdleAutostopRead:
        self.authority.require_platform_admin(context.user)
        return self.lookup.platform_idle_autostop()

    def update(self, data: PlatformIdleAutostopUpdate, context: CurrentUserContext) -> PlatformIdleAutostopRead:
        self.authority.require_platform_admin(context.user)
        result, ids = self.repository.save(
            data.enabled,
            data.max_idle_days,
            self.lookup.configured_idle_autostop(),
            context.user.id,
            context.user.full_name or context.user.email,
        )
        self.dispatcher.enqueue_immediate(ids)
        return result
