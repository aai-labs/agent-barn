from urllib.parse import urlsplit

from api.core.config import Config

PROXY_USERNAME = "agent"
LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")
PROXY_ENVIRONMENT_NAMES = (
    "HTTP_PROXY",
    "http_proxy",
    "HTTPS_PROXY",
    "https_proxy",
    "NO_PROXY",
    "no_proxy",
    "NODE_USE_ENV_PROXY",
)


def proxy_environment(config: Config, token: str) -> dict[str, str]:
    """The environment that sends an Agent pod's internet traffic through the egress proxy.

    The pod's own loopback services and the platform services it calls stay direct: they are
    on private addresses, which the proxy refuses.
    """
    proxy = urlsplit(config.egress_proxy_url)
    proxy_url = f"{proxy.scheme}://{PROXY_USERNAME}:{token}@{proxy.netloc}"
    direct = ",".join(dict.fromkeys((*LOOPBACK_HOSTS, *_platform_hosts(config))))
    return {
        "HTTP_PROXY": proxy_url,
        "http_proxy": proxy_url,
        "HTTPS_PROXY": proxy_url,
        "https_proxy": proxy_url,
        "NO_PROXY": direct,
        "no_proxy": direct,
        "NODE_USE_ENV_PROXY": "1",
    }


def _platform_hosts(config: Config) -> list[str]:
    urls = (
        config.agent_litellm_base_url,
        config.agent_firecrawl_base_url,
        config.ingest_base_url,
        config.artifact_runtime_base_url,
        config.workflow_runtime_base_url,
        config.communications_base_url,
        config.credential_gateway_base_url,
        config.memory_base_url,
    )
    return [host for url in urls if (host := urlsplit(url).hostname)]
