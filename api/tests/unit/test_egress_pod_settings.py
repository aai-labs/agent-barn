import base64
from urllib.parse import urlsplit

import pytest
from hamcrest import assert_that, contains_exactly, equal_to, has_entries, has_items

from api.core.config import Config
from api.domains.egress.authority import TOKEN_PREFIX, _token
from api.domains.egress.pod_settings import PROXY_ENVIRONMENT_NAMES, proxy_environment

TOKEN = TOKEN_PREFIX + "a-B_9"
PLATFORM_URLS = {
    "agent_litellm_base_url": "http://litellm.test:4000",
    "agent_firecrawl_base_url": "http://firecrawl.test:3002",
    "ingest_base_url": "http://ingest.test:8001/ingest/v1",
    "artifact_runtime_base_url": "http://artifacts.test:8000/api/v1",
    "workflow_runtime_base_url": "http://workflows.test:8000/workflow-runtime/v1",
    "communications_base_url": "http://communications.test:8002/communications/v1",
    "credential_gateway_base_url": "http://gateway.test:8003/gateway/v1",
    "memory_base_url": "http://memory.test:8003/memory/v1",
}


def _environment(**settings: str) -> dict[str, str]:
    return proxy_environment(Config.model_construct(None, **{**PLATFORM_URLS, **settings}), TOKEN)


def test_sends_web_traffic_to_the_proxy_with_the_agents_token():
    url = f"http://agent:{TOKEN}@proxy.test:3128"

    environment = _environment(egress_proxy_url="http://proxy.test:3128")

    assert_that(
        environment,
        has_entries(HTTP_PROXY=url, http_proxy=url, HTTPS_PROXY=url, https_proxy=url, NODE_USE_ENV_PROXY="1"),
    )


def test_the_listed_names_are_the_ones_that_are_set():
    assert_that(set(_environment()), equal_to(set(PROXY_ENVIRONMENT_NAMES)))


def test_the_proxy_reads_the_token_a_client_takes_from_the_url():
    proxy = urlsplit(_environment()["HTTPS_PROXY"])
    credentials = base64.b64encode(f"{proxy.username}:{proxy.password}".encode()).decode()

    assert_that(_token(f"Basic {credentials}"), equal_to(TOKEN))


def test_the_pods_own_services_stay_direct():
    assert_that(_environment()["NO_PROXY"].split(","), has_items("localhost", "127.0.0.1", "::1"))


@pytest.mark.parametrize("setting", PLATFORM_URLS)
def test_every_platform_service_stays_direct(setting):
    assert_that(_environment()["NO_PROXY"].split(","), has_items(urlsplit(PLATFORM_URLS[setting]).hostname))


def test_a_shared_host_is_listed_once_and_an_unset_address_is_left_out():
    shared = dict.fromkeys(PLATFORM_URLS, "http://host.docker.internal:8000")

    environment = _environment(**{**shared, "agent_firecrawl_base_url": ""})

    assert_that(
        environment["NO_PROXY"].split(","), contains_exactly("localhost", "127.0.0.1", "::1", "host.docker.internal")
    )
    assert_that(environment["no_proxy"], equal_to(environment["NO_PROXY"]))
