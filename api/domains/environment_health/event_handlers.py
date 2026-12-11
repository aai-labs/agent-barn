import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar

from injector import inject

from api.core.config import Config
from api.domains.environment_health.alert_repository import PlatformVolumeAlertRepository
from api.domains.events.catalog import PLATFORM_VOLUME_EMAIL_HANDLER, PLATFORM_VOLUME_NEARLY_FULL
from api.domains.events.handlers import (
    EventDeliveryContext,
    RetryableEventHandlerError,
    SupportedEvent,
    TerminalEventHandlerError,
)
from api.domains.events.models import DomainEventEnvelope
from api.domains.organizations.lookup import OrganizationLookupService
from api.infrastructure.email.exceptions import (
    RetryableEmailSendingException,
    TerminalEmailSendingException,
)
from api.infrastructure.email.service import EmailService

logger = logging.getLogger(__name__)

_MiB = 1024**2
_GiB = 1024**3


def _format_size(size: int) -> str:
    """ "300 MiB", "4.5 GiB", as the Agents' storage emails show them."""
    mebibytes = max(1, round(size / _MiB))
    # Just under a gibibyte rounds up to 1024 MiB: that is 1 GiB.
    if mebibytes >= 1024:
        return f"{round(size / _GiB, 1):g} GiB"
    return f"{mebibytes} MiB"


@inject
@dataclass
class PlatformVolumeEmailHandler:
    """Emails every Platform Administrator that a platform volume, or the disk of a node whose
    volumes can't say how full they are, is close to full ("warning") or nearly full
    ("critical"), once per level (volume_alerts.py, AF-544).

    Whether Platform Administrators want these emails is read here, so turning them off also
    stops one already queued.
    """

    repository: PlatformVolumeAlertRepository
    email_service: EmailService
    organization_lookup: OrganizationLookupService
    config: Config

    name: ClassVar[str] = PLATFORM_VOLUME_EMAIL_HANDLER
    supported_events: ClassVar[Sequence[SupportedEvent]] = (SupportedEvent(PLATFORM_VOLUME_NEARLY_FULL, 1),)

    def handle(self, event: DomainEventEnvelope, context: EventDeliveryContext) -> None:
        headline, body = self._message(event.payload)
        link = f"{self.config.web_app_url}/dashboard/platform/environment-health"
        reason = "You received this because you're a Platform Administrator."

        # A retry re-runs the handler from scratch; skip anyone already emailed for this
        # delivery rather than emailing them twice.
        already_notified = self.repository.find_notified_recipients(context.delivery_id)
        retryable: list[str] = []
        terminal: list[str] = []
        for email, full_name in self.organization_lookup.platform_admin_recipients():
            if email in already_notified:
                continue
            try:
                self.email_service.send_platform_volume_email(
                    receiver_email=email,
                    receiver_name=full_name,
                    headline=headline,
                    body=body,
                    link=link,
                    reason=reason,
                )
            except RetryableEmailSendingException:
                retryable.append(email)
                continue
            except TerminalEmailSendingException:
                terminal.append(email)
                continue
            except Exception:
                # Unclassified failure: retry rather than drop the alert.
                logger.exception("Unexpected error sending platform volume alert")
                retryable.append(email)
                continue
            try:
                self.repository.record_notified_recipient(context.delivery_id, email)
            except Exception:
                # Sent but not remembered: carry on with the others, and retry. The retry may
                # email this one again, which beats leaving everyone after them unemailed.
                logger.exception("Could not record a platform volume alert as sent")
                retryable.append(email)

        if retryable:
            raise RetryableEventHandlerError(f"{len(retryable)} platform volume alert(s) failed transiently")
        if terminal:
            raise TerminalEventHandlerError(f"{len(terminal)} platform volume alert(s) cannot be delivered")

    @staticmethod
    def _message(payload: dict) -> tuple[str, str]:
        name = str(payload["name"])
        used = int(payload["used_bytes"])
        size = used + int(payload["available_bytes"])
        percent = round(float(payload["used_ratio"]) * 100)
        if payload["level"] != "critical":
            # Rounding must not make a warning read as the critical level's 90%.
            percent = min(percent, 89)
        figures = f"{percent}% of its space ({_format_size(used)} of {_format_size(size)})"
        state = "almost out of space" if payload["level"] == "critical" else "running low on space"
        if payload["kind"] == "node":
            headline = f"The disk of node {name} is {state}"
            body = (
                f"The disk of node {name} has used {figures}. Platform volumes on it share this disk,"
                " so once it's full none of them can save anything new."
            )
            return headline, body
        headline = f"{name} is {state}"
        body = (
            f"The platform volume {name} has used {figures}."
            " Once it's full, the service that uses it can't save anything new."
        )
        return headline, body
