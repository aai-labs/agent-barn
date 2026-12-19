"""The locks that outlive a single statement still exclude a second holder when the
application reaches PostgreSQL through PgBouncer in transaction mode, where a server
connection goes back to the pool at the end of every transaction
(docs/architecture/connection-pooling.md)."""

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from uuid import uuid4

import pytest
from hamcrest import assert_that, equal_to
from sqlalchemy import create_engine, make_url, text
from sqlmodel import Session
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import LogMessageWaitStrategy

from api.core.config import get_config
from api.domains.agents.repository import AgentRepository
from api.domains.anomalies.repository import AnomalyRepository
from api.domains.events.repository import OutboxMessageRepository
from api.domains.file_sync.repository import FileSyncRepository
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate

_ROOT = Path(__file__).resolve().parents[3]
# The image and the start script the Compose service and the Helm chart run.
_IMAGE = "edoburu/pgbouncer:v1.26.1-p0@sha256:488422e38cff912895d0d65d8963fcd306e6ac589a724398b6eb8e294e94d624"
_START_SCRIPT = _ROOT / "helm/pgbouncer/files/start.sh"
# Fewer server connections than the clients a test opens, so a lock that did not keep
# its server connection would meet another client on it.
_SERVER_CONNECTIONS = 2
# One worker runs this file, so a run starts one PgBouncer instead of one for each
# worker its tests are dealt to.
pytestmark = pytest.mark.xdist_group("pgbouncer")


@pytest.fixture(scope="module")
def pooled_url() -> Iterator[str]:
    direct = make_url(str(get_config().db_connection_url))
    container = (
        DockerContainer(_IMAGE)
        .with_exposed_ports(5432)
        .with_volume_mapping(str(_START_SCRIPT), "/opt/pgbouncer/start.sh", "ro")
        .with_kwargs(entrypoint=["sh", "/opt/pgbouncer/start.sh"], extra_hosts={"host.docker.internal": "host-gateway"})
        .with_env("PGBOUNCER_SERVER_HOST", "host.docker.internal")
        .with_env("PGBOUNCER_SERVER_PORT", str(direct.port))
        .with_env("PGBOUNCER_USER", direct.username or "")
        .with_env("PGBOUNCER_PASSWORD", direct.password or "")
        .with_env("PGBOUNCER_DATABASES", f"{direct.database} {_SERVER_CONNECTIONS} 0")
        .waiting_for(LogMessageWaitStrategy("process up"))
    )
    with container:
        yield direct.set(
            host=container.get_container_host_ip(), port=int(container.get_exposed_port(5432))
        ).render_as_string(hide_password=False)


def _delegate(url: str) -> PostgresRepositoryDelegate:
    return PostgresRepositoryDelegate(get_config().model_copy(update={"db_connection_url": url}))


def _agent_lifecycle(delegate: PostgresRepositoryDelegate, key) -> AbstractContextManager[bool]:
    return AgentRepository(delegate, OutboxMessageRepository(delegate)).lifecycle_lock(key)


def _sharepoint_sign_in(delegate: PostgresRepositoryDelegate, key) -> AbstractContextManager[bool]:
    return AgentRepository(delegate, OutboxMessageRepository(delegate)).sharepoint_sign_in_lock(key)


def _file_sync_connection(delegate: PostgresRepositoryDelegate, key) -> AbstractContextManager[bool]:
    return FileSyncRepository(delegate).connection_lock(key)


def _anomaly_check(delegate: PostgresRepositoryDelegate, key) -> AbstractContextManager[bool]:
    return AnomalyRepository(delegate, OutboxMessageRepository(delegate)).checking(key)


_LOCKS = [_agent_lifecycle, _sharepoint_sign_in, _file_sync_connection, _anomaly_check]


def _server_connections_used_by_other_clients(delegate: PostgresRepositoryDelegate) -> set[int]:
    """Short transactions from other clients, enough to pass through every free server connection."""
    backends = set()
    for _ in range(10 * _SERVER_CONNECTIONS):
        with Session(delegate.engine) as session:
            backends.add(session.scalar(text("SELECT pg_backend_pid()")))
    return backends


def _advisory_locks_held() -> int:
    engine = create_engine(str(get_config().db_connection_url))
    try:
        with engine.connect() as connection:
            return connection.execute(
                text(
                    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'"
                    " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
                )
            ).scalar_one()
    finally:
        engine.dispose()


@contextmanager
def _two_processes(url: str) -> Iterator[tuple[PostgresRepositoryDelegate, PostgresRepositoryDelegate]]:
    first, second = _delegate(url), _delegate(url)
    try:
        yield first, second
    finally:
        first.engine.dispose()
        second.engine.dispose()


@pytest.mark.parametrize("lock", _LOCKS, ids=lambda lock: lock.__name__.strip("_"))
def test_a_held_lock_refuses_a_second_holder_through_the_pooler(pooled_url, lock):
    key = uuid4()
    with _two_processes(pooled_url) as (first, second):
        with lock(first, key) as acquired:
            others = _server_connections_used_by_other_clients(second)
            with lock(second, key) as second_acquired:
                while_held = (acquired, second_acquired, _advisory_locks_held())
        with lock(second, key) as acquired_after_release:
            pass

    assert_that(
        (while_held, len(others) < _SERVER_CONNECTIONS, acquired_after_release, _advisory_locks_held()),
        equal_to(((True, False, 1), True, True, 0)),
    )


@pytest.mark.parametrize("lock", _LOCKS, ids=lambda lock: lock.__name__.strip("_"))
def test_a_lock_whose_holder_failed_is_not_left_on_a_pooled_connection(pooled_url, lock):
    key = uuid4()
    with _two_processes(pooled_url) as (first, second):
        with pytest.raises(RuntimeError), lock(first, key):
            raise RuntimeError("the work under the lock failed")
        _server_connections_used_by_other_clients(first)
        with lock(second, key) as acquired:
            pass

    assert_that((acquired, _advisory_locks_held()), equal_to((True, 0)))
