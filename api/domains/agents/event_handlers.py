import logging
from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial
from typing import ClassVar
from uuid import UUID

from injector import inject

from api.core.config import Config
from api.domains.agents.authorization import AgentAuthorization
from api.domains.agents.error_messages import CRASH_HEADLINES, CRASH_MESSAGES, AgentCrashReason
from api.domains.agents.models import AgentStatus
from api.domains.agents.provisioning_errors import persisted_provisioning_error
from api.domains.agents.repository import AgentLifecycleEmailRecipient, AgentRepository
from api.domains.events.catalog import (
    AGENT_CRASHED,
    AGENT_FAILED,
    AGENT_FAILURE_EMAIL_HANDLER,
    AGENT_LIFECYCLE_EMAIL_HANDLER,
    AGENT_LLM_BUDGET_EMAIL_HANDLER,
    AGENT_LLM_BUDGET_EXHAUSTED,
    AGENT_LLM_BUDGET_THRESHOLD_REACHED,
    AGENT_STARTED,
    AGENT_STOPPED,
    AGENT_VOLUME_EMAIL_HANDLER,
    AGENT_VOLUME_NEARLY_FULL,
)
from api.domains.events.handlers import (
    EventDeliveryContext,
    RetryableEventHandlerError,
    SupportedEvent,
    TerminalEventHandlerError,
)
from api.domains.events.models import DomainEventEnvelope
from api.domains.organizations.lookup import OrganizationLookupService
from api.domains.rbac.catalog import PermissionKey
from api.infrastructure.email.exceptions import (
    RetryableEmailSendingException,
    TerminalEmailSendingException,
)
from api.infrastructure.email.service import EmailService
from api.infrastructure.litellm.client import ONE_OFF_BUDGET_WINDOW

logger = logging.getLogger(__name__)


@inject
@dataclass
class AgentLifecycleEmailHandler:
    repository: AgentRepository
    email_service: EmailService
    config: Config

    name: ClassVar[str] = AGENT_LIFECYCLE_EMAIL_HANDLER
    supported_events: ClassVar[Sequence[SupportedEvent]] = (
        SupportedEvent(AGENT_STARTED, 1),
        SupportedEvent(AGENT_STOPPED, 1),
    )

    def handle(self, event: DomainEventEnvelope, context: EventDeliveryContext) -> None:
        agent_id = UUID(str(event.payload["agent_id"]))
        if event.organization_id is None:
            raise TerminalEventHandlerError("Agent lifecycle event requires an Organization")
        agent_name = str(event.payload["agent_name"])
        if event.event_name == AGENT_STOPPED and event.payload.get("new_status") == AgentStatus.ERROR.value:
            return
        action = "started" if event.event_name == AGENT_STARTED else "stopped"
        # Only a stop made by idle autostop carries it; that email says why and links to the Agent.
        idle_days = event.payload.get("idle_days") if event.event_name == AGENT_STOPPED else None
        link = (
            f"{self.config.web_app_url}/dashboard/{event.organization_id}/agents/{agent_id}"
            if idle_days is not None
            else None
        )
        recipients = self.repository.find_lifecycle_email_recipients(agent_id, event.organization_id)
        # A retry re-runs this handler from scratch; skip recipients already notified for
        # this delivery so a retry (after some recipients failed) doesn't resend to the
        # ones that already succeeded.
        already_notified = self.repository.find_notified_lifecycle_email_recipients(context.delivery_id)
        pending_recipients = [recipient for recipient in recipients if recipient.email not in already_notified]
        retryable_recipients: list[str] = []
        terminal_recipients: list[str] = []
        for recipient in pending_recipients:
            try:
                self.email_service.send_agent_lifecycle_email(
                    receiver_email=recipient.email,
                    receiver_name=recipient.full_name,
                    agent_name=agent_name,
                    lifecycle_action=action,
                    idle_days=idle_days,
                    link=link,
                )
            except RetryableEmailSendingException:
                retryable_recipients.append(recipient.email)
                continue
            except TerminalEmailSendingException:
                terminal_recipients.append(recipient.email)
                continue
            except Exception:
                # Unclassified failure: retry rather than drop the notification.
                logger.exception("Unexpected error sending agent lifecycle email to %s", recipient.email)
                retryable_recipients.append(recipient.email)
                continue
            self.repository.record_lifecycle_email_recipient_notified(context.delivery_id, recipient.email)
        # A retryable failure anywhere wins: rescheduling gives the terminal recipients no
        # extra sends (they're re-classified next attempt) but rescues the transient ones.
        if retryable_recipients:
            raise RetryableEventHandlerError(
                f"Agent lifecycle email failed for {len(retryable_recipients)} recipient(s)"
            )
        if terminal_recipients:
            raise TerminalEventHandlerError(
                f"Agent lifecycle email permanently failed for {len(terminal_recipients)} recipient(s)"
            )


