"""Platform volume alerts against the database (AF-544): the pass stages one event per level a
platform volume or node disk reaches, and the email reaches every Platform Administrator.
The decisions are covered in
`tests/unit/test_platform_volume_alerts.py`; the cluster and Prometheus are the environment
health scenarios' mocks.
"""

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid7

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from hamcrest import assert_that, contains_exactly, contains_inanyorder, equal_to, has_entries
from kubernetes.client.exceptions import ApiException
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlmodel import Session, SQLModel, col, select

from api.core.config import get_config
from api.domains.environment_health.volume_alerts import PlatformVolumeAlertService
from api.domains.events.catalog import PLATFORM_VOLUME_NEARLY_FULL
from api.domains.events.models import OutboxMessage
from api.domains.events.processor import EventDeliveryProcessor
from api.domains.events.repository import OutboxMessageRepository
from api.infrastructure.email.service import EmailService
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.infrastructure.prometheus.client import PrometheusSample
from api.tests.core.givenpy import given
from api.tests.integration.test_environment_health import (
    _BASE_GIVEN,
    _claim,
    _cluster,
    _GiB,
    _mounting_pod,
    _platform_admin,
    _prometheus,
    _quiet_cluster,
)
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"
PRE_AF544_REVISION = "d3a7c5e91f42"
AF544_REVISION = "f2c8d4b6a017"
AF544_TABLES = {"platform_volume_alert", "platform_volume_email_receipt"}


def _session(context) -> Session:
    return Session(context.injector.get(PostgresRepositoryDelegate).engine)


def _alerts(context) -> list[OutboxMessage]:
    with _session(context) as session:
        query = select(OutboxMessage).where(col(OutboxMessage.event_name) == PLATFORM_VOLUME_NEARLY_FULL)
        return list(session.exec(query.order_by(col(OutboxMessage.created_at))).all())


def _postgres_at(context, ratio: float) -> None:
    """The postgres volume's sidecar reports it `ratio` full; the kubelet may not be read."""
    _quiet_cluster(context)
    k8s = _cluster(context)
    k8s.list_pvcs.return_value = [_claim("data-postgres-app-0", "10Gi")]
    k8s.list_pods.return_value = [_mounting_pod("postgres-app-0", "data-postgres-app-0")]
    k8s.kubelet_stats_summary.side_effect = ApiException(status=403, reason="Forbidden")
    size, used = 10 * _GiB, int(ratio * 10 * _GiB)
    target = {"claim": "data-postgres-app-0", "job": "volume-stats"}
    gauges = [
        _sample({**target, "__name__": "platform_volume_size_bytes"}, size),
        _sample({**target, "__name__": "platform_volume_used_bytes"}, used),
        _sample({**target, "__name__": "platform_volume_available_bytes"}, size - used),
    ]
    _prometheus(context).query.side_effect = lambda promql, at: gauges if "platform_volume" in promql else []


def _sample(labels: dict, value: int) -> PrometheusSample:
    return PrometheusSample(labels, float(value))


# --- the pass --------------------------------------------------------------------------


def test_a_nearly_full_platform_volume_is_alerted_once_and_rearmed_once_it_empties():
    with given([*_BASE_GIVEN, *_platform_admin("pv-pass@example.com")]) as context:
        service = context.injector.get(PlatformVolumeAlertService)
        for ratio in (0.92, 0.92, 0.4, 0.8):
            _postgres_at(context, ratio)
            service.check_volume_alerts()

        alerts = _alerts(context)
        assert_that([alert.payload["level"] for alert in alerts], contains_exactly("critical", "warning"))
        assert_that(alerts[0].organization_id, equal_to(None))
        assert_that(
            alerts[0].payload,
            has_entries(kind="volume", name="data-postgres-app-0", used_bytes=int(0.92 * 10 * _GiB)),
        )


def _postgres_on_a_shared_disk(context, *, phase: str) -> None:
    """Postgres on storage that doesn't enforce sizes: its sidecar reports node-a's disk, 92%
    full, rather than its 10Gi claim. `phase` is its pod's, as a restart leaves it Pending."""
    _quiet_cluster(context)
    k8s = _cluster(context)
    k8s.list_pvcs.return_value = [_claim("data-postgres-app-0", "10Gi")]
    pod = _mounting_pod("postgres-app-0", "data-postgres-app-0", node="node-a")
    pod.status.phase = phase
    k8s.list_pods.return_value = [pod]
    k8s.kubelet_stats_summary.side_effect = ApiException(status=403, reason="Forbidden")
    size, used = 200 * _GiB, 184 * _GiB
    target = {"claim": "data-postgres-app-0", "job": "volume-stats"}
    gauges = [
        _sample({**target, "__name__": "platform_volume_size_bytes"}, size),
        _sample({**target, "__name__": "platform_volume_used_bytes"}, used),
        _sample({**target, "__name__": "platform_volume_available_bytes"}, size - used),
    ]
    _prometheus(context).query.side_effect = lambda promql, at: gauges if "platform_volume" in promql else []


