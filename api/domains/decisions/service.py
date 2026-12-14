"""Decisions: typed questions that platform features ask a decision model.

A feature asks about an Agent through `DecisionService.decide`, and about anything else through
`DecisionService.decide_with_key`, with the question types from
`api.infrastructure.litellm.decisions` and gets typed answers back. Which model answers
is a setting, not code: Platform Administrators choose it from OpenRouter's decision models
and the stored models LiteLLM's map says serve decisions, and `DECISION_DEFAULT_MODEL` answers
until they do.

The state goes to the model provider exactly as given; what it contains is the caller's choice.
"""

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException
from injector import inject, singleton
from sqlmodel import Session

from api.core.config import Config
from api.domains.agents.key_models import AgentKeyModelService
from api.domains.agents.llm_budget import AgentLlmBudgetService
from api.domains.auth.models import CurrentUserContext
from api.domains.decisions.models import PlatformDecisionSettingsRead, PlatformDecisionSettingsUpdate
from api.domains.decisions.repository import PlatformDecisionRepository
from api.domains.events import EventDeliveryDispatcher
from api.domains.llm_providers.access import (
    ModelNotStored,
    ProviderNotOpen,
    UnknownConnection,
    connection_model_id,
    connection_slug,
)
from api.domains.llm_providers.lookup import LlmProviderAccessLookup
from api.domains.llm_providers.models import (
    MODEL_ID_PATTERN,
    OPENROUTER_SLUG,
    LlmProviderConnection,
    LlmProviderModel,
)
from api.domains.llm_providers.platform_pool import PlatformModelOption, PlatformModelPool
from api.domains.platform_admin.service import PlatformAdminService
from api.infrastructure.litellm.client import LiteLLMModelPrice, litellm_price_key
from api.infrastructure.litellm.decisions import (
    DEFAULT_TIMEOUT_SECONDS,
    DecisionError,
    DecisionFailure,
    DecisionResult,
    LiteLLMDecisionClient,
    Question,
)
from api.infrastructure.openrouter.client import OpenRouterClient, OpenRouterError

logger = logging.getLogger(__name__)

NOT_LISTED = "Choose one of the available decision models."
NO_LONGER_OFFERED = "{model} is no longer offered by {connection}. Nothing was saved."


def _savable_id(model: dict) -> bool:
    return re.fullmatch(MODEL_ID_PATTERN, model["id"]) is not None


def _stored_supports_decisions(
    connection: LlmProviderConnection, model: LlmProviderModel, prices: Mapping[str, LiteLLMModelPrice]
) -> bool:
    key = model.litellm_price_key or litellm_price_key(connection.provider_type, model.model_id)
    price = prices.get(key) if key else None
    return price is not None and price.supports_decisions


