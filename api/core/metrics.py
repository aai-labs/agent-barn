"""Prometheus metrics for the API and ingest processes.

The two uvicorn processes (main :8000, ingest :8001) each expose their own
/metrics; prometheus_client registries are per-process, so a metric is only
meaningful on the endpoint of the process that writes it.

Registry layout:
- default REGISTRY: process/platform collectors, TOOL_CALLS,
  BUSINESS_ACTIONS, LISTEN_IN_SHADOW, LISTEN_IN_POSTS and
  ENVIRONMENT_HEALTH_READ_SECONDS.
  Exposed by both apps; the counters are only ever incremented in the ingest
  process, and the read times only observed in the main one.
- PROBE_REGISTRY: gauges refreshed on scrape of the main app only. Kept out
  of the default registry so the ingest endpoint never exports stale zeros
  (e.g. agentbarn_database_up 0) that would trip alerts.
- per-app registries: HTTP metrics from the instrumentator, created fresh in
  setup_http_metrics() so repeated app construction (tests) never collides
  on duplicated timeseries.
"""

import hashlib
import logging
import threading
import time
from collections.abc import Callable

import httpx
from fastapi import FastAPI
from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from prometheus_fastapi_instrumentator import Instrumentator
from sqlmodel import Session, select

from api.core.config import get_config

logger = logging.getLogger(__name__)

CONTENT_TYPE_LATEST = "text/plain; version=0.0.4; charset=utf-8"

PROBE_REGISTRY = CollectorRegistry()

TOOL_CALLS = Counter(
    "agentbarn_tool_calls",
    "Completed tool calls by tool name and outcome",
    ["tool_name", "status"],
)

BUSINESS_ACTIONS = Counter(
    "agentbarn_business_actions",
    "Recorded Business Actions by integration (aai-cli command group or google-<service> for gog), write flag, "
    "and inferred status",
    ["integration", "is_write", "status"],
)

LISTEN_IN_SHADOW = Counter(
    "agentbarn_listen_in_shadow",
    "Listening turns screened in shadow mode, by the screen's answer (speak, silent or none), its reason, and "
    "whether the Agent's own turn posted",
    ["screen", "reason", "posted"],
)

LISTEN_IN_POSTS = Counter(
    "agentbarn_listen_in_posts",
    "Posts listening Agents asked to make, by outcome (posted, posted_after_refusal, refused or refused_again)",
    ["outcome"],
)

ENVIRONMENT_HEALTH_READ_SECONDS = Histogram(
    "agentbarn_environment_health_read_seconds",
    "How long each read behind the environment health page took, failed ones included",
    ["read"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)

DATABASE_UP = Gauge(
    "agentbarn_database_up",
    "1 if the API can run a query against Postgres, 0 otherwise",
    registry=PROBE_REGISTRY,
)

AGENTS_IN_ERROR = Gauge(
    "agentbarn_agents_in_error",
    "Number of agents whose stored status is ERROR",
    registry=PROBE_REGISTRY,
)

OPENROUTER_CREDITS = Gauge(
    "agentbarn_openrouter_credits_remaining",
    "Credits remaining on the OpenRouter API key's credit limit "
    "(limit_remaining, USD); +Inf when the key has no limit set",
    registry=PROBE_REGISTRY,
)

OPENROUTER_SCRAPE_OK = Gauge(
    "agentbarn_openrouter_credits_scrape_ok",
    "1 if the last OpenRouter credits poll succeeded, 0 otherwise",
    registry=PROBE_REGISTRY,
)

_openrouter_lock = threading.Lock()
_openrouter_polled: tuple[float, str] | None = None


def clear_openrouter_credits_cache() -> None:
    global _openrouter_polled
    with _openrouter_lock:
        _openrouter_polled = None


def setup_http_metrics(app: FastAPI) -> CollectorRegistry:
    """Instrument HTTP request metrics into a fresh registry for this app."""
    registry = CollectorRegistry()
    Instrumentator(
        excluded_handlers=["/metrics"],
        registry=registry,
    ).instrument(app)
    return registry


def render_metrics(*registries: CollectorRegistry) -> bytes:
    return b"".join(generate_latest(registry) for registry in registries)


def refresh_database_gauge(engine) -> None:
    try:
        with Session(engine) as session:
            session.exec(select(1))
        DATABASE_UP.set(1)
    except Exception:
        DATABASE_UP.set(0)


def refresh_agents_in_error(count_agents_in_error: Callable[[], int]) -> None:
    try:
        AGENTS_IN_ERROR.set(count_agents_in_error())
    except Exception:
        logger.warning("Failed to refresh agents-in-error gauge", exc_info=True)


def refresh_openrouter_credits(api_key: Callable[[], str]) -> None:
    """Poll the key's remaining credit limit, TTL-cached across scrapes until the key changes.

    Uses GET /key with the ordinary inference key (the account-wide /credits
    endpoint needs a management key, which can also mint/delete keys — too
    much privilege for a metrics probe). limit_remaining is null for a key
    without a credit limit; that maps to +Inf so CreditsLow can never fire
    until an operator sets a limit on the key. On a missing or unreadable key
    or a failed poll, scrape_ok drops to 0 and the credits gauge keeps its last
    value so alerts can distinguish "stale" from "low".
    """
    global _openrouter_polled
    config = get_config()

    try:
        key = api_key()
    except Exception:
        logger.warning("Failed to read the OpenRouter key for the credits probe", exc_info=True)
        OPENROUTER_SCRAPE_OK.set(0)
        return
    if not key:
        OPENROUTER_SCRAPE_OK.set(0)
        return
    fingerprint = hashlib.sha256(key.encode()).hexdigest()

    with _openrouter_lock:
        now = time.monotonic()
        if (
            _openrouter_polled is not None
            and _openrouter_polled[1] == fingerprint
            and now - _openrouter_polled[0] < config.openrouter_credits_cache_ttl_seconds
        ):
            return
        _openrouter_polled = (now, fingerprint)

    try:
        response = httpx.get(
            f"{config.openrouter_base_url.rstrip('/')}/key",
            headers={"Authorization": f"Bearer {key}"},
            timeout=10,
        )
        response.raise_for_status()
        limit_remaining = response.json()["data"]["limit_remaining"]
        OPENROUTER_CREDITS.set(float("inf") if limit_remaining is None else float(limit_remaining))
        OPENROUTER_SCRAPE_OK.set(1)
    except Exception:
        logger.warning("Failed to poll OpenRouter credits", exc_info=True)
        OPENROUTER_SCRAPE_OK.set(0)
