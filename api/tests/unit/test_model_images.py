from decimal import Decimal
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from api.domains.llm_providers.model_images import ModelImageLookup
from api.domains.llm_providers.models import LlmProviderConnection, LlmProviderModel, ProviderType
from api.infrastructure.litellm.client import LiteLLMError, LiteLLMModelPrice
from api.infrastructure.openrouter.client import OpenRouterError

_CATALOGUE = [
    {"id": "openai/gpt-4o", "input_modalities": ["text", "image"]},
    {"id": "z-ai/glm-5.2", "input_modalities": ["text"]},
    {"id": "old/model"},
]


def _price(key: str, *, vision: bool) -> LiteLLMModelPrice:
    return LiteLLMModelPrice(
        key=key,
        mode="chat",
        input_cost_per_token=Decimal(1),
        output_cost_per_token=Decimal(1),
        cache_read_input_token_cost=None,
        cache_creation_input_token_cost=None,
        supports_vision=vision,
    )


_PRICES = {
    price.key: price
    for price in (
        _price("claude-opus-4-8", vision=True),
        _price("claude-text", vision=False),
        _price("azure/gpt-4o", vision=True),
    )
}


def _stored(slug: str, provider_type: ProviderType, *models: tuple[str, str | None]):
    connection = LlmProviderConnection(slug=slug, name=slug, provider_type=provider_type)
    return connection, [
        LlmProviderModel.model_construct(model_id=model_id, litellm_price_key=key) for model_id, key in models
    ]


def _lookup(catalogue=None, prices=None) -> ModelImageLookup:
    access, openrouter, litellm = MagicMock(), MagicMock(), MagicMock()
    access.open_models.return_value = [
        _stored("anthropic", ProviderType.ANTHROPIC, ("claude-opus-4-8", None), ("claude-text", None)),
        _stored("my-azure", ProviderType.AZURE, ("prod-deployment", "azure/gpt-4o")),
        _stored("my-custom", ProviderType.CUSTOM, ("claude-opus-4-8", None)),
    ]
    openrouter.list_models.side_effect = catalogue or (lambda: _CATALOGUE)
    litellm.get_model_prices.side_effect = prices or (lambda: _PRICES)
    return ModelImageLookup(llm_provider_access=access, catalog=openrouter, litellm=litellm)


@pytest.mark.parametrize(
    ("model", "accepts"),
    [
        ("litellm/openrouter/openai/gpt-4o", True),
        ("openrouter/openai/gpt-4o", True),
        ("litellm/openrouter/z-ai/glm-5.2", False),
        ("litellm/openrouter/old/model", False),
        ("litellm/openrouter/not/listed", False),
        ("litellm/anthropic/claude-opus-4-8", True),
        ("litellm/anthropic/claude-text", False),
        ("litellm/anthropic/not-stored", False),
        ("litellm/my-azure/prod-deployment", True),
        ("litellm/my-custom/claude-opus-4-8", False),
        ("litellm/no-such-connection/claude-opus-4-8", False),
    ],
)
def test_a_model_accepts_images_when_its_catalogue_says_so(model: str, accepts: bool) -> None:
    assert _lookup().accepts_images(model, uuid4()) is accepts


def test_a_model_gets_no_images_while_its_catalogue_cannot_be_read() -> None:
    lookup = _lookup(catalogue=OpenRouterError("down"), prices=LiteLLMError("down"))

    assert lookup.accepts_images("litellm/openrouter/openai/gpt-4o", uuid4()) is False
    assert lookup.accepts_images("litellm/anthropic/claude-opus-4-8", uuid4()) is False
