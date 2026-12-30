from unittest.mock import MagicMock, patch

import httpx
import pytest

from api.core.config import get_config
from api.domains.agents.service import (
    AgentService,
    filter_models_by_allowlist,
    is_model_allowed,
)
from api.domains.llm_providers.models import OPENROUTER_SLUG, LlmProviderConnection, ProviderType
from api.infrastructure.openrouter.client import (
    CreditsStatus,
    OpenRouterClient,
    OpenRouterCredits,
    OpenRouterError,
    clear_models_cache,
)


@pytest.fixture(autouse=True)
def _clear_cache():
    clear_models_cache()
    yield
    clear_models_cache()


HTTPX_GET = "api.infrastructure.openrouter.client.httpx.get"


def _mock_get(payload: dict) -> MagicMock:
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    mock = MagicMock(return_value=resp)
    return mock


def _client() -> OpenRouterClient:
    return OpenRouterClient(config=get_config())


def test_list_models_maps_fields_and_skips_idless_entries():
    payload = {
        "data": [
            {
                "id": "qwen/qwen3.6-plus",
                "name": "Qwen3.6 Plus",
                "context_length": 32000,
                "pricing": {"prompt": "0.1"},
            },
            {"name": "no id here"},
        ]
    }
    with patch("api.infrastructure.openrouter.client.httpx.get", _mock_get(payload)):
        models = _client().list_models()

    assert models == [
        {
            "id": "qwen/qwen3.6-plus",
            "name": "Qwen3.6 Plus",
            "context_length": 32000,
            "pricing": {"prompt": "0.1"},
        }
    ]


def test_list_models_caches_across_calls():
    payload = {"data": [{"id": "qwen/qwen3.6-plus", "name": "Qwen"}]}
    mock = _mock_get(payload)
    with patch("api.infrastructure.openrouter.client.httpx.get", mock):
        client = _client()
        client.list_models()
        client.list_models()

    assert mock.call_count == 1


def test_the_catalogue_is_fetched_without_a_key():
    mock = _mock_get({"data": []})
    with patch.object(get_config(), "openrouter_api_key", "sk-config"), patch(HTTPX_GET, mock):
        _client().list_models()

    assert "Authorization" not in mock.call_args.kwargs.get("headers", {})


def test_the_decision_list_asks_openrouter_for_decision_models_only():
    payload = {"data": [{"id": "typesafe/jev-1.14", "name": "TypeSafe: Jev 1.14"}]}
    mock = _mock_get(payload)
    with patch(HTTPX_GET, mock):
        models = _client().list_decision_models()

    assert mock.call_args.args == (f"{get_config().openrouter_base_url}/models",)
    assert mock.call_args.kwargs["params"] == {"output_modalities": "decisions"}
    assert models == [
        {"id": "typesafe/jev-1.14", "name": "TypeSafe: Jev 1.14", "context_length": None, "pricing": None}
    ]


def test_the_decision_list_is_cached_apart_from_the_catalogue():
    mock = _mock_get({"data": [{"id": "typesafe/jev-1.14"}]})
    with patch(HTTPX_GET, mock):
        client = _client()
        client.list_models()
        client.list_decision_models()
        client.list_decision_models()

    assert mock.call_count == 2
    assert [call.kwargs.get("params") for call in mock.call_args_list] == [None, {"output_modalities": "decisions"}]


def test_list_models_falls_back_to_id_when_name_missing():
    payload = {"data": [{"id": "qwen/qwen3.6-plus"}]}
    with patch("api.infrastructure.openrouter.client.httpx.get", _mock_get(payload)):
        models = _client().list_models()

    assert models[0]["name"] == "qwen/qwen3.6-plus"


_CATALOG = [
    {"id": "qwen/qwen3.6-plus"},
    {"id": "openai/gpt-5-mini"},
    {"id": "openai/gpt-5"},
    {"id": "anthropic/claude-opus"},
]


