import logging
import os
from contextlib import ExitStack
from functools import partial
from pathlib import Path
from unittest.mock import patch

import bcrypt
import httpx
import pytest
from alembic import command
from alembic.config import Config
from dotenv import load_dotenv
from sqlalchemy import create_engine, make_url, text
from testcontainers.postgres import PostgresContainer

from api.core.config import get_config
from api.infrastructure.integration_validators.atlassian_utils import clear_cloud_id_cache
from api.infrastructure.openrouter.client import clear_models_cache
from api.infrastructure.slack.client import clear_directory_cache
from api.tests.helpers.abandoned_garage import remove_abandoned_garage_projects
from api.tests.helpers.artifacts import SHARED_GARAGE_ADMIN_ENV, SHARED_GARAGE_S3_ENV, running_garage
from api.tests.helpers.scratch_database import TEMPLATE_URL_ENV
from api.tests.mocks.email import make_email_blocking_post
from api.tests.mocks.openrouter import make_openrouter_blocking_get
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
# Forced, not defaulted: a developer's .env points this at their own database, and the
# suite truncates tables. The `test_database` fixture replaces it with the test database,
# so a test that touches the database without asking for the fixture fails to connect.
DATABASE_NOT_REQUESTED_URL = "postgresql://unused:unused@127.0.0.1:1/test_database_fixture_not_requested"
os.environ["DB_CONNECTION_URL"] = DATABASE_NOT_REQUESTED_URL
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

TEMPLATE_DATABASE = "test_template"
_postgres_container_key = pytest.StashKey[PostgresContainer]()
_shared_garage_key = pytest.StashKey[ExitStack]()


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


def pytest_xdist_auto_num_workers(config):
    """Cap local `-n auto` at four workers to limit sustained CPU use.

    One worker per core starves the containers the suite runs beside the workers, and
    the developer's machine with them. PYTEST_XDIST_AUTO_NUM_WORKERS, which xdist reads
    itself, and an explicit `-n N` both override this.
    """
    if os.environ.get("PYTEST_XDIST_AUTO_NUM_WORKERS"):
        return None
    cores = os.process_cpu_count() or 4
    if not os.environ.get("CI"):
        return min(cores, 4)
    return min(cores, max(4, cores // 2))


def pytest_sessionstart(session):
    # Once per run, on the controller only: xdist workers would race each other here.
    if hasattr(session.config, "workerinput"):
        return
    remove_abandoned_garage_projects()
    # xdist workers inherit the shared servers through the environment, so the controller
    # has to start them before the workers exist, whether or not a test will use them. A
    # run without xdist starts each one only when a test asks for it.
    if session.config.option.collectonly or not getattr(session.config.option, "numprocesses", None):
        return
    _start_test_postgres(session.config)
    _start_shared_garage(session.config)


def pytest_unconfigure(config):
    garage = config.stash.get(_shared_garage_key, None)
    if garage is not None:
        garage.close()
    postgres = config.stash.get(_postgres_container_key, None)
    if postgres is not None:
        postgres.stop()


def _start_shared_garage(pytest_config) -> None:
    """Start the one Garage an xdist run shares, before the workers inherit its endpoints.

    Without this every worker starts a Garage for each storage test module it is dealt. A
    run without xdist keeps starting Garage only when a storage test asks for it.
    """
    garage = ExitStack()
    pytest_config.stash[_shared_garage_key] = garage
    s3_endpoint, admin_endpoint = garage.enter_context(running_garage())
    os.environ[SHARED_GARAGE_S3_ENV] = s3_endpoint
    os.environ[SHARED_GARAGE_ADMIN_ENV] = admin_endpoint


def _start_test_postgres(pytest_config) -> None:
    """Start the run's one PostgreSQL server and migrate its template database.

    Each process then clones the migrated template into a database of its own, which
    costs one container and one migration per run instead of one per xdist worker.
    """
    postgres_image = os.environ.get("TESTCONTAINERS_POSTGRES_IMAGE", "postgres:18")
    workers = getattr(pytest_config.option, "numprocesses", None) or 1
    logger.info("Starting test Postgres container using image %s", postgres_image)
    postgres = PostgresContainer(postgres_image, driver="psycopg2", dbname=TEMPLATE_DATABASE).with_command(
        # The engine pools up to 40 connections, and a worker had a server with 100 to
        # itself before. Nothing here has to survive a crash, so skip the fsyncs.
        f"postgres -c max_connections={100 * workers} -c fsync=off"
    )
    postgres.start()
    pytest_config.stash[_postgres_container_key] = postgres

    template_url = postgres.get_connection_url()
    os.environ[TEMPLATE_URL_ENV] = template_url
    os.environ["DB_CONNECTION_URL"] = template_url
    get_config.cache_clear()
    logger.info("Upgrading template test database to head")
    try:
        command.upgrade(config, "head")
    finally:
        # Nothing but the migration may write to the template, least of all a test in a
        # worker that inherited its URL.
        os.environ["DB_CONNECTION_URL"] = DATABASE_NOT_REQUESTED_URL
        get_config.cache_clear()


@pytest.fixture(scope="session")
def test_database(request, worker_id):
    """Give this process its own database, cloned from the migrated template.

    Every test under tests/integration gets it (see its conftest.py). A unit test that
    reads or writes the database asks for it with
    `pytestmark = pytest.mark.usefixtures("test_database")`; the rest run without PostgreSQL.
    """
    if TEMPLATE_URL_ENV not in os.environ:
        _start_test_postgres(request.config)
    template_url = make_url(os.environ[TEMPLATE_URL_ENV])
    database_name = f"test_{worker_id}"
    # The template is cloned over a connection to another database: PostgreSQL refuses
    # to copy a database that has sessions connected to it.
    admin_engine = create_engine(template_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{database_name}" TEMPLATE "{TEMPLATE_DATABASE}"'))
    finally:
        admin_engine.dispose()

    os.environ["DB_CONNECTION_URL"] = template_url.set(database=database_name).render_as_string(hide_password=False)
    get_config.cache_clear()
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
def block_outbound_openrouter():
    """Keeps tests off OpenRouter's live catalogue; tests that need models patch this target or list_models."""
    with patch(
        "api.infrastructure.openrouter.client.httpx.get",
        new=make_openrouter_blocking_get(httpx.get),
    ):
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
