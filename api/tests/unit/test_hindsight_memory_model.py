import asyncio
import runpy
from pathlib import Path

import httpx
import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "helm/hindsight/files/memory_model.py"
SETTINGS_URL = "http://agentbarn-memory-runtime/memory/runtime/v1/model"
ORGANIZATION_KEY = "sk-organization-memory-key"
BANK = "organization-bank"
UNAVAILABLE = "Organization memory processing settings unavailable"


@pytest.fixture(scope="session", autouse=True)
def setup_test_database():
    yield


class _Client:
    def __init__(self, payload: dict):
        self.payload = payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, params=None, headers=None):
        return httpx.Response(200, json=self.payload, request=httpx.Request("GET", url))


def _resolve(monkeypatch, model: str):
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: _Client({"model": model, "api_key": ORGANIZATION_KEY}))
    selection = runpy.run_path(str(SCRIPT))["ModelSelection"](SETTINGS_URL, "settings-key")
    return asyncio.run(selection.resolve("openrouter/fallback/model", None, BANK))


@pytest.mark.parametrize("model", ["anthropic/claude-haiku-4-5", "openrouter/openai/gpt-4.1-mini"])
def test_a_connection_model_resolves_with_the_organization_key(monkeypatch, model):
    assert _resolve(monkeypatch, model) == (model, ORGANIZATION_KEY)


@pytest.mark.parametrize("model", ["Anthropic/x", "/x", "x"])
def test_a_model_without_a_connection_slug_is_refused_for_a_bank(monkeypatch, model):
    with pytest.raises(RuntimeError, match=UNAVAILABLE):
        _resolve(monkeypatch, model)
