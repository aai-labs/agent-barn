"""An Organization's LLM spend limit: setting it, enforcing coverage, and noticing
when it runs out.

Split from OrganizationService, which had grown to hold membership, model
allowlists and this. The two share only the Organization row.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from injector import inject
from sqlmodel import Session

from api.core.config import get_config
from api.domains.agent_memory.key_repository import MemoryKeyRepository
from api.domains.agent_settings.service import AgentSettingsService
from api.domains.agents.key_models import AgentKeyModelService
from api.domains.agents.llm_budget import AgentLlmBudgetService
from api.domains.agents.model_cutoff import SWEEP_ACTOR, AgentModelCutoffService
from api.domains.auth.models import CurrentUserContext
from api.domains.costs.memory_budget import MemoryBudgetAccounting
from api.domains.events import (
    ActorIdentity,
    ActorIdentityType,
    EventDeliveryDispatcher,
    SubjectIdentity,
    SubjectIdentityType,
    resolve_actor_identity,
)
from api.domains.events.catalog import (
    EVENT_REGISTRY,
    ORGANIZATION_LLM_BUDGET_EXHAUSTED,
    ORGANIZATION_LLM_BUDGET_THRESHOLD_REACHED,
)
from api.domains.organizations.exceptions import LlmBudgetAboveCeiling
from api.domains.organizations.lookup import ON_CREDIT_LIMIT_REFUSED
from api.domains.organizations.models import (
    AgentLlmCoverageRead,
    AgentLlmEnrollment,
    CreditGrantCreate,
    CreditGrantKind,
    Organization,
    OrganizationLlmBudgetRead,
    OrganizationLlmBudgetState,
    OrganizationLlmCoverageRead,
    PlatformOrganizationRead,
)
from api.domains.organizations.repository import OrganizationRepository
from api.domains.rbac.catalog import PermissionKey
from api.domains.rbac.policy import PermissionPolicy
from api.infrastructure.crypto import decrypt_token
from api.infrastructure.litellm.client import LiteLLMClient, LiteLLMError, LiteLLMKeyNotFound

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BudgetCrossing:
    """One Organization crossing one threshold, and the row to record it against.

    A dataclass rather than a dict so the row travels openly instead of being
    smuggled in under a key the caller has to remember to remove.
    """

    organization: Organization
    threshold_percent: int
    spend_usd: float
    limit_usd: float
    renews_at: str | None


_RECONCILER = ActorIdentity(type=ActorIdentityType.SYSTEM, id="llm-budget-reconciler")


def _parse_timestamp(value: object) -> datetime | None:
    """LiteLLM returns ISO-8601; a value we cannot parse is stored as unknown rather
    than guessed at."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