def test_allowlist_empty_blocks_everything():
    assert filter_models_by_allowlist(_CATALOG, []) == []


def test_allowlist_glob_vendor_prefix():
    result = filter_models_by_allowlist(_CATALOG, ["openrouter/openai/*"])
    assert [m["id"] for m in result] == ["openai/gpt-5-mini", "openai/gpt-5"]


def test_allowlist_multiple_patterns_and_exact():
    result = filter_models_by_allowlist(_CATALOG, ["openrouter/qwen/qwen3.6-plus", "openrouter/anthropic/*"])
    assert [m["id"] for m in result] == [
        "qwen/qwen3.6-plus",
        "anthropic/claude-opus",
    ]


def test_allowlist_is_case_insensitive():
    result = filter_models_by_allowlist(_CATALOG, ["OPENROUTER/OPENAI/GPT-5*"])
    assert [m["id"] for m in result] == ["openai/gpt-5-mini", "openai/gpt-5"]


def test_allowlist_entries_of_other_connections_keep_no_openrouter_model():
    assert filter_models_by_allowlist(_CATALOG, ["openai/*", "anthropic/claude-opus"]) == []


def test_is_model_allowed_strips_gateway_prefix_and_matches_glob():
    assert is_model_allowed("litellm/openrouter/openai/gpt-5-mini", ["openrouter/openai/*"])
    assert not is_model_allowed("litellm/openrouter/anthropic/claude", ["openrouter/openai/*"])


def test_is_model_allowed_empty_allowlist_blocks_everything():
    assert not is_model_allowed("litellm/openrouter/anything/at-all", [])


def test_is_model_allowed_handles_a_pool_name_without_the_gateway_prefix():
    assert is_model_allowed("openrouter/openai/gpt-5-mini", ["openrouter/openai/*"])
    assert not is_model_allowed("openrouter/openai/gpt-5-mini", ["openrouter/qwen/*"])


def test_is_model_allowed_matches_a_model_of_another_connection_by_its_entry():
    assert is_model_allowed("litellm/anthropic/claude-sonnet-4-5", ["anthropic/claude-sonnet-4-5"])
    assert not is_model_allowed("litellm/anthropic/claude-sonnet-4-5", ["openrouter/*"])
    assert not is_model_allowed("litellm/openrouter/anthropic/claude-sonnet-4-5", ["anthropic/claude-sonnet-4-5"])


def _service(openrouter, allowlist=None, default_model=""):
    if allowlist is None:
        allowlist = [
            "openrouter/qwen/*",
            "openrouter/openai/*",
            "openrouter/anthropic/*",
        ]  # pass everything in tests unless blocked
    config = MagicMock()
    config.agent_default_model = default_model

    org_lookup = MagicMock()
    org_lookup.get_allowed_models.return_value = allowlist

    # The picker's default now comes from the Organization's Agent Settings, which
    # fall back to AGENT_DEFAULT_MODEL. These tests are about how the resolved
    # default is surfaced, so they stub the resolution and keep their assertions.
    agent_settings_lookup = MagicMock()
    agent_settings_lookup.resolve_default_model.return_value = default_model

    llm_provider_access = MagicMock()
    llm_provider_access.open_models.return_value = [
        (LlmProviderConnection(slug=OPENROUTER_SLUG, name="OpenRouter", provider_type=ProviderType.OPENROUTER), [])
    ]

    return AgentService(
        repository=MagicMock(),
        connection_repository=MagicMock(),
        conversation_repository=MagicMock(),
        activity_repository=MagicMock(),
        checks=MagicMock(),
        egress=MagicMock(),
        plugins=MagicMock(),
        agentbarn_telegram_secrets=MagicMock(),
        override_repository=MagicMock(),
        authorization=MagicMock(),
        template_repository=MagicMock(),
        skill_repository=MagicMock(),
        k8s=MagicMock(),
        litellm=MagicMock(),
        openrouter=openrouter,
        config=config,
        shared_credential_repository=MagicMock(),
        event_delivery_dispatcher=MagicMock(),
        organization_lookup=org_lookup,
        trial_settings=MagicMock(),
        organization_settings=MagicMock(),
        agent_settings_lookup=agent_settings_lookup,
        credential_gateway=MagicMock(),
        integrations=MagicMock(),
        custom_api=MagicMock(),
        mcp_servers=MagicMock(),
        agent_budgets=MagicMock(),
        restore_points=MagicMock(),
        selection=MagicMock(),
        agent_sizes=MagicMock(),
        agent_storage_sizes=MagicMock(),
        artifact_buckets=MagicMock(),
        usage=MagicMock(),
        llm_provider_access=llm_provider_access,
        model_images=MagicMock(),
        key_models=MagicMock(),
    )