@inject
@dataclass
class AgentFailureEmailHandler:
    repository: AgentRepository
    authorization: AgentAuthorization
    email_service: EmailService
    config: Config

    name: ClassVar[str] = AGENT_FAILURE_EMAIL_HANDLER
    supported_events: ClassVar[Sequence[SupportedEvent]] = (
        SupportedEvent(AGENT_FAILED, 1),
        SupportedEvent(AGENT_CRASHED, 1),
    )

    def handle(self, event: DomainEventEnvelope, context: EventDeliveryContext) -> None:
        if event.organization_id is None:
            raise TerminalEventHandlerError("Agent failure event requires an Organization")
        if not event.payload["send_email"]:
            return
        agent_id = UUID(str(event.payload["agent_id"]))
        agent_name = str(event.payload["agent_name"])
        headline, body = self._message(event, agent_name)
        link = f"{self.config.web_app_url}/dashboard/{event.organization_id}/agents/{agent_id}"
        already_notified = self.repository.find_notified_lifecycle_email_recipients(context.delivery_id)
        retryable: list[str] = []
        terminal: list[str] = []
        for recipient in self.recipients(agent_id, event.organization_id):
            if recipient.email in already_notified:
                continue
            owned = f"a Bot that runs in {agent_name}" if recipient.through_bot else agent_name
            try:
                self.email_service.send_agent_failure_email(
                    receiver_email=recipient.email,
                    receiver_name=recipient.full_name,
                    headline=headline,
                    body=body,
                    link=None if recipient.through_bot else link,
                    reason=f"You received this because you own {owned}.",
                )
            except RetryableEmailSendingException:
                retryable.append(recipient.email)
                continue
            except TerminalEmailSendingException:
                terminal.append(recipient.email)
                continue
            except Exception:
                logger.exception("Unexpected error sending agent failure email")
                retryable.append(recipient.email)
                continue
            try:
                self.repository.record_lifecycle_email_recipient_notified(context.delivery_id, recipient.email)
            except Exception:
                logger.exception("Could not record an agent failure email as sent")
                retryable.append(recipient.email)

        if retryable:
            raise RetryableEventHandlerError(f"{len(retryable)} agent failure email(s) failed transiently")
        if terminal:
            raise TerminalEventHandlerError(f"{len(terminal)} agent failure email(s) cannot be delivered")

    def recipients(self, agent_id: UUID, organization_id: UUID) -> list[AgentLifecycleEmailRecipient]:
        can_read = partial(self.authorization.membership_has_permission, permission=PermissionKey.AGENT_READ)
        return self.repository.find_lifecycle_email_recipients(agent_id, organization_id, can_read=can_read)

    @staticmethod
    def _message(event: DomainEventEnvelope, agent_name: str) -> tuple[str, str]:
        if event.event_name == AGENT_CRASHED:
            reason = AgentCrashReason(str(event.payload["crash_reason"]))
            return CRASH_HEADLINES[reason].format(name=agent_name), CRASH_MESSAGES[reason]
        failure = persisted_provisioning_error(
            code=str(event.payload["failure_code"]), detail=None, legacy_message=None
        )
        assert failure is not None
        return (
            f"{agent_name} isn't running",
            f"{failure.summary} Until it runs again, it won't answer messages or run its schedules.",
        )


