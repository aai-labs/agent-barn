from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

import sqlalchemy as sa
from injector import inject, singleton
from sqlmodel import Session, col, select

from api.domains.agents.models import Agent
from api.domains.costs.models import CostRecord
from api.domains.organizations.models import CreditGrantKind, Organization, OrganizationCreditGrant
from api.domains.platform_admin.models import StatsWindow
from api.domains.platform_usage.models import (
    CreditTotals,
    MonthlyAgentSpend,
    MonthlyOrganizationSpend,
    OrganizationFacts,
    OrganizationOwner,
    OrganizationSpendTotals,
    previous_start,
)
from api.domains.rbac.catalog import OrganizationRole
from api.domains.tiers.models import Tier
from api.domains.users.models import User
from api.domains.users.organization_users.models import OrganizationUser
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate


def _decimal(value: object) -> Decimal:
    return Decimal(str(value)) if value is not None else Decimal(0)


@inject
@singleton
@dataclass
class PlatformUsageRepository:
    """Cross-Organization reads for the Platform Usage page. Unscoped by design: the
    route's `require_platform_viewer` is the authorization, and a Platform Viewer has
    no Membership to scope by."""

    delegate: PostgresRepositoryDelegate

    def spend_by_organization(
        self, window: StatsWindow, organization_id: UUID | None = None
    ) -> list[OrganizationSpendTotals]:
        """Every Organization that ever spent, the unattributed bucket included, in one
        pass over the cost records: the period's figures, and the window of the same
        length just before it, are filtered aggregates of the same scan as the lifetime
        ones."""
        in_window = sa.and_(col(CostRecord.occurred_at) >= window.start, col(CostRecord.occurred_at) < window.end)
        in_previous = sa.and_(
            col(CostRecord.occurred_at) >= previous_start(window), col(CostRecord.occurred_at) < window.start
        )
        query = sa.select(
            col(CostRecord.organization_id),
            sa.func.max(col(CostRecord.organization_name)),
            sa.func.coalesce(sa.func.sum(col(CostRecord.spend)).filter(in_window), 0),
            sa.func.count().filter(in_window),
            sa.func.coalesce(sa.func.sum(col(CostRecord.spend)), 0),
            sa.func.max(col(CostRecord.occurred_at)),
            sa.func.coalesce(sa.func.sum(col(CostRecord.spend)).filter(in_previous), 0),
        ).group_by(col(CostRecord.organization_id))
        if organization_id is not None:
            query = query.where(col(CostRecord.organization_id) == organization_id)
        with self.delegate.engine.connect() as connection:
            rows = connection.execute(query).all()
        return [
            OrganizationSpendTotals(
                organization_id=row[0],
                organization_name=row[1],
                period_spend=_decimal(row[2]),
                period_calls=int(row[3]),
                total_spend=_decimal(row[4]),
                last_call_at=row[5],
                previous_spend=_decimal(row[6]),
            )
            for row in rows
        ]

    def spend_totals(self, start: datetime, end: datetime) -> tuple[Decimal, int]:
        """Every call's spend and the number of calls in [start, end)."""
        query = sa.select(sa.func.coalesce(sa.func.sum(col(CostRecord.spend)), 0), sa.func.count()).where(
            col(CostRecord.occurred_at) >= start, col(CostRecord.occurred_at) < end
        )
        with self.delegate.engine.connect() as connection:
            row = connection.execute(query).one()
        return _decimal(row[0]), int(row[1])

    def monthly_spend_by_organization(self, since: datetime) -> list[MonthlyOrganizationSpend]:
        """Spend per UTC calendar month and Organization from `since`; months and
        Organizations without calls are absent."""
        month = sa.func.date_trunc("month", sa.func.timezone("UTC", col(CostRecord.occurred_at)))
        query = (
            sa.select(
                # Back to an instant: date_trunc on the UTC wall clock gives a naive time.
                sa.func.timezone("UTC", month).label("month"),
                col(CostRecord.organization_id),
                sa.func.max(col(CostRecord.organization_name)),
                sa.func.coalesce(sa.func.sum(col(CostRecord.spend)), 0),
            )
            .where(col(CostRecord.occurred_at) >= since)
            .group_by(month, col(CostRecord.organization_id))
            # Oldest first, so the name a later month captured is the one a label keeps.
            .order_by(month)
        )
        with self.delegate.engine.connect() as connection:
            rows = connection.execute(query).all()
        return [
            MonthlyOrganizationSpend(
                month=row[0], organization_id=row[1], organization_name=row[2], spend=_decimal(row[3])
            )
            for row in rows
        ]

    def credit_by_organization(
        self, window: StatsWindow, organization_id: UUID | None = None
    ) -> dict[UUID, CreditTotals]:
        """The credit ledger summed per Organization, over its life and within the window."""
        grant = OrganizationCreditGrant
        purchase = col(grant.kind) == CreditGrantKind.PURCHASE
        taken_back = col(grant.kind).in_([CreditGrantKind.REFUND, CreditGrantKind.CHARGEBACK])
        # A failed refund or reinstated dispute is given back as an adjustment keyed by the
        # payment provider's reference; a Platform Administrator's adjustment has none.
        given_back = sa.and_(col(grant.kind) == CreditGrantKind.ADJUSTMENT, col(grant.external_ref).is_not(None))
        in_window = sa.and_(col(grant.created_at) >= window.start, col(grant.created_at) < window.end)

        def total(column, condition):
            return sa.func.coalesce(sa.func.sum(column).filter(condition), 0)

        returned = sa.func.coalesce(sa.func.sum(-col(grant.credit_usd)).filter(taken_back), 0) - total(
            col(grant.credit_usd), given_back
        )
        period_returned = sa.func.coalesce(
            sa.func.sum(-col(grant.credit_usd)).filter(sa.and_(taken_back, in_window)), 0
        ) - total(col(grant.credit_usd), sa.and_(given_back, in_window))
        query = sa.select(
            col(grant.organization_id),
            total(col(grant.credit_usd), purchase),
            total(col(grant.amount_paid_usd), purchase),
            returned,
            total(col(grant.credit_usd), sa.and_(purchase, in_window)),
            total(col(grant.amount_paid_usd), sa.and_(purchase, in_window)),
            period_returned,
        ).group_by(col(grant.organization_id))
        if organization_id is not None:
            query = query.where(col(grant.organization_id) == organization_id)
        with self.delegate.engine.connect() as connection:
            rows = connection.execute(query).all()
        return {
            row[0]: CreditTotals(
                purchased_credit=_decimal(row[1]),
                gross_paid=_decimal(row[2]),
                returned_credit=_decimal(row[3]),
                period_purchased_credit=_decimal(row[4]),
                period_gross_paid=_decimal(row[5]),
                period_returned_credit=_decimal(row[6]),
            )
            for row in rows
        }

    def organizations_with_owners(
        self, organization_id: UUID | None = None
    ) -> list[tuple[Organization, OrganizationOwner | None]]:
        """Every Organization with its Owner, when it has one (deleting a user can leave
        an Organization without)."""
        owner_membership = sa.and_(
            col(OrganizationUser.organization_id) == col(Organization.id),
            col(OrganizationUser.role) == OrganizationRole.OWNER,
        )
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            query = (
                select(Organization, User.id, User.email, User.full_name)
                .outerjoin(OrganizationUser, owner_membership)
                .outerjoin(User, col(User.id) == col(OrganizationUser.user_id))
                .order_by(col(Organization.id))
            )
            if organization_id is not None:
                query = query.where(col(Organization.id) == organization_id)
            rows = session.exec(query).all()
            session.expunge_all()
        return [
            (
                organization,
                OrganizationOwner(user_id=user_id, email=email, full_name=full_name) if user_id is not None else None,
            )
            for organization, user_id, email, full_name in rows
        ]

    def monthly_spend_by_agent(self, organization_id: UUID, since: datetime) -> list[MonthlyAgentSpend]:
        """One Organization's spend per UTC calendar month and Agent from `since`. Calls
        without an Agent (Agent Memory, Template checks) are grouped by the name their
        records captured."""
        month = sa.func.date_trunc("month", sa.func.timezone("UTC", col(CostRecord.occurred_at)))
        unassigned_name = sa.case((col(CostRecord.agent_id).is_(None), col(CostRecord.agent_name)))
        query = (
            sa.select(
                sa.func.timezone("UTC", month).label("month"),
                col(CostRecord.agent_id),
                sa.func.max(col(CostRecord.agent_name)),
                sa.func.coalesce(sa.func.sum(col(CostRecord.spend)), 0),
            )
            .where(col(CostRecord.organization_id) == organization_id, col(CostRecord.occurred_at) >= since)
            .group_by(month, col(CostRecord.agent_id), unassigned_name)
            .order_by(month)
        )
        with self.delegate.engine.connect() as connection:
            rows = connection.execute(query).all()
        return [
            MonthlyAgentSpend(month=row[0], agent_id=row[1], agent_name=row[2], spend=_decimal(row[3])) for row in rows
        ]

    def organization_facts(self, organization_id: UUID) -> OrganizationFacts:
        """Its Tier's name, its live Agents and its Members."""
        live_agents = (
            sa.select(sa.func.count())
            .select_from(Agent)
            .where(col(Agent.organization_id) == organization_id, col(Agent.deleted_at).is_(None))
            .scalar_subquery()
        )
        members = (
            sa.select(sa.func.count())
            .select_from(OrganizationUser)
            .where(col(OrganizationUser.organization_id) == organization_id)
            .scalar_subquery()
        )
        tier = (
            sa.select(col(Tier.name))
            .join(Organization, col(Organization.tier_id) == col(Tier.id))
            .where(col(Organization.id) == organization_id)
            .scalar_subquery()
        )
        with self.delegate.engine.connect() as connection:
            row = connection.execute(sa.select(tier, live_agents, members)).one()
        return OrganizationFacts(tier_name=row[0], live_agents=int(row[1]), members=int(row[2]))