@inject
@singleton
@dataclass
class DecisionService:
    """Asks decision models on behalf of platform features.

    `decide` bills the Agent's own LiteLLM key, as Playbook Extraction does, so the call
    lands in the Agent's spend and counts against its limits. `decide_with_key` bills
    the LiteLLM key the caller passes.
    """

    repository: PlatformDecisionRepository
    authority: PlatformAdminService
    agent_keys: AgentLlmBudgetService
    key_models: AgentKeyModelService
    pool: PlatformModelPool
    llm_provider_access: LlmProviderAccessLookup
    catalog: OpenRouterClient
    client: LiteLLMDecisionClient
    config: Config
    dispatcher: EventDeliveryDispatcher

    def decide(
        self,
        agent_id: UUID,
        state: str | Mapping[str, object] | Sequence[object],
        questions: Mapping[str, Question],
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> DecisionResult:
        """Ask every question about `state` of the Platform's decision model, billed to the Agent.

        `timeout_seconds` bounds each request to the model; a caller on a busy request path
        passes a short one. Failures raise DecisionError and never carry request content.
        """
        slug = self.current_model()
        if not self.config.litellm_base_url:
            raise DecisionError(DecisionFailure.UNAVAILABLE)
        api_key = self.agent_keys.agent_key(agent_id)
        if api_key is None:
            raise DecisionError(DecisionFailure.KEY_OR_MODEL_REJECTED)
        try:
            return self.client.decide(api_key, slug, state, questions, timeout_seconds=timeout_seconds)
        except DecisionError as rejection:
            if rejection.failure != DecisionFailure.KEY_OR_MODEL_REJECTED or not self._key_models_changed(agent_id):
                raise
        return self.client.decide(api_key, slug, state, questions, timeout_seconds=timeout_seconds)

    def decide_with_key(
        self,
        api_key: str,
        state: str | Mapping[str, object] | Sequence[object],
        questions: Mapping[str, Question],
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> DecisionResult:
        if not self.config.litellm_base_url:
            raise DecisionError(DecisionFailure.UNAVAILABLE)
        return self.client.decide(api_key, self.current_model(), state, questions, timeout_seconds=timeout_seconds)

    def _key_models_changed(self, agent_id: UUID) -> bool:
        try:
            return self.key_models.sync_by_id(agent_id)
        except Exception:
            logger.exception("Could not set the key models of agent %s after a rejected decision", agent_id)
            return False

    def current_model(self) -> str:
        """The Platform's chosen slug, or the deployment default before one is chosen."""
        return self.repository.read(self.config.decision_default_model).model

    def read_settings(self, context: CurrentUserContext) -> PlatformDecisionSettingsRead:
        """The model that answers, and whether it can: its connection is live with a key and platform
        features on, and OpenRouter's decision list offers it or, off OpenRouter, the connection stores
        it. While OpenRouter's list can't be read, an OpenRouter model counts as offered."""
        self.authority.require_platform_admin(context.user)
        return self._with_availability(self.repository.read(self.config.decision_default_model))

    def models(self, context: CurrentUserContext) -> list[PlatformModelOption]:
        """OpenRouter's decision models unless its list can't be read, then the stored models LiteLLM's
        map says serve decisions, unless it can't be read, among the live connections with a key and
        platform features on."""
        self.authority.require_platform_admin(context.user)
        return self._options(with_catalogue=True, catalogue_required=False, price_map_required=False)

    def update_settings(
        self, data: PlatformDecisionSettingsUpdate, context: CurrentUserContext
    ) -> PlatformDecisionSettingsRead:
        """Refused with 503 while the list an OpenRouter model needs, or the map a stored model needs,
        can't be read, 422 for a model not listed, and 409 when, under the connection's lock, it is no
        longer offered or its connection's platform features are off."""
        self.authority.require_platform_admin(context.user)
        on_openrouter = connection_slug(data.model) == OPENROUTER_SLUG
        options = self._options(
            with_catalogue=on_openrouter, catalogue_required=on_openrouter, price_map_required=not on_openrouter
        )
        option = next((option for option in options if option.value == data.model), None)
        if option is None:
            raise HTTPException(422, NOT_LISTED)

        def prepare(session: Session, _previous: str) -> None:
            try:
                self.llm_provider_access.require_platform_model(session, data.model)
            except UnknownConnection, ModelNotStored, ProviderNotOpen:
                raise HTTPException(
                    409, NO_LONGER_OFFERED.format(model=data.model, connection=option.connection)
                ) from None

        result, ids = self.repository.set_model(
            data.model,
            self.config.decision_default_model,
            context.user.id,
            context.user.full_name or context.user.email,
            prepare,
        )
        self.dispatcher.enqueue_immediate(ids)
        return self._with_availability(result)

    def _options(
        self, *, with_catalogue: bool, catalogue_required: bool, price_map_required: bool
    ) -> list[PlatformModelOption]:
        return self.pool.options(
            with_catalogue=with_catalogue,
            catalogue_required=catalogue_required,
            platform_features_only=True,
            catalogue=self.catalog.list_decision_models,
            catalogue_filter=_savable_id,
            stored_filter=_stored_supports_decisions,
            price_map_required=price_map_required,
        )

    def _with_availability(self, settings: PlatformDecisionSettingsRead) -> PlatformDecisionSettingsRead:
        slug = connection_slug(settings.model)
        model_id = connection_model_id(settings.model)
        available = any(
            connection.platform_features
            and (
                self._openrouter_lists(model_id)
                if slug == OPENROUTER_SLUG
                else any(model.model_id == model_id for model in models)
            )
            for connection, models in self.llm_provider_access.live_models()
            if connection.slug == slug
        )
        return settings.model_copy(update={"available": available})

    def _openrouter_lists(self, model_id: str) -> bool:
        try:
            return any(model["id"] == model_id for model in self.catalog.list_decision_models())
        except OpenRouterError:
            return True