def test_service_maps_catalog_to_litellm_openrouter_picker_options():
    openrouter = MagicMock()
    openrouter.list_models.return_value = [
        {
            "id": "qwen/qwen3.6-plus",
            "name": "Qwen3.6 Plus",
            "context_length": 32000,
            "pricing": {"prompt": "0.1"},
        }
    ]
    service = _service(openrouter, allowlist=["openrouter/qwen/*"])
    service._org_id = MagicMock()

    options = service.list_models(MagicMock())

    assert options == [
        {
            "value": "litellm/openrouter/qwen/qwen3.6-plus",
            "label": "Qwen3.6 Plus",
            "contextLength": 32000,
            "pricing": {"prompt": "0.1"},
            "connection": "OpenRouter",
            "isDefault": False,
        }
    ]


def test_service_flags_and_surfaces_configured_default_first():
    openrouter = MagicMock()
    openrouter.list_models.return_value = [
        {"id": "qwen/qwen3.6-plus", "name": "Qwen"},
        {"id": "openai/gpt-5-mini", "name": "GPT-5 mini"},
    ]
    service = _service(
        openrouter,
        allowlist=["openrouter/qwen/*", "openrouter/openai/*"],
        default_model="litellm/openrouter/openai/gpt-5-mini",
    )
    service._org_id = MagicMock()

    options = service.list_models(MagicMock())

    assert options[0]["value"] == "litellm/openrouter/openai/gpt-5-mini"
    assert options[0]["isDefault"] is True
    assert [o["isDefault"] for o in options] == [True, False]


def test_service_injects_default_when_absent_from_catalog():
    openrouter = MagicMock()
    openrouter.list_models.return_value = [{"id": "qwen/qwen3.6-plus", "name": "Qwen"}]
    service = _service(
        openrouter,
        allowlist=["openrouter/qwen/*"],
        default_model="litellm/openrouter/openai/gpt-5-mini",
    )
    service._org_id = MagicMock()

    options = service.list_models(MagicMock())

    assert options[0] == {
        "value": "litellm/openrouter/openai/gpt-5-mini",
        "label": "openai/gpt-5-mini",
        "contextLength": None,
        "pricing": None,
        "connection": "OpenRouter",
        "isDefault": True,
    }
    assert {o["value"] for o in options} == {
        "litellm/openrouter/openai/gpt-5-mini",
        "litellm/openrouter/qwen/qwen3.6-plus",
    }


def _credits(payload: dict, key: str = "sk-test") -> OpenRouterCredits:
    with patch(HTTPX_GET, _mock_get(payload)):
        return _client().get_credits(key)


def test_credits_report_the_limit_and_what_is_left():
    credits = _credits({"data": {"limit": 500, "limit_remaining": 32.85}})

    assert credits.status is CreditsStatus.OK
    assert credits.remaining == 32.85
    assert credits.limit == 500.0


def test_an_explicit_null_remaining_means_the_key_has_no_limit():
    credits = _credits({"data": {"limit": None, "limit_remaining": None}})

    assert credits.status is CreditsStatus.NO_LIMIT
    assert credits.remaining is None


