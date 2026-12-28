"""Platform volume alerts (AF-544): a platform volume, or the disk of a node whose volumes
can't say how full they are, reaching a higher level than last alerted is published once,
and re-armed once it is back under the warning level.

The figures come from environment health's own measurement, so the levels (75% and 90%)
and what counts as not measured are the page's; these tests cover when an alert goes out
and what the email says.
"""

from dataclasses import dataclass, field
from typing import cast
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from hamcrest import (
    assert_that,
    contains_exactly,
    contains_inanyorder,
    contains_string,
    equal_to,
    has_entries,
    has_length,
)

from api.domains.agents.volume_alerts import AgentVolumeAlertService, run_volume_alerts
from api.domains.environment_health.alert_repository import PlatformVolumeAlertRepository
from api.domains.environment_health.event_handlers import PlatformVolumeEmailHandler
from api.domains.environment_health.models import (
    NodeDiskRead,
    NotMeasuredReason,
    PlatformVolumeUsageRead,
    VolumeGroup,
    VolumeUsageLevel,
    VolumeUsageRead,
    VolumeUsageSource,
)
from api.domains.environment_health.volume_alerts import PlatformVolumeAlertPassError, PlatformVolumeAlertService
from api.domains.events.catalog import PLATFORM_VOLUME_NEARLY_FULL
from api.domains.events.handlers import RetryableEventHandlerError
from api.infrastructure.email.exceptions import RetryableEmailSendingException

_GiB = 1024**3


@dataclass
class FakeAlertRepository:
    """The levels last alerted, and the alerts staged with them."""

    levels: dict[str, str] = field(default_factory=dict)
    alerts: list[dict] = field(default_factory=list)
    # Keys whose next alert fails to stage, as a database error would.
    failing: set[str] = field(default_factory=set)

    def alerted_levels(self) -> dict[str, str]:
        return dict(self.levels)

    def stage_alert(self, *, key: str, level: str, payload: dict) -> list:
        if key in self.failing:
            self.failing.discard(key)
            raise RuntimeError("connection reset")
        self.levels[key] = level
        self.alerts.append(payload)
        return [uuid4()]

    def forget_alerted_levels(self, keys: set[str]) -> None:
        for key in keys:
            self.levels.pop(key, None)


def _level(ratio: float) -> VolumeUsageLevel:
    if ratio >= 0.9:
        return VolumeUsageLevel.CRITICAL
    if ratio >= 0.75:
        return VolumeUsageLevel.WARNING
    return VolumeUsageLevel.OK


def _volume(name: str, ratio: float) -> VolumeUsageRead:
    used = int(ratio * 10 * _GiB)
    return VolumeUsageRead(
        name=name,
        group=VolumeGroup.INFRASTRUCTURE,
        size_bytes=10 * _GiB,
        used_bytes=used,
        available_bytes=10 * _GiB - used,
        used_ratio=ratio,
        level=_level(ratio),
        source=VolumeUsageSource.PLATFORM,
    )


def _not_measured(name: str) -> VolumeUsageRead:
    return VolumeUsageRead(
        name=name,
        group=VolumeGroup.INFRASTRUCTURE,
        level=VolumeUsageLevel.NOT_MEASURED,
        not_measured=NotMeasuredReason.NO_READING,
    )


def _disk(node: str, ratio: float) -> NodeDiskRead:
    used = int(ratio * 200 * _GiB)
    return NodeDiskRead(
        node=node,
        claim="data-garage-0",
        size_bytes=200 * _GiB,
        used_bytes=used,
        available_bytes=200 * _GiB - used,
        used_ratio=ratio,
        level=_level(ratio),
    )


def _usage(*volumes: VolumeUsageRead, nodes: tuple[NodeDiskRead, ...] = ()) -> PlatformVolumeUsageRead:
    return PlatformVolumeUsageRead(volumes=list(volumes), nodes=list(nodes))


def _service(*readings, levels: dict[str, str] | None = None):
    """A pass per reading: each is what environment health measures on that pass."""
    repository = FakeAlertRepository(dict(levels or {}))
    environment_health = MagicMock()
    environment_health.platform_volume_usage.side_effect = list(readings)
    service = PlatformVolumeAlertService(
        repository=cast(PlatformVolumeAlertRepository, repository),
        environment_health=environment_health,
        event_delivery_dispatcher=MagicMock(),
    )
    return service, repository


