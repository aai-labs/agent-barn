from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException, status
from injector import inject, singleton

from api.domains.costs.memory_budget import MemoryBudgetAccounting
from api.domains.costs.models import CostFilter
from api.domains.costs.repository import CostRepository
from api.domains.organizations.models import Organization
from api.domains.organizations.repository import OrganizationRepository
from api.domains.platform_admin.models import StatsWindow
from api.domains.platform_usage.models import (
    AgentUsageRead,
    CreditHistoryEntryRead,
    CreditTotals,
    ModelUsageRead,
    MonthlySpendSeries,
    OrganizationOwnerRead,
    OrganizationSpendTotals,
    OwnedOrganizationRead,
    PlatformUsageMonthlyRead,
    PlatformUsageOrganizationDetailRead,
    PlatformUsageOrganizationRead,
    PlatformUsageOwnerRead,
    PlatformUsagePeriodTotals,
    PlatformUsageRead,
    PlatformUsageTotalsRead,
    PlatformUsageUnattributedRead,
    previous_start,
)
from api.domains.platform_usage.repository import PlatformUsageRepository
from api.domains.usage.guard import UsageGuard

_NO_SPEND = OrganizationSpendTotals(
    organization_id=None,
    organization_name=None,
    period_spend=Decimal(0),
    period_calls=0,
    total_spend=Decimal(0),
    last_call_at=None,
)


# How many months the monthly chart covers, and how many Organizations it names.
MONTHS_SHOWN = 12
TOP_ORGANIZATIONS_SHOWN = 5


def month_starts(now: datetime, count: int) -> list[datetime]:
    """The first instant of each of the last `count` UTC calendar months, oldest first,
    ending with the month in progress."""
    year, month = now.year, now.month
    months = []
    for _ in range(count):
        months.append(datetime(year, month, 1, tzinfo=UTC))
        year, month = (year, month - 1) if month > 1 else (year - 1, 12)
    return months[::-1]


def stack_by_month(
    months: list[datetime],
    rows: list[tuple[datetime, str | None, str | None, Decimal]],
    *,
    other_label: str,
    fallback_label: str,
) -> PlatformUsageMonthlyRead:
    """Spend per month as stacked series: the `TOP_ORGANIZATIONS_SHOWN` keys that spent
    most across the months, everything else under `other_label`, and rows without a key
    as the unattributed bucket. Each row is (month, key, label, spend)."""
    index = {month: position for position, month in enumerate(months)}
    by_key: dict[str, Decimal] = {}
    names: dict[str, str] = {}
    for _, key, label, spend in rows:
        if key is not None:
            by_key[key] = by_key.get(key, Decimal(0)) + spend
            # Rows come oldest first, so the newest name a key was recorded under wins.
            names[key] = label or names.get(key, fallback_label)
    top = sorted(by_key, key=lambda key: (-by_key[key], names[key].lower()))
    top = [key for key in top[:TOP_ORGANIZATIONS_SHOWN] if by_key[key] > 0]

    def empty() -> list[float]:
        return [0.0] * len(months)

    series = {key: empty() for key in top}
    other, unattributed, totals = empty(), empty(), empty()
    for month, key, _, spend in rows:
        position = index.get(month.astimezone(UTC))
        if position is None:
            continue
        totals[position] += float(spend)
        if key is None:
            unattributed[position] += float(spend)
        elif key in series:
            series[key][position] += float(spend)
        else:
            other[position] += float(spend)

    def as_uuid(key: str) -> UUID | None:
        try:
            return UUID(key)
        except ValueError:
            return None

    result = [
        MonthlySpendSeries(key=key, label=names[key], organization_id=as_uuid(key), spend=series[key]) for key in top
    ]
    if any(other):
        result.append(MonthlySpendSeries(key="other", label=other_label, spend=other))
    if any(unattributed):
        result.append(MonthlySpendSeries(key="unattributed", label="Unattributed", spend=unattributed))
    return PlatformUsageMonthlyRead(months=months, totals=totals, series=result)


