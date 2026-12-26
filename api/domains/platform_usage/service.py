from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from injector import inject, singleton

from api.domains.costs.memory_budget import MemoryBudgetAccounting
from api.domains.organizations.models import Organization
from api.domains.platform_admin.models import StatsWindow
from api.domains.platform_usage.models import (
    CreditTotals,
    OrganizationOwnerRead,
    OrganizationSpendTotals,
    OwnedOrganizationRead,
    PlatformUsageOrganizationRead,
    PlatformUsageOwnerRead,
    PlatformUsageRead,
    PlatformUsageTotalsRead,
    PlatformUsageUnattributedRead,
)
from api.domains.platform_usage.repository import PlatformUsageRepository

_NO_SPEND = OrganizationSpendTotals(
    organization_id=None,
    organization_name=None,
    period_spend=Decimal(0),
    period_calls=0,
    total_spend=Decimal(0),
    last_call_at=None,
)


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
                period_spend=float(sum((row.period_spend for row in spend_rows), Decimal(0))),
                period_calls=sum(row.period_calls for row in spend_rows),
                credit_sold_usd=float(sum((row.period_purchased_credit for row in credit.values()), Decimal(0))),
                amount_paid_usd=float(
                    sum(
                        (net_paid(row.period_gross_paid, row.period_returned_credit, row) for row in credit.values()),
                        Decimal(0),
                    )
                ),
                balance_usd=sum(row.balance_usd for row in rows if row.balance_usd is not None),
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
            period_calls=spend.period_calls,
            total_spend=float(spend.total_spend),
            last_activity_at=spend.last_call_at,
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
            period_calls=spend.period_calls,
            total_spend=float(spend.total_spend),
            last_activity_at=spend.last_call_at,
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
                    total_spend=0.0,
                ),
            )
            entry.organizations.append(
                OwnedOrganizationRead(organization_id=row.organization_id, organization_name=row.organization_name)
            )
            entry.period_spend += row.period_spend
            entry.total_spend += row.total_spend
        return sorted(owners.values(), key=lambda owner: (-owner.period_spend, -owner.total_spend, owner.email))
