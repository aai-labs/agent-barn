from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

import sqlalchemy as sa
from injector import inject, singleton
from sqlmodel import Session, col, select

from api.domains.communications.agentbarn_telegram_service import AgentBarnTelegramService
from api.domains.events import ActorIdentity, ActorIdentityType, EventDelivery, SubjectIdentity, SubjectIdentityType
from api.domains.events.catalog import EVENT_REGISTRY, MAX_LISTED_DOMAINS, PLATFORM_TRIAL_SETTINGS_CHANGED
from api.domains.events.models import EventScope
from api.domains.events.repository import OutboxMessageRepository
from api.domains.onboarding.exceptions import (
    SignupAllowlistRequired,
    TrialSignupCreditRequired,
    TrialSignupTierRequired,
)
from api.domains.onboarding.models import (
    TRIAL_SETTINGS_SUBJECT_DISPLAY,
    PlatformTrialSettings,
    SignupDomainMode,
    TrialGrant,
    TrialSettingsRead,
    TrialSettingValue,
)
from api.domains.usage.plans import OrganizationPlans, TrialTerms
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate

# Serializes trial settings changes, including creation of the singleton row.
_TRIAL_SETTINGS_LOCK = 732914106
# Serializes sign-ups' check against the cap on active trials.
_TRIAL_ADMISSION_LOCK = 732914107