def net_paid(gross_paid: Decimal, returned_credit: Decimal, credit: CreditTotals) -> Decimal:
    """What was paid, less the money behind credit taken back.

    Refund and chargeback grants record the credit taken back, not the money returned. A
    refund takes back the share of a purchase's credit its money bought, so the money is
    that credit at the purchase's price per credit dollar. The ledger doesn't say which
    purchase a refund was for, so the Organization's average price stands in: exact when
    its purchases carried the same fee.
    """
    if credit.purchased_credit <= 0:
        return gross_paid
    return gross_paid - returned_credit * credit.gross_paid / credit.purchased_credit


@inject
@singleton
@dataclass
class PlatformUsageService:
    """The Platform Usage page's figures. Authorization is the route's
    `require_platform_viewer`; nothing here scopes by Membership."""

    repository: PlatformUsageRepository
    outside_team: MemoryBudgetAccounting
    costs: CostRepository
    organizations: OrganizationRepository
    # The Tier is the tiers domain's; its name is read through the guard, as Billing does.
    usage: UsageGuard

    def get_usage(self, window: StatsWindow) -> PlatformUsageRead:
        spend_rows = self.repository.spend_by_organization(window)
        spend = {row.organization_id: row for row in spend_rows if row.organization_id is not None}
        unattributed = next((row for row in spend_rows if row.organization_id is None), _NO_SPEND)
        credit = self.repository.credit_by_organization(window)
        organizations = self.repository.organizations_with_owners()
        uncounted = self.outside_team.spend_outside_team_on_credit([organization for organization, _ in organizations])

        rows: list[PlatformUsageOrganizationRead] = []
        for organization, owner in organizations:
            assert organization.id is not None
            rows.append(
                self._organization_row(
                    organization,
                    owner=OrganizationOwnerRead(**owner.__dict__) if owner else None,
                    spend=spend.pop(organization.id, _NO_SPEND),
                    credit=credit.get(organization.id, CreditTotals()),
                    uncounted=uncounted.get(organization.id),
                )
            )
        # What is left spent for Organizations deleted since: kept, so the rows still add
        # up to the platform total.
        rows.extend(self._deleted_organization_row(row) for row in spend.values())
        rows.sort(key=lambda row: (-row.period_spend, -row.total_spend, row.organization_name.lower()))

        return PlatformUsageRead(
            from_date=window.start,
            to_date=window.end,
            period=window.period,
            totals=PlatformUsageTotalsRead(
                **self._credit_totals(credit).model_dump(exclude={"period_spend", "period_calls"}),
                period_spend=float(sum((row.period_spend for row in spend_rows), Decimal(0))),
                period_calls=sum(row.period_calls for row in spend_rows),
                balance_usd=sum(row.balance_usd for row in rows if row.balance_usd is not None),
                previous=self._previous_totals(window, credit),
                previous_from_date=previous_start(window),
            ),
            organizations=rows,
            owners=self._owners(rows),
            unattributed=PlatformUsageUnattributedRead(
                period_spend=float(unattributed.period_spend),
                period_calls=unattributed.period_calls,
                total_spend=float(unattributed.total_spend),
            ),
        )

    @staticmethod
    def _credit_totals(credit: dict[UUID, CreditTotals], previous: dict[UUID, CreditTotals] | None = None):
        """Credit sold and paid in a window, summed over Organizations. `previous` holds the
        earlier window's figures; the price per credit dollar is always the lifetime one."""
        window = previous if previous is not None else credit
        return PlatformUsagePeriodTotals(
            period_spend=0.0,
            period_calls=0,
            credit_sold_usd=float(sum((row.period_purchased_credit for row in window.values()), Decimal(0))),
            amount_paid_usd=float(
                sum(
                    (
                        net_paid(row.period_gross_paid, row.period_returned_credit, credit.get(key, row))
                        for key, row in window.items()
                    ),
                    Decimal(0),
                )
            ),
        )

    def _previous_totals(self, window: StatsWindow, credit: dict[UUID, CreditTotals]) -> PlatformUsagePeriodTotals:
        """The window of the same length just before this one."""
        previous = StatsWindow(
            start=previous_start(window), end=window.start, period=None, granularity=window.granularity
        )
        spend, calls = self.repository.spend_totals(previous.start, previous.end)
        totals = self._credit_totals(credit, self.repository.credit_by_organization(previous))
        return totals.model_copy(update={"period_spend": float(spend), "period_calls": calls})

    def get_monthly(self, now: datetime | None = None) -> PlatformUsageMonthlyRead:
        """Spend per UTC calendar month, stacked by the Organizations that spent most
        across the months shown, everything else, and the unattributed bucket."""
        months = month_starts(now or datetime.now(UTC), MONTHS_SHOWN)
        rows = self.repository.monthly_spend_by_organization(months[0])
        return stack_by_month(
            months,
            [
                (row.month, str(row.organization_id) if row.organization_id else None, row.organization_name, row.spend)
                for row in rows
            ],
            other_label="Other organizations",
            fallback_label="Organization",
        )

    def get_organization(self, organization_id: UUID, window: StatsWindow) -> PlatformUsageOrganizationDetailRead:
        """One Organization's usage: its row as the Organizations page shows it, its spend
        per month by Agent, per Agent and per model in the period, and its credit history.
        An Organization deleted since it spent is read from its cost records alone."""
        spend_rows = self.repository.spend_by_organization(window, organization_id)
        spend = next(iter(spend_rows), None)
        found = self.repository.organizations_with_owners(organization_id)
        if not found and spend is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")

        if found:
            organization, owner = found[0]
            row = self._organization_row(
                organization,
                owner=OrganizationOwnerRead(**owner.__dict__) if owner else None,
                spend=spend or _NO_SPEND,
                credit=self.repository.credit_by_organization(window, organization_id).get(
                    organization_id, CreditTotals()
                ),
                uncounted=self.outside_team.spend_outside_team_on_credit([organization]).get(organization_id),
            )
            facts = self.repository.organization_facts(organization_id)
            tier = self.usage.summary(organization_id).tier
            grants = self.organizations.list_credit_grants(organization_id)
            created_at = organization.created_at
        else:
            assert spend is not None
            row = self._deleted_organization_row(spend)
            facts, grants, created_at, tier = None, [], None, None

        months = month_starts(datetime.now(UTC), MONTHS_SHOWN)
        monthly = stack_by_month(
            months,
            [
                (
                    entry.month,
                    str(entry.agent_id) if entry.agent_id else f"name:{entry.agent_name or 'Unattributed'}",
                    entry.agent_name,
                    entry.spend,
                )
                for entry in self.repository.monthly_spend_by_agent(organization_id, months[0])
            ],
            other_label="Other agents",
            fallback_label="Agent",
        )

        filters = CostFilter(organization_id=organization_id)
        previous = StatsWindow(
            start=previous_start(window), end=window.start, period=None, granularity=window.granularity
        )
        # An Agent is matched by its id, since its name is captured per call and can change
        # between windows; calls without an Agent are matched by the name they carry.
        before = {
            agent_id if agent_id is not None else name: spent
            for agent_id, name, spent, *_ in self.costs.spend_by_agent(previous, filters, name_spend_without_agent=True)
        }
        agents = [
            AgentUsageRead(
                agent_id=agent_id,
                agent_name=name or "Unattributed",
                period_spend=float(spent),
                previous_period_spend=float(before.get(agent_id if agent_id is not None else name, Decimal(0))),
                calls=calls,
            )
            for agent_id, name, spent, calls, *_ in self.costs.spend_by_agent(
                window, filters, name_spend_without_agent=True
            )
        ]
        models = [
            ModelUsageRead(model=model, period_spend=float(spent), calls=calls)
            for model, spent, _prompt, _completion, calls in self.costs.model_breakdown(window, filters)
        ]
        return PlatformUsageOrganizationDetailRead(
            from_date=window.start,
            to_date=window.end,
            period=window.period,
            organization=row,
            created_at=created_at,
            tier_name=tier.name if tier else None,
            live_agents=facts.live_agents if facts else 0,
            members=facts.members if facts else 0,
            monthly=monthly,
            agents=agents,
            models=models,
            credit_history=[
                CreditHistoryEntryRead(
                    kind=grant.kind.value,
                    credit_usd=float(grant.credit_usd),
                    amount_paid_usd=None if grant.amount_paid_usd is None else float(grant.amount_paid_usd),
                    created_at=grant.created_at,
                )
                for grant in reversed(grants)
            ],
        )

    @staticmethod
    def _organization_row(
        organization: Organization,
        *,
        owner: OrganizationOwnerRead | None,
        spend: OrganizationSpendTotals,
        credit: CreditTotals,
        uncounted: float | None,
    ) -> PlatformUsageOrganizationRead:
        assert organization.id is not None
        on_credit = organization.runs_on_credit
        # As the Billing page reads it: the ceiling (the ledger's sum) less the team's
        # observed spend and what the team doesn't count.
        balance = (
            organization.llm_budget_usd - (organization.llm_spend_usd + (uncounted or 0.0))
            if on_credit and organization.llm_spend_usd is not None
            else None
        )
        return PlatformUsageOrganizationRead(
            organization_id=organization.id,
            organization_name=organization.name,
            exists=True,
            is_trial=organization.is_trial,
            on_credit=on_credit,
            owner=owner,
            period_spend=float(spend.period_spend),
            previous_period_spend=float(spend.previous_spend),
            period_calls=spend.period_calls,
            total_spend=float(spend.total_spend),
            last_activity_at=spend.last_call_at,
            credit_granted_usd=organization.llm_budget_usd if on_credit else None,
            credit_purchased_usd=float(credit.purchased_credit),
            amount_paid_usd=float(net_paid(credit.gross_paid, credit.returned_credit, credit)),
            balance_usd=balance,
        )

    @staticmethod
    def _deleted_organization_row(spend: OrganizationSpendTotals) -> PlatformUsageOrganizationRead:
        assert spend.organization_id is not None
        return PlatformUsageOrganizationRead(
            organization_id=spend.organization_id,
            organization_name=spend.organization_name or "Deleted organization",
            exists=False,
            is_trial=False,
            on_credit=False,
            owner=None,
            period_spend=float(spend.period_spend),
            previous_period_spend=float(spend.previous_spend),
            period_calls=spend.period_calls,
            total_spend=float(spend.total_spend),
            last_activity_at=spend.last_call_at,
            credit_granted_usd=None,
            credit_purchased_usd=0.0,
            amount_paid_usd=0.0,
            balance_usd=None,
        )

    @staticmethod
    def _owners(rows: list[PlatformUsageOrganizationRead]) -> list[PlatformUsageOwnerRead]:
        owners: dict[UUID, PlatformUsageOwnerRead] = {}
        for row in rows:
            if row.owner is None:
                continue
            entry = owners.setdefault(
                row.owner.user_id,
                PlatformUsageOwnerRead(
                    user_id=row.owner.user_id,
                    email=row.owner.email,
                    full_name=row.owner.full_name,
                    organizations=[],
                    period_spend=0.0,
                    previous_period_spend=0.0,
                    total_spend=0.0,
                ),
            )
            entry.organizations.append(
                OwnedOrganizationRead(organization_id=row.organization_id, organization_name=row.organization_name)
            )
            entry.period_spend += row.period_spend
            entry.previous_period_spend += row.previous_period_spend
            entry.total_spend += row.total_spend
        return sorted(owners.values(), key=lambda owner: (-owner.period_spend, -owner.total_spend, owner.email))