def _fired(crossings) -> list[tuple[str, str]]:
    return [(crossing.name, crossing.level) for crossing in crossings]


def test_a_platform_volume_close_to_full_is_alerted_once():
    reading = _usage(_volume("data-postgres-app-0", 0.8))
    service, repository = _service(reading, reading)
    first = service.check_volume_alerts()
    second = service.check_volume_alerts()
    assert_that(_fired(first), contains_exactly(("data-postgres-app-0", "warning")))
    assert_that(second, equal_to([]))
    assert_that(repository.levels, equal_to({"volume:data-postgres-app-0": "warning"}))


def test_a_volume_that_keeps_filling_is_alerted_again_when_nearly_full():
    service, _ = _service(_usage(_volume("data-postgres-app-0", 0.8)), _usage(_volume("data-postgres-app-0", 0.95)))
    service.check_volume_alerts()
    second = service.check_volume_alerts()
    assert_that(_fired(second), contains_exactly(("data-postgres-app-0", "critical")))


def test_a_volume_back_under_the_warning_level_is_alerted_again_if_it_fills_again():
    service, repository = _service(
        _usage(_volume("data-postgres-app-0", 0.5)),
        _usage(_volume("data-postgres-app-0", 0.8)),
        levels={"volume:data-postgres-app-0": "critical"},
    )
    emptied = service.check_volume_alerts()
    assert_that(repository.levels, equal_to({}))
    refilled = service.check_volume_alerts()
    assert_that(emptied, equal_to([]))
    assert_that(_fired(refilled), contains_exactly(("data-postgres-app-0", "warning")))


def test_a_volume_or_node_hovering_around_the_warning_level_is_alerted_once():
    # Re-arming only below 70% keeps one going 75.1% -> 74.9% -> 75.1% from emailing each time.
    ratios = (0.751, 0.749, 0.751, 0.72, 0.751)
    service, repository = _service(
        *(_usage(_volume("data-postgres-app-0", r), nodes=(_disk("node-a", r),)) for r in ratios)
    )
    fired = [crossing for _ in ratios for crossing in service.check_volume_alerts()]
    assert_that(_fired(fired), contains_inanyorder(("data-postgres-app-0", "warning"), ("node-a", "warning")))
    assert_that(repository.levels, equal_to({"volume:data-postgres-app-0": "warning", "node:node-a": "warning"}))


def test_dropping_from_nearly_full_to_close_to_full_is_not_a_new_alert():
    service, repository = _service(
        _usage(_volume("data-postgres-app-0", 0.8)), levels={"volume:data-postgres-app-0": "critical"}
    )
    assert_that(service.check_volume_alerts(), equal_to([]))
    assert_that(repository.levels, equal_to({"volume:data-postgres-app-0": "critical"}))


def test_a_volume_that_cannot_be_measured_neither_alerts_nor_rearms():
    service, repository = _service(
        _usage(_not_measured("data-postgres-app-0")), levels={"volume:data-postgres-app-0": "warning"}
    )
    service.check_volume_alerts()
    assert_that(repository.alerts, equal_to([]))
    assert_that(repository.levels, equal_to({"volume:data-postgres-app-0": "warning"}))


def test_a_nodes_disk_is_alerted_once_by_node():
    reading = _usage(_not_measured("data-garage-0"), nodes=(_disk("node-a", 0.92), _disk("node-b", 0.3)))
    service, repository = _service(reading, reading)
    first = service.check_volume_alerts()
    second = service.check_volume_alerts()
    assert_that(_fired(first), contains_exactly(("node-a", "critical")))
    assert_that(first[0].kind, equal_to("node"))
    assert_that(second, equal_to([]))
    assert_that(repository.levels, equal_to({"node:node-a": "critical"}))


def test_a_failed_alert_leaves_the_level_unrecorded_and_the_others_alerted_and_fails_the_pass():
    reading = _usage(_volume("data-postgres-app-0", 0.8), _volume("storage-prometheus-server-0", 0.95))
    service, repository = _service(reading, reading)
    repository.failing.add("volume:data-postgres-app-0")
    with pytest.raises(PlatformVolumeAlertPassError):
        service.check_volume_alerts()
    assert_that(repository.levels, equal_to({"volume:storage-prometheus-server-0": "critical"}))
    second = service.check_volume_alerts()
    assert_that(_fired(second), contains_exactly(("data-postgres-app-0", "warning")))
    assert_that(repository.alerts, has_length(2))


