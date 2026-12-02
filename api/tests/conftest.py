import logging
import os
from functools import partial
from pathlib import Path
from unittest.mock import patch

import bcrypt
import httpx
import pytest
from alembic import command
from alembic.config import Config
from dotenv import load_dotenv
from testcontainers.postgres import PostgresContainer

from api.core.config import get_config
from api.infrastructure.integration_validators.atlassian_utils import clear_cloud_id_cache
from api.infrastructure.openrouter.client import clear_models_cache
from api.infrastructure.slack.client import clear_directory_cache
from api.tests.helpers.abandoned_garage import remove_abandoned_garage_projects
from api.tests.mocks.email import make_email_blocking_post
from api.tests.mocks.posthog import make_posthog_blocking_post

logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)
logger.addHandler(logging.StreamHandler())

ROOT_ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
load_dotenv(ROOT_ENV_PATH, override=False)


def _set_default(key: str, value: str) -> None:
    # .env may define these keys with an empty value (e.g. email disabled locally),
    # which `os.environ.setdefault` would treat as "already set" and never override.
    if not os.environ.get(key):
        os.environ[key] = value


os.environ["ENVIRONMENT"] = "test"
_set_default("SECRET_SIGNING_KEY", "test-secret-key")
# Budget contract tests use fixed defaults, independent of developer deployment values.
os.environ["ORGANIZATION_DEFAULT_LLM_BUDGET_USD"] = "100"
os.environ["AGENT_DEFAULT_LLM_BUDGET_USD"] = "25"
_set_default("PLATFORM_ADMIN_CREDENTIALS", "admin@example.com:StrongPass123")
# Forced, not defaulted: a developer's real Cloudflare credentials in .env would otherwise
# win and the suite would send live email to fixture addresses, burning sending quota and
# bounce reputation on @example.com recipients.
os.environ["CLOUDFLARE_ACCOUNT_ID"] = "test-account-id"
os.environ["CLOUDFLARE_API_TOKEN"] = "test-api-token"
os.environ["SENDER_EMAIL"] = "noreply@example.com"
# Forced off for the same reason: with a developer's real shared bot in .env, any test
# that starts the Communications app would poll Telegram and consume real users' updates.
# Tests that need the bot set fake values through set_env_variable.
os.environ["AGENTBARN_TELEGRAM_BOT_TOKEN"] = ""
os.environ["AGENTBARN_TELEGRAM_BOT_USERNAME"] = ""
os.environ["ANALYTICS_ENABLED"] = "false"

alembic_dir = Path(__file__).resolve().parents[1]
alembic_ini_path = alembic_dir / "alembic.ini"
config = Config(alembic_ini_path)


def pytest_addoption(parser):
    parser.addoption(
        "--shard",
        default=None,
        metavar="K/N",
        help="Run only shard K of N (1-based), so CI can split the suite across runners.",
    )


def pytest_collection_modifyitems(config, items):
    """Keep every Nth test of the suite, dealt by sorted node id.

    Sorting makes the split identical on every runner and xdist worker whatever the
    collection order. Dealing test by test, not file by file, spreads the slow contract
    tests across shards, so shards finish close together without stored durations.
    """
    spec = config.getoption("--shard")
    if not spec:
        return
    index, count = (int(part) for part in spec.split("/"))
    if not 1 <= index <= count:
        raise pytest.UsageError(f"--shard must be K/N with 1 <= K <= N, got {spec}")
    position = {nodeid: i for i, nodeid in enumerate(sorted(item.nodeid for item in items))}
    selected, deselected = [], []
    for item in items:
        (selected if position[item.nodeid] % count == index - 1 else deselected).append(item)
    if deselected:
        config.hook.pytest_deselected(items=deselected)
    items[:] = selected


def pytest_sessionstart(session):
    # Once per run, on the controller only: xdist workers would race each other here.
    if not hasattr(session.config, "workerinput"):
        remove_abandoned_garage_projects()


@pytest.fixture(scope="session", autouse=True)
def setup_test_database():
    postgres_image = os.environ.get("TESTCONTAINERS_POSTGRES_IMAGE", "postgres:18")
    logger.info("Starting test Postgres container using image %s", postgres_image)

    with PostgresContainer(postgres_image, driver="psycopg2") as postgres:
        connection_url = postgres.get_connection_url()
        os.environ["DB_CONNECTION_URL"] = connection_url

        get_config.cache_clear()
        logger.info("Upgrading test database to head")
        command.upgrade(config, "head")
        yield


@pytest.fixture(scope="session", autouse=True)
def fast_password_hashing():
    """Production bcrypt cost (12 rounds) is ~0.2s per hash; minimum cost keeps the suite fast."""
    with patch("api.domains.auth.hashing.bcrypt.gensalt", new=partial(bcrypt.gensalt, rounds=4)):
        yield


@pytest.fixture(autouse=True)
def clear_slack_directory_cache():
    """Slack directory cache is process-global; reset it between tests."""
    clear_directory_cache()
    yield


@pytest.fixture(autouse=True)
def clear_atlassian_cloud_id_cache():
    """Atlassian cloud ID cache is process-global; reset it between tests."""
    clear_cloud_id_cache()
    yield


@pytest.fixture(autouse=True)
def clear_openrouter_models_cache():
    """OpenRouter catalogue cache is process-global; reset it between tests."""
    clear_models_cache()
    yield


@pytest.fixture(autouse=True)
def block_outbound_email():
    """Blocks outbound email; tests that exercise sending patch this target themselves."""
    with patch(
        "api.infrastructure.email.client.httpx.post",
        new=make_email_blocking_post(httpx.post),
    ):
        yield


@pytest.fixture(autouse=True)
def block_outbound_analytics():
    with patch(
        "api.infrastructure.posthog.client.httpx.post",
        new=make_posthog_blocking_post(httpx.post),
    ):
        yield