def test_an_absent_remaining_is_unavailable_not_no_limit():
    """A missing field is not OpenRouter saying "no limit" — it is no answer.

    Treating them alike caches a healthy-looking state from a malformed response
    and silences the warning that says the balance is unknown.
    """
    credits = _credits({"data": {}})

    assert credits.status is CreditsStatus.UNAVAILABLE


def test_a_non_numeric_remaining_is_unavailable():
    credits = _credits({"data": {"limit_remaining": "lots"}})

    assert credits.status is CreditsStatus.UNAVAILABLE


def test_a_payload_that_is_not_an_object_is_unavailable():
    credits = _credits({"data": []})

    assert credits.status is CreditsStatus.UNAVAILABLE


def test_an_unusable_limit_still_leaves_the_remaining_balance_usable():
    """The limit only enriches the display; losing it must not lose the balance."""
    credits = _credits({"data": {"limit": "unlimited", "limit_remaining": 12.5}})

    assert credits.status is CreditsStatus.OK
    assert credits.remaining == 12.5
    assert credits.limit is None


def test_without_a_key_the_balance_is_unavailable_and_nothing_is_polled():
    credits = _credits({"data": {"limit_remaining": 5.0}}, key="")

    assert credits.status is CreditsStatus.UNAVAILABLE


def test_credits_are_read_with_the_key_passed_in_not_the_configured_one():
    mock = _mock_get({"data": {"limit_remaining": 5.0}})
    with patch.object(get_config(), "openrouter_api_key", "sk-config"), patch(HTTPX_GET, mock):
        _client().get_credits("sk-passed")

    assert mock.call_args.kwargs["headers"] == {"Authorization": "Bearer sk-passed"}


def test_a_cached_balance_is_never_served_for_a_different_key():
    mock = _mock_get({"data": {"limit_remaining": 5.0}})
    with patch(HTTPX_GET, mock):
        client = _client()
        client.get_credits("sk-one")
        client.get_credits("sk-one")
        client.get_credits("sk-two")

    assert mock.call_count == 2


def test_a_generation_is_looked_up_with_the_key_passed_in_not_the_configured_one():
    mock = _mock_get({"data": {"total_cost": 0.1}})
    with patch.object(get_config(), "openrouter_api_key", "sk-config"), patch(HTTPX_GET, mock):
        generation = _client().get_generation("gen-1", "sk-passed")

    assert generation == {"total_cost": 0.1}
    assert mock.call_args.kwargs["headers"] == {"Authorization": "Bearer sk-passed"}


def test_a_generation_lookup_without_a_key_sends_no_authorization():
    mock = _mock_get({"data": {"total_cost": 0.1}})
    with patch.object(get_config(), "openrouter_api_key", "sk-config"), patch(HTTPX_GET, mock):
        _client().get_generation("gen-1", "")

    assert mock.call_args.kwargs["headers"] == {}


CANDIDATE_KEY = "sk-or-v1-candidate"


def _status(status_code: int, payload: object = None) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    return MagicMock(return_value=resp)


def test_a_key_openrouter_accepts_checks_out_with_that_key():
    mock = _status(200, {"data": {"limit_remaining": None}})
    with patch.object(get_config(), "openrouter_api_key", "sk-config"), patch(HTTPX_GET, mock):
        accepted = _client().check_key(CANDIDATE_KEY)

    assert accepted is True
    assert mock.call_args.args[0] == "https://openrouter.ai/api/v1/key"
    assert mock.call_args.kwargs["headers"] == {"Authorization": f"Bearer {CANDIDATE_KEY}"}


@pytest.mark.parametrize("status_code", [401, 403])
def test_a_key_openrouter_refuses_does_not_check_out(status_code):
    with patch(HTTPX_GET, _status(status_code, {"error": {"message": "User not found.", "code": 401}})):
        assert _client().check_key(CANDIDATE_KEY) is False


