"""Read models for the Platform Usage page: what each Organization spent, bought and
has left, and what the Organizations each user owns spent.

Everything here is Platform Oversight Data (Organization and user details, cost and
credit aggregates); no conversation content or chat-platform identity is read. See
docs/features/platform-usage.md.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel

from api.domains.platform_admin.models import StatsPeriod, StatsWindow


def previous_start(window: StatsWindow) -> datetime:
    """The start of the window of the same length just before `window`, or the earliest
    instant there is when that would fall before it."""
    try:
        return window.start - (window.end - window.start)
    except OverflowError:
        return datetime.min.replace(tzinfo=UTC)


# --- repository results -----------------------------------------------------


@dataclass(frozen=True)
class OrganizationSpendTotals:
    """One Organization's calls, from cost records. `organization_id` None is the
    unattributed bucket."""

    organization_id: UUID | None
    organization_name: str | None
    period_spend: Decimal
    period_calls: int
    total_spend: Decimal
    last_call_at: datetime | None
    # The window of the same length just before the period.
    previous_spend: Decimal = Decimal(0)


@dataclass(frozen=True)
class CreditTotals:
    """One Organization's credit ledger, summed. Each figure is non-negative."""

    purchased_credit: Decimal = Decimal(0)
    gross_paid: Decimal = Decimal(0)
    # Credit refunds and chargebacks took back, less what the payment provider gave back.
    returned_credit: Decimal = Decimal(0)
    period_purchased_credit: Decimal = Decimal(0)
    period_gross_paid: Decimal = Decimal(0)
    period_returned_credit: Decimal = Decimal(0)


@dataclass(frozen=True)
class MonthlyOrganizationSpend:
    """One Organization's spend in one UTC calendar month; `organization_id` None is the
    unattributed bucket."""

    month: datetime
    organization_id: UUID | None
    organization_name: str | None
    spend: Decimal


@dataclass(frozen=True)
class MonthlyAgentSpend:
    month: datetime
    agent_id: UUID | None
    agent_name: str | None
    spend: Decimal


@dataclass(frozen=True)
class OrganizationFacts:
    tier_name: str | None
    live_agents: int
    members: int


@dataclass(frozen=True)
class OrganizationOwner:
    user_id: UUID
    email: str
    full_name: str | None


# --- responses ----------------------------------------------------------------


class OrganizationOwnerRead(BaseModel):
    user_id: UUID
    email: str
    full_name: str | None


class PlatformUsageOrganizationRead(BaseModel):
    organization_id: UUID
    organization_name: str
    # False for an Organization deleted since it spent: its name is the one its cost
    # records captured, and it has no owner, credit or balance any more.
    exists: bool
    is_trial: bool
    on_credit: bool
    owner: OrganizationOwnerRead | None
    period_spend: float
    # Spend in the window of the same length just before the period, to show a change.
    previous_period_spend: float
    period_calls: int
    total_spend: float
    last_activity_at: datetime | None
    # Everything granted: the ledger's sum, the ceiling the balance is counted against.
    # None when the Organization isn't on credit.
    credit_granted_usd: float | None
    # Purchases only: trial credit, a Tier's credit and adjustments are not bought.
    credit_purchased_usd: float
    # What purchases were paid, less refunds and chargebacks; subscription payments are
    # not in the ledger and not included.
    amount_paid_usd: float
    # Credit less spend, as the Organization's Billing page shows it. None when it isn't
    # on credit, or its spend hasn't been observed yet.
    balance_usd: float | None


class OwnedOrganizationRead(BaseModel):
    organization_id: UUID
    organization_name: str


class PlatformUsageOwnerRead(BaseModel):
    """A user, and the spend of the Organizations they own. Not their own spend: calls
    are not attributed to people."""

    user_id: UUID
    email: str
    full_name: str | None
    organizations: list[OwnedOrganizationRead]
    period_spend: float
    previous_period_spend: float
    total_spend: float


class PlatformUsageUnattributedRead(BaseModel):
    """Calls no Organization could be named for, kept apart so the platform total still
    adds up."""

    period_spend: float
    period_calls: int
    total_spend: float


class PlatformUsagePeriodTotals(BaseModel):
    # Every call in the period, the unattributed ones included.
    period_spend: float
    period_calls: int
    credit_sold_usd: float
    amount_paid_usd: float


class PlatformUsageTotalsRead(PlatformUsagePeriodTotals):
    # Today's combined balance of Organizations on credit whose spend is known.
    balance_usd: float
    # The same figures for the window of the same length just before this one, so a
    # change can be read against them.
    previous: PlatformUsagePeriodTotals
    previous_from_date: datetime


class PlatformUsageRead(BaseModel):
    from_date: datetime
    to_date: datetime
    period: StatsPeriod | None
    totals: PlatformUsageTotalsRead
    organizations: list[PlatformUsageOrganizationRead]
    owners: list[PlatformUsageOwnerRead]
    unattributed: PlatformUsageUnattributedRead


class MonthlySpendSeries(BaseModel):
    """One stacked series: a top Organization, everything else (`other`), or spend no
    Organization could be named for (`unattributed`)."""

    key: str
    label: str
    organization_id: UUID | None = None
    # One figure per month, in the order of `PlatformUsageMonthlyRead.months`.
    spend: list[float]


class PlatformUsageMonthlyRead(BaseModel):
    # The first instant of each UTC calendar month, oldest first, ending with the month
    # in progress.
    months: list[datetime]
    totals: list[float]
    series: list[MonthlySpendSeries]


class AgentUsageRead(BaseModel):
    """One Agent's spend in the period. `agent_id` None is spend without an Agent, named
    by its records (Agent Memory, Template checks)."""

    agent_id: UUID | None
    agent_name: str
    period_spend: float
    previous_period_spend: float
    calls: int


class ModelUsageRead(BaseModel):
    model: str
    period_spend: float
    calls: int


class CreditHistoryEntryRead(BaseModel):
    """One change to the Organization's credit. The payment reference and who made the
    change are left out: neither is needed to read usage."""

    kind: str
    credit_usd: float
    amount_paid_usd: float | None
    created_at: datetime


class PlatformUsageOrganizationDetailRead(BaseModel):
    from_date: datetime
    to_date: datetime
    period: StatsPeriod | None
    organization: PlatformUsageOrganizationRead
    created_at: datetime | None
    tier_name: str | None
    live_agents: int
    members: int
    monthly: PlatformUsageMonthlyRead
    agents: list[AgentUsageRead]
    models: list[ModelUsageRead]
    credit_history: list[CreditHistoryEntryRead]