def test_a_nodes_disk_is_not_alerted_again_after_a_pass_its_pods_were_restarting_through():
    with given([*_BASE_GIVEN, *_platform_admin("pv-node-restart@example.com")]) as context:
        service = context.injector.get(PlatformVolumeAlertService)
        for phase in ("Running", "Pending", "Running"):
            _postgres_on_a_shared_disk(context, phase=phase)
            service.check_volume_alerts()

        alerts = _alerts(context)
        assert_that(
            [(alert.payload["kind"], alert.payload["name"], alert.payload["level"]) for alert in alerts],
            contains_exactly(("node", "node-a", "critical")),
        )


def _deliver_latest_alert(context) -> bool:
    outbox = context.injector.get(OutboxMessageRepository)
    (alert,) = _alerts(context)
    (delivery,) = outbox.list_deliveries_for_event(alert.event_id)
    outbox.mark_delivery_enqueued(delivery.id)
    return context.injector.get(EventDeliveryProcessor).process(delivery.id)


def test_every_platform_administrator_is_emailed_and_no_organization_member():
    with given(
        [
            *_BASE_GIVEN,
            there_is_an_organization_with_user_and_access_token(email="pv-owner@example.com"),
            *_platform_admin("pv-admin-a@example.com"),
            *_platform_admin("pv-admin-b@example.com"),
        ]
    ) as context:
        _postgres_at(context, 0.95)
        context.injector.get(PlatformVolumeAlertService).check_volume_alerts()
        email_service = context.injector.get(EmailService)

        with patch.object(email_service, "send_platform_volume_email") as send:
            assert_that(_deliver_latest_alert(context), equal_to(True))

        receivers = [call.kwargs["receiver_email"] for call in send.call_args_list]
        assert_that(receivers, contains_inanyorder("pv-admin-a@example.com", "pv-admin-b@example.com"))
        assert_that(send.call_args.kwargs["headline"], equal_to("data-postgres-app-0 is almost out of space"))


# --- the schema --------------------------------------------------------------------------


@pytest.fixture
def scratch_database(monkeypatch):
    source_url = make_url(os.environ["DB_CONNECTION_URL"])
    database_name = f"af544_{uuid7().hex}"
    target_url = source_url.set(database=database_name)
    admin_engine = create_engine(source_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{database_name}"'))
    monkeypatch.setenv("ALEMBIC_DB_URL", target_url.render_as_string(False))
    engine = create_engine(target_url)
    try:
        yield SimpleNamespace(config=Config(ALEMBIC_INI), engine=engine)
    finally:
        engine.dispose()
        with admin_engine.connect() as connection:
            connection.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{database_name}' AND pid <> pg_backend_pid()"
                )
            )
            connection.execute(text(f'DROP DATABASE "{database_name}"'))
        admin_engine.dispose()


def _af544_tables(engine) -> set[str]:
    return set(inspect(engine).get_table_names()) & AF544_TABLES


def test_the_platform_volume_alert_tables_downgrade_cleanly_and_upgrade_again(scratch_database):
    command.upgrade(scratch_database.config, AF544_REVISION)
    assert_that(_af544_tables(scratch_database.engine), equal_to(AF544_TABLES))

    command.downgrade(scratch_database.config, PRE_AF544_REVISION)
    scratch_database.engine.dispose()
    assert_that(_af544_tables(scratch_database.engine), equal_to(set()))

    command.upgrade(scratch_database.config, AF544_REVISION)
    scratch_database.engine.dispose()
    assert_that(_af544_tables(scratch_database.engine), equal_to(AF544_TABLES))


def test_the_migrated_schema_matches_the_platform_volume_alert_models():
    engine = create_engine(str(get_config().db_connection_url))
    with engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), SQLModel.metadata)
    ours = [diff for diff in differences if "platform_volume" in repr(diff)]

    assert_that(ours, equal_to([]))