@pytest.mark.parametrize("status_code,payload", [(500, None), (429, None), (200, {"error": "no data"})])
def test_an_answer_that_settles_nothing_raises_without_the_key(status_code, payload):
    with patch(HTTPX_GET, _status(status_code, payload)), pytest.raises(OpenRouterError) as raised:
        _client().check_key(CANDIDATE_KEY)

    assert CANDIDATE_KEY not in str(raised.value)


def test_an_unreachable_openrouter_raises_without_the_key():
    failure = httpx.ConnectError(f"connection failed for {CANDIDATE_KEY}")
    with patch(HTTPX_GET, MagicMock(side_effect=failure)), pytest.raises(OpenRouterError) as raised:
        _client().check_key(CANDIDATE_KEY)

    assert CANDIDATE_KEY not in str(raised.value)
    assert raised.value.__cause__ is None


def test_list_models_keeps_what_a_model_takes_and_gives():
    architecture = {"modality": "text+image->text", "input_modalities": ["text", "image"]}
    payload = {
        "data": [
            {"id": "openai/gpt-4o", "architecture": {**architecture, "output_modalities": ["text"]}},
            {"id": "old/model", "architecture": {}},
        ]
    }
    with patch(HTTPX_GET, _mock_get(payload)):
        [described, bare] = _client().list_models()

    assert (described["input_modalities"], described["output_modalities"]) == (["text", "image"], ["text"])
    assert (bare["input_modalities"], bare["output_modalities"]) == ([], [])


_IMAGE_MODEL = {"id": "openai/gpt-4o", "architecture": {"input_modalities": ["text", "image"]}}


@pytest.mark.parametrize("payload", [["not an object"], {}, {"data": None}, {"data": {"id": "openai/gpt-4o"}}])
def test_a_catalogue_in_an_unexpected_shape_raises(payload):
    with patch(HTTPX_GET, _mock_get(payload)), pytest.raises(OpenRouterError):
        _client().list_models()


def test_a_catalogue_that_is_not_json_raises():
    page = httpx.Response(200, text="<html></html>", request=httpx.Request("GET", "https://openrouter.ai"))
    with patch(HTTPX_GET, MagicMock(return_value=page)), pytest.raises(OpenRouterError):
        _client().list_models()


@pytest.mark.parametrize("architecture", [None, {"input_modalities": None, "output_modalities": None}])
def test_a_model_that_says_nothing_of_its_modalities_leaves_the_rest_readable(architecture):
    payload = {"data": [None, {"id": "odd/model", "architecture": architecture}, _IMAGE_MODEL]}
    with patch(HTTPX_GET, _mock_get(payload)):
        [odd, described] = _client().list_models()

    assert (odd["input_modalities"], odd["output_modalities"]) == ([], [])
    assert described["input_modalities"] == ["text", "image"]


@pytest.fixture
def clock():
    with patch("api.infrastructure.openrouter.client.time") as time:
        time.monotonic.return_value = 1000.0
        yield time.monotonic


def test_a_failed_fetch_is_not_repeated_for_a_minute(clock):
    failing = MagicMock(side_effect=httpx.ReadTimeout("slow"))
    with patch(HTTPX_GET, failing):
        for _ in range(3):
            with pytest.raises(OpenRouterError):
                _client().list_models()
    assert failing.call_count == 1

    clock.return_value += 60
    with patch(HTTPX_GET, _mock_get({"data": [_IMAGE_MODEL]})):
        assert [model["id"] for model in _client().list_models()] == ["openai/gpt-4o"]


def test_the_last_good_catalogue_is_served_while_a_refresh_fails(clock):
    with patch(HTTPX_GET, _mock_get({"data": [_IMAGE_MODEL]})):
        good = _client().list_models()
    clock.return_value += get_config().openrouter_models_cache_ttl_seconds

    failing = MagicMock(side_effect=httpx.ReadTimeout("slow"))
    with patch(HTTPX_GET, failing):
        assert _client().list_models() == good
        assert _client().list_models() == good
    assert failing.call_count == 1

    clock.return_value += 60
    with patch(HTTPX_GET, _mock_get({"data": []})):
        assert _client().list_models() == []