def _format_usd(value: float, limit: float) -> str:
    # Same rule as the Organization's email: a sub-dollar limit must not read "$0.00".
    digits = 4 if 0 < limit < 1 else 2
    return f"${value:,.{digits}f}"


@inject
@dataclass
class AgentBudgetEmailHandler:
    """Tells an Agent's creator and Owners when it nears or reaches its own limit.

    The same audience as its lifecycle emails, and deliberately not platform
    administrators: one Agent running out is its Organization's business, and
    telling the platform about every Agent would bury the Organization-wide alert.
    """

    repository: AgentRepository
    email_service: EmailService
    organization_lookup: OrganizationLookupService

    name: ClassVar[str] = AGENT_LLM_BUDGET_EMAIL_HANDLER
    supported_events: ClassVar[Sequence[SupportedEvent]] = (
        SupportedEvent(AGENT_LLM_BUDGET_THRESHOLD_REACHED, 1),
        SupportedEvent(AGENT_LLM_BUDGET_EXHAUSTED, 1),
    )

    def handle(self, event: DomainEventEnvelope, context: EventDeliveryContext) -> None:
        if event.organization_id is None:
            raise TerminalEventHandlerError("Agent budget event requires an Organization")
        agent_id = UUID(str(event.payload["agent_id"]))
        agent_name = str(event.payload["subject_display"])
        organization_name = self.organization_lookup.get_name(event.organization_id)
        limit = self.organization_lookup.get_llm_limit(event.organization_id)
        headline, body = self._message(
            event.payload,
            agent_name=agent_name,
            organization_name=organization_name,
            one_off=limit is not None and limit.window == ONE_OFF_BUDGET_WINDOW,
            exhausted=event.event_name == AGENT_LLM_BUDGET_EXHAUSTED,
        )
        reason = f"You received this because you own {agent_name}."

        # A retry re-runs the handler from scratch; skip anyone already emailed for
        # this delivery rather than notifying them twice.
        already_notified = self.repository.find_notified_lifecycle_email_recipients(context.delivery_id)
        retryable: list[str] = []
        terminal: list[str] = []
        for recipient in self.repository.find_lifecycle_email_recipients(agent_id, event.organization_id):
            if recipient.email in already_notified:
                continue
            try:
                self.email_service.send_organization_budget_email(
                    receiver_email=recipient.email,
                    receiver_name=recipient.full_name,
                    organization_name=agent_name,
                    headline=headline,
                    body=body,
                    reason=reason,
                )
            except RetryableEmailSendingException:
                retryable.append(recipient.email)
                continue
            except TerminalEmailSendingException:
                terminal.append(recipient.email)
                continue
            except Exception:
                logger.exception("Unexpected error sending agent budget email")
                retryable.append(recipient.email)
                continue
            self.repository.record_lifecycle_email_recipient_notified(context.delivery_id, recipient.email)

        if retryable:
            raise RetryableEventHandlerError(f"{len(retryable)} agent budget notification(s) failed transiently")
        if terminal:
            raise TerminalEventHandlerError(f"{len(terminal)} agent budget notification(s) cannot be delivered")

    @staticmethod
    def _message(
        payload: dict, *, agent_name: str, organization_name: str, exhausted: bool, one_off: bool = False
    ) -> tuple[str, str]:
        limit = float(payload["limit_usd"])
        used = f"{_format_usd(float(payload['spend_usd']), limit)} of {_format_usd(limit, limit)}"
        if exhausted:
            headline = f"{agent_name} reached its model spend limit"
            # A one-off limit, such as trial credit, never resets: only raising it helps.
            until = "until the limit is raised" if one_off else "until the limit resets or is raised"
            body = (
                f"{agent_name} in {organization_name} has used its entire model spend limit ({used}). "
                f"It can't make model calls {until}."
            )
        else:
            headline = f"{agent_name} has used {payload['threshold_percent']}% of its model spend limit"
            body = f"{agent_name} in {organization_name} has used {used} of its model spend limit."
        renews = payload.get("renews_at")
        if renews and not one_off:
            body = f"{body} It resets on {str(renews)[:10]}."
        return headline, body