@inject
@singleton
@dataclass
class TrialSettingsRepository:
    delegate: PostgresRepositoryDelegate
    outbox: OutboxMessageRepository
    plans: OrganizationPlans
    telegram: AgentBarnTelegramService

    def read(self, *, include_signup_availability: bool = False) -> TrialSettingsRead:
        with Session(self.delegate.engine) as session:
            current = self._current(session.get(PlatformTrialSettings, 1), self.plans.trial_terms(session))
        if not include_signup_availability:
            return current
        return current.model_copy(update={"signup_tier_available": self._signup_tier_available(current)})

    def _signup_tier_available(self, current: TrialSettingsRead, *, session: Session | None = None) -> bool:
        return (current.free_tier_offered and self.telegram.is_offered()) or self.plans.paid_signup_available(
            session=session
        )

    @staticmethod
    def _current(row: PlatformTrialSettings | None, terms: TrialTerms | None) -> TrialSettingsRead:
        tier_values = (
            {
                "credit_usd": float(terms.credit_usd),
                "agent_limit": terms.agent_limit,
                "free_tier_offered": terms.offered,
            }
            if terms is not None
            else {}
        )
        if row is None:
            return TrialSettingsRead(**tier_values)
        return TrialSettingsRead(
            self_signup_enabled=row.self_signup_enabled,
            max_active_trials=row.max_active_trials,
            signup_domain_mode=SignupDomainMode(row.signup_domain_mode),
            blocked_domains=list(row.blocked_domains),
            allowed_domains=list(row.allowed_domains),
            refused_domains_may_subscribe=row.refused_domains_may_subscribe,
            updated_at=row.updated_at,
            **tier_values,
        )

    def read_for_signup(self, session: Session) -> TrialSettingsRead:
        """Keep the admitted signup's policy and credit stable until its transaction ends."""
        session.connection().execute(sa.text(f"SELECT pg_advisory_xact_lock_shared({_TRIAL_SETTINGS_LOCK})"))
        return self._current(session.get(PlatformTrialSettings, 1), self.plans.trial_terms(session))

    def lock_trial_admission(self, session: Session) -> None:
        """Held until the caller's transaction ends, so concurrent sign-ups count active
        trials one at a time and cannot overshoot the cap together."""
        session.connection().execute(sa.text(f"SELECT pg_advisory_xact_lock({_TRIAL_ADMISSION_LOCK})"))

    def set_settings(
        self,
        changes: Mapping[str, TrialSettingValue],
        actor_id: UUID,
        actor_display: str,
    ) -> tuple[TrialSettingsRead, list[UUID]]:
        """Store the settings and stage one audit Event per setting that moved, in one
        commit. A setting saved at the value already in force writes nothing. The credit
        and Agent limit are the trial plan's, changed through `OrganizationPlans`."""
        if plan_terms := changes.keys() & {"credit_usd", "agent_limit"}:
            raise ValueError(f"{', '.join(sorted(plan_terms))} belong to the trial's plan")
        with Session(self.delegate.engine) as session:
            session.connection().execute(sa.text(f"SELECT pg_advisory_xact_lock({_TRIAL_SETTINGS_LOCK})"))
            row = session.get(PlatformTrialSettings, 1)
            terms = self.plans.trial_terms(session, for_update=True)
            current = self._current(row, terms)
            if (
                changes.get("self_signup_enabled") is True
                and not current.self_signup_enabled
                and not self._signup_tier_available(current, session=session)
            ):
                raise TrialSignupTierRequired()
            moved = [
                (setting, getattr(current, setting), value)
                for setting, value in changes.items()
                if getattr(current, setting) != value
            ]
            if row and not moved:
                return current, []
            now = datetime.now(UTC)
            stored = current.model_copy(update={**dict(changes), "updated_at": now})
            if stored.self_signup_enabled and stored.credit_usd <= 0:
                raise TrialSignupCreditRequired(
                    "Set a trial credit amount greater than $0 before enabling self-signup."
                )
            if stored.signup_domain_mode is SignupDomainMode.ALLOWLIST and not stored.allowed_domains:
                raise SignupAllowlistRequired()
            session.merge(
                PlatformTrialSettings(
                    id=1,
                    self_signup_enabled=stored.self_signup_enabled,
                    max_active_trials=stored.max_active_trials,
                    signup_domain_mode=stored.signup_domain_mode,
                    blocked_domains=stored.blocked_domains,
                    allowed_domains=stored.allowed_domains,
                    refused_domains_may_subscribe=stored.refused_domains_may_subscribe,
                    updated_at=now,
                    updated_by=actor_id,
                )
            )
            correlation_id = uuid4()
            event_ids = []
            for setting, previous, value in moved:
                event = EVENT_REGISTRY.build_event(
                    event_name=PLATFORM_TRIAL_SETTINGS_CHANGED,
                    schema_version=1,
                    occurred_at=now,
                    event_scope=EventScope.PLATFORM,
                    organization_id=None,
                    actor=ActorIdentity(type=ActorIdentityType.USER, id=actor_id),
                    subject=SubjectIdentity(type=SubjectIdentityType.SYSTEM, id="platform-trial-settings"),
                    correlation_id=correlation_id,
                    payload={
                        "actor_user_id": actor_id,
                        "actor_display": actor_display,
                        "subject_display": TRIAL_SETTINGS_SUBJECT_DISPLAY,
                        "setting": setting,
                        **_change(previous, value),
                    },
                )
                self.outbox.stage(session=session, registry=EVENT_REGISTRY, event=event)
                event_ids.append(event.event_id)
            ids = list(session.exec(select(EventDelivery.id).where(col(EventDelivery.event_id).in_(event_ids))))
            session.commit()
            return stored, ids

    def has_grant(self, email_hash: str, session: Session) -> bool:
        return session.get(TrialGrant, email_hash) is not None

    def record_grant(self, email_hash: str, session: Session) -> None:
        """Staged in the caller's transaction: the trial and its grant commit together."""
        session.add(TrialGrant(email_hash=email_hash, created_at=datetime.now(UTC)))


def _change(previous: TrialSettingValue, current: TrialSettingValue) -> dict[str, object]:
    """A setting's before and after, or, for a domain list, which domains it gained and
    lost: two whole lists can outgrow the Event's payload."""
    if not isinstance(previous, list) or not isinstance(current, list):
        return {"previous": previous, "current": current}
    added = sorted(set(current) - set(previous))
    removed = sorted(set(previous) - set(current))
    return {
        "previous": None,
        "current": None,
        "added": added[:MAX_LISTED_DOMAINS],
        "removed": removed[:MAX_LISTED_DOMAINS],
        "added_count": len(added),
        "removed_count": len(removed),
    }