def test_a_volume_that_is_gone_is_forgotten_so_one_by_its_name_alerts_afresh():
    service, repository = _service(
        _usage(_not_measured("data-garage-0")),
        levels={"volume:data-postgres-app-0": "warning", "volume:data-garage-0": "warning"},
    )
    service.check_volume_alerts()
    # Not measured is not gone: it keeps its level, as it neither alerts nor re-arms.
    assert_that(repository.levels, equal_to({"volume:data-garage-0": "warning"}))


def test_a_node_missing_from_a_pass_keeps_its_level_so_it_is_not_alerted_again():
    # A node is only measured while a pod on it runs: during a restart it is simply missing.
    service, repository = _service(
        _usage(),
        _usage(nodes=(_disk("node-a", 0.92),)),
        levels={"node:node-a": "critical"},
    )
    service.check_volume_alerts()
    assert_that(repository.levels, equal_to({"node:node-a": "critical"}))
    assert_that(service.check_volume_alerts(), equal_to([]))


def test_a_node_back_under_the_warning_level_is_alerted_again_if_it_fills_again():
    service, repository = _service(
        _usage(nodes=(_disk("node-a", 0.3),)),
        _usage(nodes=(_disk("node-a", 0.8),)),
        levels={"node:node-a": "critical"},
    )
    service.check_volume_alerts()
    assert_that(repository.levels, equal_to({}))
    assert_that(_fired(service.check_volume_alerts()), contains_exactly(("node-a", "warning")))


def test_a_failed_measurement_raises_before_anything_is_recorded():
    service, repository = _service(RuntimeError("Prometheus request failed"), levels={"volume:x": "warning"})
    with pytest.raises(RuntimeError):
        service.check_volume_alerts()
    assert_that(repository.levels, equal_to({"volume:x": "warning"}))


def test_the_published_alert_says_which_volume_and_how_full():
    service, repository = _service(_usage(_volume("data-postgres-app-0", 0.95)))

    service.check_volume_alerts()

    (payload,) = repository.alerts
    assert_that(
        payload,
        has_entries(
            kind="volume",
            name="data-postgres-app-0",
            level="critical",
            used_ratio=0.95,
            used_bytes=int(9.5 * _GiB),
            subject_display="data-postgres-app-0",
        ),
    )
    assert_that(repository.levels, equal_to({"volume:data-postgres-app-0": "critical"}))
    service.event_delivery_dispatcher.enqueue_immediate.assert_called_once()


# --- the email ---------------------------------------------------------------


def _envelope(kind: str, name: str, level: str, ratio: float, size: int = 10 * _GiB):
    used = int(ratio * size)
    return MagicMock(
        event_name=PLATFORM_VOLUME_NEARLY_FULL,
        organization_id=None,
        payload={
            "kind": kind,
            "name": name,
            "level": level,
            "used_bytes": used,
            "available_bytes": size - used,
            "used_ratio": ratio,
            "subject_display": name,
        },
    )


def _handler(*, admins=(("ada@example.com", "Ada"), ("cy@example.com", None))):
    repository = MagicMock()
    repository.find_notified_recipients.return_value = set()
    organization_lookup = MagicMock()
    organization_lookup.platform_admin_recipients.return_value = list(admins)
    config = MagicMock(web_app_url="https://app.example.com")
    email_service = MagicMock()
    handler = PlatformVolumeEmailHandler(
        repository=repository, email_service=email_service, organization_lookup=organization_lookup, config=config
    )
    return handler, repository, email_service