@inject
@dataclass
class OrganizationLlmBudgetService:
    organization_repository: OrganizationRepository
    agent_budgets: AgentLlmBudgetService
    agent_key_models: AgentKeyModelService
    agent_cutoff: AgentModelCutoffService
    agent_settings: AgentSettingsService
    litellm: LiteLLMClient
    permission_policy: PermissionPolicy
    event_delivery_dispatcher: EventDeliveryDispatcher
    memory_accounting: MemoryBudgetAccounting
    memory_keys: MemoryKeyRepository

    def _proxy_limit(self, organization: Organization) -> float:
        return max(0.0, organization.effective_llm_budget_usd - self.memory_accounting.spend_outside_team(organization))

    def ensure_memory_team(self, organization: Organization) -> None:
        renewal = self.litellm.apply_team_budget(
            str(organization.id), self._proxy_limit(organization), organization.llm_budget_duration
        )
        self._record_renewal(organization.id, renewal)

    def _litellm_configured(self) -> bool:
        config = get_config()
        return bool(config.litellm_base_url and config.litellm_secret_name)

    def reconcile_llm_budgets(self) -> None:
        """Repair drift between stored budgets and the proxy.

        Best effort by design. A budget is pushed to LiteLLM when an administrator
        sets it, so a failure here delays repair rather than losing a policy — and
        must never stop the API from serving.
        """
        if not self._litellm_configured():
            return
        try:
            self.memory_keys.revoke_pending(self.litellm.revoke_memory_key)
        except Exception as exc:
            logger.warning("Memory key cleanup failed; continuing budget repair: %s", type(exc).__name__)
        policies = self.organization_repository.list_budget_policies()
        failures = 0
        for organization_id, budget, duration in policies:
            # Rows before the proxy, as when a limit is saved: a default Agent limit
            # left above its Organization's by an interrupted request comes down even
            # if the team push below fails.
            try:
                self.agent_settings.lower_default_agent_llm_budget(
                    organization_id, budget, actor=_RECONCILER, actor_display="Spend limit reconciliation"
                )
            except Exception:
                logger.exception("Default Agent limit reconciliation failed for Organization %s", organization_id)
            try:
                self._record_renewal(
                    organization_id,
                    self.litellm.apply_team_budget(
                        str(organization_id), self._proxy_limit(self._organization_or_404(organization_id)), duration
                    ),
                )
            except Exception:
                failures += 1
                logger.exception("LiteLLM budget reconciliation failed for Organization %s", organization_id)
        if failures:
            logger.error("Organization LiteLLM budget reconciliation: %s of %s failed", failures, len(policies))
        else:
            logger.info("Organization LiteLLM budgets reconciled (%s organizations)", len(policies))
        # After the teams: an Agent limit is held beneath its Organization's, so the
        # Organization's must be right first.
        self.agent_budgets.reconcile_key_budgets()
        self.agent_key_models.reconcile()
        self.agent_cutoff.stop_cut_off(None, lambda _: SWEEP_ACTOR, False)

    def apply_healed_spend(self, organization_ids: set[UUID]) -> None:
        """Push the limit of each Organization on credit that healing found spend for:
        its credit less what the proxy never counted, which just went up. Renewing
        limits don't depend on healed spend. Best effort: the reconciler repairs any
        push that fails."""
        if not self._litellm_configured():
            return
        for organization_id in organization_ids:
            organization = self.organization_repository.get(organization_id)
            if organization is None or not organization.runs_on_credit:
                continue
            try:
                self.litellm.apply_team_budget(
                    str(organization_id), self._proxy_limit(organization), organization.llm_budget_duration
                )
            except Exception:
                logger.exception("Applying healed spend failed for Organization %s", organization_id)

    def set_llm_budget(
        self,
        organization_id: UUID,
        budget_usd: float,
        budget_duration: str | None,
        context: CurrentUserContext,
    ) -> PlatformOrganizationRead:
        """Set an Organization's ceiling and mirror it onto its LiteLLM team.

        Lowering the ceiling beneath the Organization's own limit pulls that limit
        down with it, and every Agent limit beneath that in turn: an Organization is
        never bound by a number higher than the platform's. The rows are saved first
        and are authoritative; if the proxy write fails the administrator is told,
        and the stored intent survives for the reconciler to apply.
        """
        self._organization_or_404(organization_id)
        self._store_and_apply(
            organization_id,
            context,
            lambda actor, actor_display: self.organization_repository.set_llm_ceiling_with_event(
                organization_id,
                ceiling_usd=budget_usd,
                # Omitted keeps the configured window: changing only the amount must
                # not silently reschedule the Organization's renewal date.
                window=budget_duration,
                actor=actor,
                actor_display=actor_display,
                reason_if_lowered="Lowered to fit within the platform's spend limit.",
            ),
        )
        return self._platform_read_or_404(organization_id)

    def set_own_llm_budget(
        self, organization_id: UUID, budget_usd: float | None, context: CurrentUserContext
    ) -> OrganizationLlmBudgetRead:
        """The Organization's own limit, beneath the platform's.

        Refused rather than clamped above the ceiling: storing less than was asked
        for would leave the caller believing a number that is not in force. The
        ceiling is checked as it stands when the row is written, not as read here.
        """
        self.permission_policy.require(
            context,
            organization_id,
            PermissionKey.LLM_BUDGET_MANAGE,
            detail="You don't have permission to change this organization's spend limit.",
        )
        organization = self._organization_or_404(organization_id)
        if budget_usd is not None and organization.runs_on_credit:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=ON_CREDIT_LIMIT_REFUSED)
        if budget_usd != organization.llm_own_budget_usd:
            try:
                self._store_and_apply(
                    organization_id,
                    context,
                    lambda actor, actor_display: self.organization_repository.set_own_llm_budget_with_event(
                        organization_id, own_limit_usd=budget_usd, actor=actor, actor_display=actor_display
                    ),
                )
            except LlmBudgetAboveCeiling as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"Your organization's spend limit can't be more than the ${exc.ceiling_usd:,.2f} your plan allows."
                    ),
                ) from exc
        return self.get_organization_llm_budget(organization_id, context)

    def provision_team(self, organization_id: UUID) -> None:
        """Create a new Organization's team with its limit already on it.

        Best effort: the Organization is already committed, key generation provisions
        the team again if this fails, and the reconciler applies the stored limit.
        """
        if not self._litellm_configured():
            return
        organization = self.organization_repository.get(organization_id)
        if organization is None:
            return
        try:
            renews_at = self.litellm.apply_team_budget(
                str(organization_id), self._proxy_limit(organization), organization.llm_budget_duration
            )
        except Exception as exc:
            logger.error(
                "LiteLLM team provisioning deferred for Organization %s (%s)", organization_id, type(exc).__name__
            )
            return
        self._record_renewal(organization_id, renews_at)

    def _store_and_apply(
        self,
        organization_id: UUID,
        context: CurrentUserContext,
        write: Callable[[ActorIdentity, str], tuple[Organization, list[UUID]] | None],
    ) -> None:
        """Write the Organization's limits, then bring everything beneath them in line
        and push the result to the proxy.

        Everything stored comes first — the Organization's row, then the default
        Agent limit and Agent limits it lowered — so a proxy failure can only delay
        enforcement, never leave a stored limit above the one it sits beneath.
        """
        before = self.agent_budgets.key_limits(organization_id)
        actor = resolve_actor_identity(context, organization_id)
        actor_display = context.user.full_name or context.user.email
        result = write(actor, actor_display)
        if result is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Organization {organization_id} not found"
            )
        stored, delivery_ids = result
        if not self._apply_stored(stored, delivery_ids, before=before, actor=actor, actor_display=actor_display):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Spend limit saved, but it could not be applied yet. It will be retried automatically.",
            )

    def grant_credit(
        self, organization_id: UUID, grant: CreditGrantCreate, *, actor: ActorIdentity, actor_display: str
    ) -> bool:
        """Add a grant to an Organization on credit and raise or lower its ceiling to match.

        System-initiated (signup, a payment, a refund), so it checks no permission. A
        grant already applied is not applied again: False. A proxy failure does not
        fail the grant — the ledger is authoritative and the reconciler applies it.
        """
        before = self.agent_budgets.key_limits(organization_id)
        result = self.organization_repository.grant_credit_with_event(
            organization_id, grant, actor=actor, actor_display=actor_display
        )
        if result is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Organization {organization_id} not found"
            )
        if not result.applied:
            return False
        self._apply_stored(
            result.organization, result.delivery_ids, before=before, actor=actor, actor_display=actor_display
        )
        return True

    def open_trial_credit(self, session: Session, organization_id: UUID, credit_usd: Decimal) -> None:
        """Open a new trial's credit ledger with its trial credit, staged in the caller's
        transaction so the trial and its credit commit together."""
        self.organization_repository.record_opening_credit_with_session(
            session, organization_id, CreditGrantKind.TRIAL, credit_usd
        )

    def record_purchase(
        self,
        organization_id: UUID,
        *,
        credit_usd: Decimal,
        amount_paid_usd: Decimal,
        reference: str,
        actor: ActorIdentity,
        actor_display: str,
    ) -> bool:
        """Credit bought with a payment, keyed by the payment's reference."""
        grant = CreditGrantCreate(
            kind=CreditGrantKind.PURCHASE,
            credit_usd=credit_usd,
            amount_paid_usd=amount_paid_usd,
            external_ref=reference,
        )
        return self.grant_credit(organization_id, grant, actor=actor, actor_display=actor_display)

    def take_back_credit(
        self,
        organization_id: UUID,
        *,
        credit_usd: Decimal,
        reference: str,
        chargeback: bool,
        actor: ActorIdentity,
        actor_display: str,
    ) -> bool:
        """Take `credit_usd` back off for a refund, or for a dispute the payer won."""
        grant = CreditGrantCreate(
            kind=CreditGrantKind.CHARGEBACK if chargeback else CreditGrantKind.REFUND,
            credit_usd=-credit_usd,
            external_ref=reference,
        )
        return self.grant_credit(organization_id, grant, actor=actor, actor_display=actor_display)

    def return_credit(
        self, organization_id: UUID, *, credit_usd: Decimal, reference: str, actor: ActorIdentity, actor_display: str
    ) -> bool:
        """Give back credit taken back by a refund that didn't go through or a dispute
        that was won."""
        grant = CreditGrantCreate(kind=CreditGrantKind.ADJUSTMENT, credit_usd=credit_usd, external_ref=reference)
        return self.grant_credit(organization_id, grant, actor=actor, actor_display=actor_display)

    def _apply_stored(
        self,
        stored: Organization,
        delivery_ids: list[UUID],
        *,
        before: dict[UUID, tuple[float, str]],
        actor: ActorIdentity,
        actor_display: str,
    ) -> bool:
        """Bring everything beneath a stored Organization limit in line and push it to the
        proxy. False when the proxy could not be written; the stored limit stands."""
        organization_id = stored.id
        self.event_delivery_dispatcher.enqueue_immediate(delivery_ids)
        self.agent_settings.lower_default_agent_llm_budget(
            organization_id, stored.effective_llm_budget_usd, actor=actor, actor_display=actor_display
        )
        self.agent_budgets.lower_to_fit_organization(organization_id, actor=actor, actor_display=actor_display)

        if self._litellm_configured():
            try:
                renews_at = self.litellm.apply_team_budget(
                    str(organization_id), self._proxy_limit(stored), stored.llm_budget_duration
                )
            except Exception:
                logger.exception("Failed to apply LLM budget for Organization %s", organization_id)
                return False
            self._record_renewal(organization_id, renews_at)
        # Agents follow the Organization: every key whose limit or window moved is
        # rewritten. A key that cannot be updated now is left to the reconciler rather
        # than failing a change that is already saved.
        self.agent_budgets.fit_to_organization(organization_id, before=before, actor=actor, actor_display=actor_display)
        return True

    def _record_renewal(self, organization_id: UUID, renews_at: object) -> None:
        """The team is read whenever its limit is written, so its renewal date is known
        then, not only after the next scheduled refresh. An unreadable date leaves the
        previous one alone."""
        parsed = _parse_timestamp(renews_at)
        if parsed is not None:
            self.organization_repository.set_llm_budget_renews_at(organization_id, parsed)

    def _organization_or_404(self, organization_id: UUID) -> Organization:
        organization = self.organization_repository.get(organization_id)
        if not organization:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Organization {organization_id} not found",
            )
        return organization

    @staticmethod
    def _alert_thresholds() -> list[int]:
        """Deployment-configured. Shared between the alerting pass and the
        Organization's own view so a banner and an email can never disagree about
        what counts as a warning."""
        return get_config().llm_budget_alert_thresholds

    def observed_spend(self, organization_id: UUID) -> float | None:
        """The spend the limit and the Billing balance count, as of the last snapshot: the
        team's, plus what it doesn't count. None until spend has been observed.
        System-initiated, so it checks no permission."""
        organization = self._organization_or_404(organization_id)
        if organization.llm_spend_usd is None:
            return None
        return organization.llm_spend_usd + self.memory_accounting.spend_outside_team(organization)

    def get_organization_llm_budget(
        self, organization_id: UUID, context: CurrentUserContext
    ) -> OrganizationLlmBudgetRead:
        """The Organization's own view of its limit, served from the stored snapshot.

        Deliberately not a live proxy read: this feeds surfaces on ordinary page loads,
        and an external call there would add latency and a failure mode to pages that
        have nothing to do with budgets.
        """
        self.permission_policy.require_organization(
            context,
            organization_id,
            PermissionKey.COST_READ,
            detail="You don't have permission to view organization costs.",
        )
        organization = self._organization_or_404(organization_id)
        limit = organization.effective_llm_budget_usd
        spend = organization.llm_spend_usd
        if spend is not None:
            spend += self.memory_accounting.spend_outside_team(organization)
        observed = spend is not None and organization.llm_spend_observed_at is not None
        if not observed:
            state = OrganizationLlmBudgetState.UNKNOWN
        elif spend >= limit:
            state = OrganizationLlmBudgetState.EXHAUSTED
        elif limit > 0 and spend >= limit * min(self._alert_thresholds()) / 100:
            state = OrganizationLlmBudgetState.WARNING
        else:
            state = OrganizationLlmBudgetState.OK
        return OrganizationLlmBudgetRead(
            state=state,
            limit_usd=limit,
            ceiling_usd=organization.llm_budget_usd,
            own_limit_usd=organization.own_llm_budget_in_force_usd,
            window=organization.llm_budget_duration,
            spend_usd=spend if observed else None,
            renews_at=organization.llm_budget_renews_at,
            can_manage=self.permission_policy.resolve(context, organization_id, PermissionKey.LLM_BUDGET_MANAGE)
            is not None,
        )

    def check_llm_budget_thresholds(self) -> list[BudgetCrossing]:
        """Refresh each capped Organization's spend snapshot and report new crossings.

        Informational only. A limit is enforced by the proxy in the request path; this
        pass exists so a human hears about it, and no polling interval can stop an
        Organization spending past its cap in between runs.
        """
        if not self._litellm_configured():
            return []
        fired: list[BudgetCrossing] = []
        for organization in self.organization_repository.list_capped_organizations():
            try:
                crossings = self._check_one_budget(organization)
            except Exception:
                # One unreadable Organization must not cost every other one its check.
                logger.exception("LLM budget threshold check failed for Organization %s", organization.id)
                continue
            for crossing in crossings:
                # Recorded only once the notification is staged. The other order means
                # a failed publish marks the threshold alerted and it never fires
                # again for this window — the alert is lost, not delayed.
                if not self._publish_budget_crossing(crossing):
                    continue
                crossing.organization.llm_alerted_threshold = crossing.threshold_percent
                self.organization_repository.save(crossing.organization)
                fired.append(crossing)
        if fired:
            logger.info("Organization LLM budget thresholds crossed: %s", len(fired))
        self.agent_budgets.check_llm_budget_thresholds()
        return fired

    def _publish_budget_crossing(self, crossing: BudgetCrossing) -> bool:
        """Staged through the outbox like any other domain event, so a failed
        notification is retried and shows up in the Event Delivery Monitor rather than
        vanishing."""
        organization_id = crossing.organization.id
        event_name = (
            ORGANIZATION_LLM_BUDGET_EXHAUSTED
            if crossing.threshold_percent >= 100
            else ORGANIZATION_LLM_BUDGET_THRESHOLD_REACHED
        )
        try:
            with Session(self.organization_repository.delegate.engine, expire_on_commit=False) as session:
                event = EVENT_REGISTRY.build_event(
                    event_name=event_name,
                    schema_version=1,
                    occurred_at=datetime.now(UTC),
                    organization_id=organization_id,
                    actor=ActorIdentity(type=ActorIdentityType.SYSTEM, id="llm-budget-alerts"),
                    subject=SubjectIdentity(
                        type=SubjectIdentityType.ORGANIZATION,
                        id=organization_id,
                        organization_id=organization_id,
                    ),
                    correlation_id=uuid4(),
                    payload={
                        "organization_id": organization_id,
                        "threshold_percent": crossing.threshold_percent,
                        "spend_usd": crossing.spend_usd,
                        "limit_usd": crossing.limit_usd,
                        "renews_at": crossing.renews_at,
                        "subject_display": crossing.organization.name,
                    },
                )
                self.organization_repository.outbox_repository.stage(
                    session=session, registry=EVENT_REGISTRY, event=event
                )
                delivery_ids = self.organization_repository.outbox_repository.delivery_ids_for_event(
                    session, event.event_id
                )
                session.commit()
            self.event_delivery_dispatcher.enqueue_immediate(delivery_ids)
        except Exception:
            # The snapshot is already saved; the threshold is deliberately left
            # unrecorded so the next pass retries this same crossing.
            logger.exception("Failed to publish LLM budget alert for Organization %s", organization_id)
            return False
        return True

    def _check_one_budget(self, organization: Organization) -> list[BudgetCrossing]:
        status_ = self.litellm.get_team_budget_status(str(organization.id))
        limit = organization.effective_llm_budget_usd
        if status_ is None or status_.get("spend") is None or limit is None:
            # Leave the previous snapshot alone: "we could not read it" is not the same
            # as "nothing has been spent", and overwriting would assert the latter.
            return []

        spend = float(status_["spend"])
        renews_at = status_.get("renews_at")
        organization.llm_spend_usd = spend
        organization.llm_spend_observed_at = datetime.now(UTC)
        organization.llm_budget_renews_at = _parse_timestamp(renews_at)

        spend += self.memory_accounting.spend_outside_team(organization)

        # The key spans the window and the limit, so both a renewal and a limit change
        # re-arm the thresholds rather than leaving the Organization permanently quiet.
        alert_key = f"{renews_at}|{limit}"
        if organization.llm_alert_key != alert_key:
            organization.llm_alert_key = alert_key
            organization.llm_alerted_threshold = None

        reached = [t for t in self._alert_thresholds() if limit > 0 and spend >= limit * t / 100]
        reached = reached or ([100] if limit == 0 else [])
        highest = max(reached, default=None)
        already = organization.llm_alerted_threshold
        fired: list[BudgetCrossing] = []
        if highest is not None and (already is None or highest > already):
            fired.append(
                BudgetCrossing(
                    organization=organization,
                    threshold_percent=highest,
                    spend_usd=spend,
                    limit_usd=limit,
                    renews_at=renews_at,
                )
            )
        self.organization_repository.save(organization)
        return fired

    def get_llm_coverage(self, organization_id: UUID) -> OrganizationLlmCoverageRead:
        """Which of this Organization's Agents a team budget would actually bind.

        Read from the proxy on every call. A cached answer would keep claiming
        coverage after someone detached a key by hand, which is the one lie this
        surface must not tell.
        """
        return self._coverage(organization_id, enroll=False)

    def enroll_llm_keys(self, organization_id: UUID) -> OrganizationLlmCoverageRead:
        """Attach this Organization's existing Agent keys to its LiteLLM team.

        Idempotent, and safe to re-run: keys already in the team are skipped and keys
        in another team are reported rather than moved. Partial success is a normal
        outcome, so the caller gets a census instead of a success flag.
        """
        if not self._litellm_configured():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="LiteLLM is not configured for this deployment",
            )
        try:
            self.litellm.ensure_team_exists(str(organization_id))
        except LiteLLMError as exc:
            # Without a team there is nothing to enroll into, so this is the one
            # failure that stops the whole run rather than landing in the census.
            logger.warning("Cannot enroll Organization %s: its LiteLLM team is unavailable", organization_id)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="The LLM proxy is unreachable, so agents could not be enrolled",
            ) from exc
        return self._coverage(organization_id, enroll=True)

    def _coverage(self, organization_id: UUID, *, enroll: bool) -> OrganizationLlmCoverageRead:
        if not self.organization_repository.get(organization_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Organization {organization_id} not found",
            )
        team_id = str(organization_id)
        config = get_config()
        uncovered: list[AgentLlmCoverageRead] = []
        enrolled = newly_enrolled = 0

        credentials = self.agent_budgets.llm_credentials(organization_id)
        for agent_id, agent_name, encrypted_key in credentials:
            status_, was_enrolled = self._agent_coverage(
                encrypted_key, team_id, config.agent_token_encryption_key, enroll=enroll
            )
            if status_ is AgentLlmEnrollment.ENROLLED:
                enrolled += 1
                newly_enrolled += 1 if was_enrolled else 0
            else:
                uncovered.append(AgentLlmCoverageRead(agent_id=agent_id, agent_name=agent_name, status=status_))
        budget_status = self._team_budget_status(team_id)
        if budget_status.get("spend") is not None:
            budget_status["spend"] += self.memory_accounting.spend_outside_team(
                self._organization_or_404(organization_id)
            )
        return OrganizationLlmCoverageRead(
            total_agents=len(credentials),
            enrolled_agents=enrolled,
            uncovered=uncovered,
            newly_enrolled=newly_enrolled,
            spend_usd=budget_status.get("spend"),
            renews_at=budget_status.get("renews_at"),
        )

    def _team_budget_status(self, team_id: str) -> dict:
        """An unreadable proxy leaves spend unknown. Rendering it as $0 spent is the
        exact defect the cost-tracking rewrite existed to remove."""
        try:
            return self.litellm.get_team_budget_status(team_id) or {}
        except Exception:
            logger.warning("Could not read LiteLLM team spend for %s", team_id)
            return {}

    def _agent_coverage(
        self, encrypted_key: str, team_id: str, encryption_key: str, *, enroll: bool
    ) -> tuple[AgentLlmEnrollment, bool]:
        """Never lets one Agent's failure end the sweep, and never logs the key."""
        try:
            key = decrypt_token(encrypted_key, encryption_key)
        except Exception:
            logger.warning("Could not decrypt the stored LiteLLM key for an Agent in team %s", team_id)
            return AgentLlmEnrollment.UNREADABLE, False
        try:
            current = self.litellm.get_key_team(key)
            if current == team_id:
                return AgentLlmEnrollment.ENROLLED, False
            if current:
                return AgentLlmEnrollment.OTHER_TEAM, False
            if not enroll:
                return AgentLlmEnrollment.UNENROLLED, False
            # The membership was just read above; passing it spares a repeat lookup.
            self.litellm.attach_key_to_team(key, team_id, current_team=current)
            return AgentLlmEnrollment.ENROLLED, True
        except LiteLLMKeyNotFound:
            return AgentLlmEnrollment.UNKNOWN_KEY, False
        except Exception:
            # Deliberately broad. Reading the master key goes through the Kubernetes
            # API, which fails with urllib3 errors rather than LiteLLMError; letting
            # those escape turns an honest "could not check" census into a 500.
            logger.warning("LiteLLM key enrollment check failed for an Agent in team %s", team_id)
            return AgentLlmEnrollment.UNREADABLE, False

    def _platform_read_or_404(self, organization_id: UUID) -> PlatformOrganizationRead:
        organization_read = self.organization_repository.get_platform_read(organization_id)
        if organization_read is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Organization {organization_id} not found",
            )
        return organization_read