_MiB = 1024**2
_GiB = 1024**3


def _format_size(size: int) -> str:
    """ "300 MiB", "4.5 GiB", as the Agent's page shows how much its files take."""
    mebibytes = max(1, round(size / _MiB))
    # Just under a gibibyte rounds up to 1024 MiB: that is 1 GiB.
    if mebibytes >= 1024:
        return f"{round(size / _GiB, 1):g} GiB"
    return f"{mebibytes} MiB"


@inject
@dataclass
class AgentVolumeEmailHandler:
    """Emails an Organization's Owners and Admins that one of its Agents' storage is close to
    full ("warning") or nearly full ("critical"), once per level (volume_alerts.py, AF-543).

    The audience is whoever `agent.size.manage` reaches: the people who can give it more.
    The Agent is read here, so one deleted since is not written about.
    """

    repository: AgentRepository
    email_service: EmailService
    organization_lookup: OrganizationLookupService
    config: Config

    name: ClassVar[str] = AGENT_VOLUME_EMAIL_HANDLER
    supported_events: ClassVar[Sequence[SupportedEvent]] = (SupportedEvent(AGENT_VOLUME_NEARLY_FULL, 1),)

    def handle(self, event: DomainEventEnvelope, context: EventDeliveryContext) -> None:
        if event.organization_id is None:
            raise TerminalEventHandlerError("Agent volume alert requires an Organization")
        organization_id = event.organization_id
        agent_id = UUID(str(event.payload["agent_id"]))
        if self.repository.get_by_id(agent_id) is None:
            return
        agent_name = str(event.payload["subject_display"])
        organization_name = self.organization_lookup.get_name(organization_id)
        headline, body = self._message(event.payload, agent_name=agent_name, organization_name=organization_name)
        link = f"{self.config.web_app_url}/dashboard/{organization_id}/agents/{agent_id}/configuration?section=profile"
        reason = f"You received this because you can change Agents' storage in {organization_name}."

        # A retry re-runs the handler from scratch; skip anyone already emailed for this
        # delivery rather than emailing them twice.
        already_notified = self.repository.find_notified_lifecycle_email_recipients(context.delivery_id)
        retryable: list[str] = []
        terminal: list[str] = []
        for email, full_name in self.organization_lookup.recipients_with_permission(
            organization_id, PermissionKey.AGENT_SIZE_MANAGE
        ):
            if email in already_notified:
                continue
            try:
                self.email_service.send_agent_volume_email(
                    receiver_email=email,
                    receiver_name=full_name,
                    agent_name=agent_name,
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
                logger.exception("Unexpected error sending agent volume alert")
                retryable.append(email)
                continue
            try:
                self.repository.record_lifecycle_email_recipient_notified(context.delivery_id, email)
            except Exception:
                # Sent but not remembered: carry on with the others, and retry. The retry may
                # email this one again, which beats leaving everyone after them unemailed.
                logger.exception("Could not record an agent volume alert as sent")
                retryable.append(email)

        if retryable:
            raise RetryableEventHandlerError(f"{len(retryable)} agent volume alert(s) failed transiently")
        if terminal:
            raise TerminalEventHandlerError(f"{len(terminal)} agent volume alert(s) cannot be delivered")

    @staticmethod
    def _message(payload: dict, *, agent_name: str, organization_name: str) -> tuple[str, str]:
        used = int(payload["used_bytes"])
        size = used + int(payload["available_bytes"])
        percent = round(float(payload["used_ratio"]) * 100)
        if payload["level"] != "critical":
            # Rounding must not make a warning read as the critical level's 90%.
            percent = min(percent, 89)
        headline = (
            f"{agent_name} is almost out of storage"
            if payload["level"] == "critical"
            else f"{agent_name} is running low on storage"
        )
        body = (
            f"{agent_name} in {organization_name} has used {percent}% of its storage "
            f"({_format_size(used)} of {_format_size(size)}). Once it's full, {agent_name} can't save "
            "anything new. You can give it more storage in its settings."
        )
        return headline, body