def test_every_platform_administrator_is_emailed_which_volume_and_how_full():
    handler, repository, email_service = _handler()
    delivery_id = uuid4()

    handler.handle(_envelope("volume", "data-postgres-app-0", "critical", 0.95), MagicMock(delivery_id=delivery_id))

    sent = [call.kwargs for call in email_service.send_platform_volume_email.call_args_list]
    assert_that([email["receiver_email"] for email in sent], contains_inanyorder("ada@example.com", "cy@example.com"))
    email = sent[0]
    assert_that(email["headline"], equal_to("data-postgres-app-0 is almost out of space"))
    assert_that(
        email["body"],
        equal_to(
            "The platform volume data-postgres-app-0 has used 95% of its space (9.5 GiB of 10 GiB)."
            " Once it's full, the service that uses it can't save anything new."
        ),
    )
    assert_that(email["link"], equal_to("https://app.example.com/dashboard/platform/environment-health/storage"))
    assert_that(email["reason"], equal_to("You received this because you're a Platform Administrator."))
    assert_that(repository.record_notified_recipient.call_count, equal_to(2))


def test_a_nodes_disk_email_names_the_node():
    handler, _, email_service = _handler(admins=(("ada@example.com", "Ada"),))

    handler.handle(_envelope("node", "node-a", "warning", 0.8, size=200 * _GiB), MagicMock(delivery_id=uuid4()))

    email = email_service.send_platform_volume_email.call_args.kwargs
    assert_that(email["headline"], equal_to("The disk of node node-a is running low on space"))
    assert_that(
        email["body"],
        equal_to(
            "The disk of node node-a has used 80% of its space (160 GiB of 200 GiB). Platform volumes on it"
            " share this disk, so once it's full none of them can save anything new."
        ),
    )


def test_a_receipt_that_cannot_be_written_still_lets_the_others_be_emailed_and_retries():
    handler, repository, email_service = _handler()
    repository.record_notified_recipient.side_effect = [RuntimeError("db down"), None]

    with pytest.raises(RetryableEventHandlerError):
        handler.handle(_envelope("volume", "data-postgres-app-0", "warning", 0.8), MagicMock(delivery_id=uuid4()))

    assert_that(email_service.send_platform_volume_email.call_count, equal_to(2))


def test_a_warning_never_reads_as_the_critical_figure():
    handler, _, email_service = _handler(admins=(("ada@example.com", "Ada"),))

    handler.handle(_envelope("volume", "data-postgres-app-0", "warning", 0.897), MagicMock(delivery_id=uuid4()))

    assert_that(email_service.send_platform_volume_email.call_args.kwargs["body"], contains_string("used 89%"))


def test_a_retry_skips_whoever_was_already_emailed_and_retries_a_transient_failure():
    handler, repository, email_service = _handler()
    repository.find_notified_recipients.return_value = {"ada@example.com"}
    email_service.send_platform_volume_email.side_effect = RetryableEmailSendingException(
        "busy", email="cy@example.com"
    )

    with pytest.raises(RetryableEventHandlerError):
        handler.handle(_envelope("volume", "data-postgres-app-0", "warning", 0.8), MagicMock(delivery_id=uuid4()))

    receivers = [call.kwargs["receiver_email"] for call in email_service.send_platform_volume_email.call_args_list]
    assert_that(receivers, contains_exactly("cy@example.com"))
    repository.record_notified_recipient.assert_not_called()


# --- the CronJob runs both passes ----------------------------------------------------------


def _injector(agent_pass: MagicMock, platform_pass: MagicMock) -> MagicMock:
    injector = MagicMock()
    injector.get.side_effect = lambda cls: {
        AgentVolumeAlertService: agent_pass,
        PlatformVolumeAlertService: platform_pass,
    }[cls]
    return injector


def test_the_cronjob_runs_the_agents_pass_then_the_platforms():
    agent_pass, platform_pass = MagicMock(), MagicMock()

    run_volume_alerts(_injector(agent_pass, platform_pass))

    agent_pass.check_volume_alerts.assert_called_once()
    platform_pass.check_volume_alerts.assert_called_once()


@pytest.mark.parametrize("failing", ["agents", "platform"])
def test_a_failed_pass_still_lets_the_other_run_and_then_fails_the_run(failing):
    agent_pass, platform_pass = MagicMock(), MagicMock()
    (agent_pass if failing == "agents" else platform_pass).check_volume_alerts.side_effect = RuntimeError("down")

    with pytest.raises(RuntimeError):
        run_volume_alerts(_injector(agent_pass, platform_pass))

    agent_pass.check_volume_alerts.assert_called_once()
    platform_pass.check_volume_alerts.assert_called_once()
