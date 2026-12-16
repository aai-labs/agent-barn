import logging
import os
import traceback
from dataclasses import dataclass
from datetime import UTC, datetime

from injector import inject, singleton
from jinja2 import Template
from mjml import mjml_to_html

from api.core.config import Config
from api.infrastructure.email.client import EmailClient
from api.infrastructure.email.exceptions import (
    EmailRenderingException,
    TerminalEmailSendingException,
)
from api.infrastructure.email.models import Email, EmailTemplate, EmailTemplateAttribute

logger = logging.getLogger(__name__)


def _days(days: int | None) -> str:
    return "1 day" if days == 1 else f"{days} days"


@singleton
@inject
@dataclass
class EmailService:
    config: Config
    client: EmailClient

    def _email_enabled_or_log(self, action: str, receiver_email: str) -> bool:
        if self.config.is_email_delivery_enabled:
            return True

        logger.error(
            "Email delivery is disabled: action=%s recipient=%s reason=%s",
            action,
            receiver_email,
            "CLOUDFLARE_ACCOUNT_ID, CLOUDFLARE_API_TOKEN or SENDER_EMAIL is missing",
        )
        return False

    def create_email(self, email_template: EmailTemplate) -> Email:
        mjml_template = read_template(email_template.file_name)
        # autoescape so user-supplied values (user_name from owner_name/full_name) can't
        # inject markup into the email body. URLs are the only other injected values and
        # HTML-escaping them (& -> &amp;) is correct inside href attributes.
        template = Template(mjml_template, autoescape=True)

        data = {}
        for attribute in email_template.attributes:
            data[attribute.name] = attribute.value
        data["current_year"] = datetime.now(UTC).year

        mjml = template.render(data)
        html = self.render(mjml=mjml)

        return Email(
            to_email=email_template.receiver_email,
            subject=email_template.subject,
            html_part=html,
            from_name=self.config.email_from_name,
        )

    def render(self, mjml):
        try:
            result = mjml_to_html(mjml)
        except Exception:
            raise EmailRenderingException("MJML rendering failed", email="")

        return result.html

    def send(self, email: Email):
        if not self._email_enabled_or_log(action="send", receiver_email=email.to_email):
            return False

        try:
            self.client.send(email)
            return True
        except Exception:
            msg = "Unable to send email"
            logger.error(f"{msg} : {traceback.format_exc()}")
            return False

    def send_password_reset_email(
        self,
        receiver_email: str,
        password_reset_link: str,
        receiver_name: str | None = None,
    ):
        if not self._email_enabled_or_log(
            action="send_password_reset_email",
            receiver_email=receiver_email,
        ):
            return False

        try:
            email_template = EmailTemplate(
                file_name="password-reset-template.mjml",
                subject="Reset your password",
                receiver_name=receiver_name,
                receiver_email=receiver_email,
                attributes=[
                    EmailTemplateAttribute(
                        name="user_name",
                        value=receiver_name or receiver_email,
                    ),
                    EmailTemplateAttribute(
                        name="password_reset_link",
                        value=password_reset_link,
                    ),
                ],
            )

            email = self.create_email(email_template)
            self.client.send(email)
            return True
        except Exception:
            msg = f"Unable to send password reset email to {receiver_email}"
            logger.error(f"{msg} : {traceback.format_exc()}")
            return False

    def send_user_invite_email(
        self,
        receiver_email: str,
        set_password_link: str,
        receiver_name: str | None = None,
    ):
        if not self._email_enabled_or_log(
            action="send_user_invite_email",
            receiver_email=receiver_email,
        ):
            return False

        try:
            email_template = EmailTemplate(
                file_name="user-invite-template.mjml",
                subject="You are invited!",
                receiver_name=receiver_name,
                receiver_email=receiver_email,
                attributes=[
                    EmailTemplateAttribute(
                        name="user_name",
                        value=receiver_name or receiver_email,
                    ),
                    EmailTemplateAttribute(
                        name="set_password_link",
                        value=set_password_link,
                    ),
                ],
            )

            email = self.create_email(email_template)
            self.client.send(email)
            return True
        except Exception:
            msg = f"Unable to send account invite email to {receiver_email}"
            logger.error(f"{msg} : {traceback.format_exc()}")
            return False

    def send_email_verification_email(
        self,
        receiver_email: str,
        verification_link: str,
        receiver_name: str | None = None,
    ):
        if not self._email_enabled_or_log(
            action="send_email_verification_email",
            receiver_email=receiver_email,
        ):
            return False

        try:
            email_template = EmailTemplate(
                file_name="email-verification-template.mjml",
                subject="Verify your email",
                receiver_name=receiver_name,
                receiver_email=receiver_email,
                attributes=[
                    EmailTemplateAttribute(
                        name="user_name",
                        value=receiver_name or receiver_email,
                    ),
                    EmailTemplateAttribute(
                        name="verification_link",
                        value=verification_link,
                    ),
                ],
            )

            email = self.create_email(email_template)
            self.client.send(email)
            return True
        except Exception:
            msg = f"Unable to send verification email to {receiver_email}"
            logger.error(f"{msg} : {traceback.format_exc()}")
            return False

    def send_agent_lifecycle_email(
        self,
        *,
        receiver_email: str,
        receiver_name: str | None,
        agent_name: str,
        lifecycle_action: str,
        idle_days: int | None = None,
        link: str | None = None,
    ) -> None:
        """`idle_days` marks a stop made by idle autostop: the email says why, and that the Agent
        answers nothing until someone starts it again at `link`.

        Unlike the other send methods this propagates `EmailSendingException` rather than
        swallowing it. `AgentLifecycleEmailHandler` runs under the delivery framework and
        needs the retryable/terminal distinction to pick its retry behaviour; collapsing
        every failure to `False` made it retry payload errors that can never succeed."""
        if not self._email_enabled_or_log(
            action="send_agent_lifecycle_email",
            receiver_email=receiver_email,
        ):
            # Delivery disabled is a documented no-op (see helm values.yaml), not a failure.
            # Raising here would dead-letter every lifecycle event on mail-less environments.
            return

        email_template = EmailTemplate(
            file_name="agent-lifecycle-template.mjml",
            subject=(
                f"Agent {agent_name} stopped after {_days(idle_days)} unused"
                if idle_days is not None
                else f"Agent {agent_name} {lifecycle_action}"
            ),
            receiver_name=receiver_name,
            receiver_email=receiver_email,
            attributes=[
                EmailTemplateAttribute(name="user_name", value=receiver_name or receiver_email),
                EmailTemplateAttribute(name="agent_name", value=agent_name),
                EmailTemplateAttribute(name="lifecycle_action", value=lifecycle_action),
                EmailTemplateAttribute(name="idle_window", value=_days(idle_days) if idle_days is not None else ""),
                EmailTemplateAttribute(name="link", value=link or ""),
            ],
        )
        try:
            email = self.create_email(email_template)
        except Exception as e:
            logger.error(
                f"Unable to build agent lifecycle email for {receiver_email} "
                f"from {email_template.file_name} : {traceback.format_exc()}"
            )
            raise TerminalEmailSendingException(str(e), email=receiver_email) from e

        self.client.send(email)

    def send_organization_budget_email(
        self,
        *,
        receiver_email: str,
        receiver_name: str | None,
        organization_name: str,
        headline: str,
        body: str,
        reason: str,
    ) -> None:
        """Propagates EmailSendingException like the lifecycle send: the handler runs
        under the delivery framework and needs the retryable/terminal distinction."""
        if not self._email_enabled_or_log(
            action="send_organization_budget_email",
            receiver_email=receiver_email,
        ):
            # Delivery disabled is a documented no-op, not a failure — raising would
            # dead-letter every budget notification on mail-less environments.
            return

        email_template = EmailTemplate(
            file_name="organization-budget-template.mjml",
            subject=headline,
            receiver_name=receiver_name,
            receiver_email=receiver_email,
            attributes=[
                EmailTemplateAttribute(name="user_name", value=receiver_name or receiver_email),
                EmailTemplateAttribute(name="organization_name", value=organization_name),
                EmailTemplateAttribute(name="headline", value=headline),
                EmailTemplateAttribute(name="body", value=body),
                EmailTemplateAttribute(name="reason", value=reason),
            ],
        )
        try:
            email = self.create_email(email_template)
        except Exception as e:
            logger.error(
                f"Unable to build organization budget email for {receiver_email} "
                f"from {email_template.file_name} : {traceback.format_exc()}"
            )
            raise TerminalEmailSendingException(str(e), email=receiver_email) from e

        self.client.send(email)

    def send_agent_failure_email(
        self,
        *,
        receiver_email: str,
        receiver_name: str | None,
        headline: str,
        body: str,
        link: str | None,
        reason: str,
    ) -> None:
        if not self._email_enabled_or_log(
            action="send_agent_failure_email",
            receiver_email=receiver_email,
        ):
            return

        email_template = EmailTemplate(
            file_name="agent-failure-template.mjml",
            subject=headline,
            receiver_name=receiver_name,
            receiver_email=receiver_email,
            attributes=[
                EmailTemplateAttribute(name="user_name", value=receiver_name or receiver_email),
                EmailTemplateAttribute(name="headline", value=headline),
                EmailTemplateAttribute(name="body", value=body),
                EmailTemplateAttribute(name="link", value=link or ""),
                EmailTemplateAttribute(name="reason", value=reason),
            ],
        )
        try:
            email = self.create_email(email_template)
        except Exception as e:
            logger.error(
                f"Unable to build agent failure email for {receiver_email} "
                f"from {email_template.file_name} : {traceback.format_exc()}"
            )
            raise TerminalEmailSendingException(str(e), email=receiver_email) from e

        self.client.send(email)

    def send_agent_volume_email(
        self,
        *,
        receiver_email: str,
        receiver_name: str | None,
        agent_name: str,
        headline: str,
        body: str,
        link: str,
        reason: str,
    ) -> None:
        """Propagates EmailSendingException like the lifecycle send: the handler runs
        under the delivery framework and needs the retryable/terminal distinction."""
        if not self._email_enabled_or_log(
            action="send_agent_volume_email",
            receiver_email=receiver_email,
        ):
            # Delivery disabled is a documented no-op, not a failure — raising would
            # dead-letter every alert on mail-less environments.
            return

        email_template = EmailTemplate(
            file_name="agent-volume-template.mjml",
            subject=headline,
            receiver_name=receiver_name,
            receiver_email=receiver_email,
            attributes=[
                EmailTemplateAttribute(name="user_name", value=receiver_name or receiver_email),
                EmailTemplateAttribute(name="agent_name", value=agent_name),
                EmailTemplateAttribute(name="headline", value=headline),
                EmailTemplateAttribute(name="body", value=body),
                EmailTemplateAttribute(name="link", value=link),
                EmailTemplateAttribute(name="reason", value=reason),
            ],
        )
        try:
            email = self.create_email(email_template)
        except Exception as e:
            logger.error(
                f"Unable to build agent volume email for {receiver_email} "
                f"from {email_template.file_name} : {traceback.format_exc()}"
            )
            raise TerminalEmailSendingException(str(e), email=receiver_email) from e

        self.client.send(email)

    def send_platform_volume_email(
        self,
        *,
        receiver_email: str,
        receiver_name: str | None,
        headline: str,
        body: str,
        link: str,
        reason: str,
    ) -> None:
        """Propagates EmailSendingException like the lifecycle send: the handler runs
        under the delivery framework and needs the retryable/terminal distinction."""
        if not self._email_enabled_or_log(
            action="send_platform_volume_email",
            receiver_email=receiver_email,
        ):
            # Delivery disabled is a documented no-op, not a failure.
            return

        email_template = EmailTemplate(
            file_name="platform-volume-template.mjml",
            subject=headline,
            receiver_name=receiver_name,
            receiver_email=receiver_email,
            attributes=[
                EmailTemplateAttribute(name="user_name", value=receiver_name or receiver_email),
                EmailTemplateAttribute(name="headline", value=headline),
                EmailTemplateAttribute(name="body", value=body),
                EmailTemplateAttribute(name="link", value=link),
                EmailTemplateAttribute(name="reason", value=reason),
            ],
        )
        try:
            email = self.create_email(email_template)
        except Exception as e:
            logger.error(
                f"Unable to build platform volume email for {receiver_email} "
                f"from {email_template.file_name} : {traceback.format_exc()}"
            )
            raise TerminalEmailSendingException(str(e), email=receiver_email) from e

        self.client.send(email)

    def send_anomaly_alert_email(
        self,
        *,
        receiver_email: str,
        receiver_name: str | None,
        agent_name: str,
        items: list[dict[str, str]],
        link: str,
        reason: str,
        stopping: str | None = None,
    ) -> None:
        """Propagates EmailSendingException like the lifecycle send: the handler runs
        under the delivery framework and needs the retryable/terminal distinction.
        Each item has `what`, `detail` and `classification`. `stopping`, when given, says
        the Agent is being stopped."""
        if not self._email_enabled_or_log(
            action="send_anomaly_alert_email",
            receiver_email=receiver_email,
        ):
            # Delivery disabled is a documented no-op, not a failure — raising would
            # dead-letter every alert on mail-less environments.
            return

        headline = f"Unusual activity from {agent_name}"
        email_template = EmailTemplate(
            file_name="anomaly-alert-template.mjml",
            subject=headline,
            receiver_name=receiver_name,
            receiver_email=receiver_email,
            attributes=[
                EmailTemplateAttribute(name="user_name", value=receiver_name or receiver_email),
                EmailTemplateAttribute(name="headline", value=headline),
                EmailTemplateAttribute(name="agent_name", value=agent_name),
                EmailTemplateAttribute(name="items", value=items),
                EmailTemplateAttribute(name="link", value=link),
                EmailTemplateAttribute(name="reason", value=reason),
                EmailTemplateAttribute(name="stopping", value=stopping or ""),
            ],
        )
        try:
            email = self.create_email(email_template)
        except Exception as e:
            logger.error(
                f"Unable to build anomaly alert email for {receiver_email} "
                f"from {email_template.file_name} : {traceback.format_exc()}"
            )
            raise TerminalEmailSendingException(str(e), email=receiver_email) from e

        self.client.send(email)

    def send_user_deletion_email(
        self,
        receiver_email: str,
        receiver_name: str | None = None,
    ):
        if not self._email_enabled_or_log(
            action="send_user_deletion_email",
            receiver_email=receiver_email,
        ):
            return False

        try:
            email_template = EmailTemplate(
                file_name="user-deletion-template.mjml",
                subject="Your account has been deleted.",
                receiver_name=receiver_name,
                receiver_email=receiver_email,
                attributes=[
                    EmailTemplateAttribute(
                        name="user_name",
                        value=receiver_name or receiver_email,
                    ),
                ],
            )

            email = self.create_email(email_template)
            self.client.send(email)
            return True
        except Exception:
            msg = f"Unable to send account deletion email to {receiver_email}"
            logger.error(f"{msg} : {traceback.format_exc()}")
            return False


def read_template(template_filename):
    filename = os.path.join(
        os.path.dirname(__file__),
        "templates",
        template_filename,
    )

    with open(filename, "r", encoding="utf-8") as f:
        content = f.read()
        return content
