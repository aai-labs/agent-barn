"""The Platform Usage page and the Platform Viewer who may read it.

A Platform Viewer reads `/platform/usage` and nothing else on the platform; a Platform
Administrator reads it too. The page's figures are cross-Organization by design, so the
scenarios seed more than one Organization and expect each to be counted on its own.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from uuid import uuid7

from fastapi import Depends, status
from hamcrest import (
    assert_that,
    close_to,
    contains_exactly,
    equal_to,
    has_entries,
    has_length,
    none,
)
from sqlmodel import Session, select

from api.core.config import Config
from api.domains.auth.utils import require_platform_viewer
from api.domains.costs.memory_budget import MemoryBudgetAccounting
from api.domains.costs.models import CostRecord
from api.domains.costs.repository import CostRepository
from api.domains.events import ActorIdentity, ActorIdentityType
from api.domains.events.catalog import PLATFORM_USER_VIEWER_GRANTED, PLATFORM_USER_VIEWER_REVOKED
from api.domains.organizations.llm_budget_service import OrganizationLlmBudgetService
from api.domains.organizations.models import CreditGrantCreate, CreditGrantKind, OrganizationCreditGrant
from api.domains.organizations.repository import OrganizationRepository
from api.domains.rbac.catalog import OrganizationRole
from api.domains.users.models import User
from api.domains.users.repository import UserRepository
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.integration.test_billing import BILLING, _setup, an_owner_on_credit
from api.tests.integration.test_spend_limits import events_named
from api.tests.steps.agent import there_is_an_agent
from api.tests.steps.cost import cost_records_are_clean, there_are_cost_records
from api.tests.steps.organization import there_is_an_organization, there_is_an_organization_with_user_and_access_token
from api.tests.steps.template import there_is_a_template
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

USAGE = "/api/v1/platform/usage"
VIEWER = "/api/v1/platform/users/{user_id}/platform-viewer"
SYSTEM = ActorIdentity(type=ActorIdentityType.SYSTEM, id="test")


def no_agent():
    """Spend on the page is the Organization's: these scenarios hire no Agent."""

    def step(context):
        context.agent = None

    return step


def _given(*steps) -> list:
    return _setup(cost_records_are_clean(), no_agent(), *steps)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _platform_user(email: str, *, admin: bool = False, viewer: bool = False, attribute: str):
    """A user with platform access and no Membership, whose token is kept on the context
    under `attribute` so the scenario's Organization and owner stay where they were."""

    def step(context):
        organization, user, token = (
            getattr(context, "organization", None),
            getattr(context, "user", None),
            getattr(context, "access_token", None),
        )
        context.organization = None
        there_is_a_user(email=email, is_platform_admin=admin)(context)
        if viewer:
            users = context.injector.get(UserRepository)
            stored = users.get_by_email(email)
            stored.is_platform_viewer = True
            users.save(stored)
        there_is_an_access_token_for_user()(context)
        setattr(context, attribute, context.access_token)
        setattr(context, f"{attribute}_user", context.user)
        context.organization, context.user, context.access_token = organization, user, token

    return step


def a_platform_viewer():
    return _platform_user("viewer@example.com", viewer=True, attribute="viewer_token")


def a_platform_administrator():
    return _platform_user("platform@example.com", admin=True, attribute="admin_token")


def another_organization(name: str, email: str):
    """A second Organization with its own Owner; the scenario's first stays current."""

    def step(context):
        first = (context.organization, context.user, context.access_token)
        context.organization = None
        there_is_an_organization_with_user_and_access_token(name=name, email=email)(context)
        context.second_organization = context.organization
        context.second_owner = context.user
        context.organization, context.user, context.access_token = first

    return step


def grant(context, kind: CreditGrantKind, credit_usd: str, **fields) -> None:
    context.injector.get(OrganizationLlmBudgetService).grant_credit(
        context.organization.id,
        CreditGrantCreate(kind=kind, credit_usd=Decimal(credit_usd), **fields),
        actor=SYSTEM,
        actor_display="Test",
    )


def spend_observed(context, spend_usd: float) -> None:
    organizations = context.injector.get(OrganizationRepository)
    organization = organizations.get(context.organization.id)
    organization.llm_spend_usd = spend_usd
    organization.llm_spend_observed_at = datetime.now(UTC)
    organizations.save(organization)


def row_for(body: dict, organization_id) -> dict:
    return next(row for row in body["organizations"] if row["organization_id"] == str(organization_id))


# --- who may read it -------------------------------------------------------------------


def test_usage_requires_authentication():
    with given(_given()) as context:
        response = context.client.get(USAGE)

    assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


def test_a_user_without_platform_access_is_refused():
    with given(_given(an_owner_on_credit())) as context:
        response = context.client.get(USAGE, headers=_auth(context.access_token))

    assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_a_platform_viewer_reads_usage():
    with given(_given(an_owner_on_credit(), a_platform_viewer())) as context:
        response = context.client.get(USAGE, headers=_auth(context.viewer_token))

    assert_that(response.status_code, equal_to(status.HTTP_200_OK))


def test_a_platform_administrator_reads_usage():
    with given(_given(an_owner_on_credit(), a_platform_administrator())) as context:
        response = context.client.get(USAGE, headers=_auth(context.admin_token))

    assert_that(response.status_code, equal_to(status.HTTP_200_OK))


def test_a_platform_viewer_reads_no_administrator_page():
    with given(_given(an_owner_on_credit(), a_platform_viewer())) as context:
        headers = _auth(context.viewer_token)
        with when("the viewer asks for pages only Platform Administrators read"):
            responses = [
                context.client.get("/api/v1/platform/costs/summary", headers=headers),
                context.client.get("/api/v1/platform/billing/credit-history", headers=headers),
                context.client.get("/api/v1/platform/users", headers=headers),
                context.client.get("/api/v1/platform/organizations", headers=headers),
                context.client.get("/api/v1/platform/settings/billing", headers=headers),
            ]

        with then("each is refused"):
            assert_that([response.status_code for response in responses], equal_to([403] * len(responses)))


def test_a_platform_viewer_changes_nothing_on_the_platform():
    with given(_given(an_owner_on_credit(), a_platform_viewer())) as context:
        headers = _auth(context.viewer_token)
        with when("the viewer tries to grant access and change settings"):
            viewer = context.client.patch(
                VIEWER.format(user_id=context.user.id),
                json={"is_platform_viewer": True, "reason": "sales"},
                headers=headers,
            )
            privilege = context.client.patch(
                f"/api/v1/platform/users/{context.viewer_token_user.id}/platform-privilege",
                json={"is_platform_admin": True, "reason": "promote myself"},
                headers=headers,
            )
            settings = context.client.put(
                "/api/v1/platform/settings/billing",
                json={"min_purchase_usd": 1, "max_purchase_usd": 2, "payments_enabled": False},
                headers=headers,
            )

        with then("every change is refused and nothing is granted"):
            assert_that(
                [viewer.status_code, privilege.status_code, settings.status_code],
                equal_to([403, 403, 403]),
            )
            stored = context.injector.get(UserRepository).get_by_email("owner@example.com")
            assert_that(stored.is_platform_viewer, equal_to(False))


def test_the_current_user_read_says_who_is_a_platform_viewer():
    with given(_given(an_owner_on_credit(), a_platform_viewer())) as context:
        response = context.client.get("/api/v1/auth/me", headers=_auth(context.viewer_token))

    assert_that(response.json(), has_entries(is_platform_viewer=True, is_platform_admin=False))


# --- granting it -------------------------------------------------------------------


def test_a_platform_administrator_makes_a_user_a_platform_viewer():
    with given(_given(an_owner_on_credit(), a_platform_administrator())) as context:
        with when("the administrator grants Platform Viewer with a reason"):
            response = context.client.patch(
                VIEWER.format(user_id=context.user.id),
                json={"is_platform_viewer": True, "reason": "Sales reads usage"},
                headers=_auth(context.admin_token),
            )

        with then("the user is a viewer and the change is audited"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json(), has_entries(is_platform_viewer=True, is_platform_admin=False))
            events = events_named(context, PLATFORM_USER_VIEWER_GRANTED)
            assert_that(events, has_length(1))
            assert_that(events[0].payload, has_entries(reason="Sales reads usage", subject_display="owner@example.com"))


def test_a_platform_administrator_revokes_platform_viewer():
    with given(_given(an_owner_on_credit(), a_platform_viewer(), a_platform_administrator())) as context:
        response = context.client.patch(
            VIEWER.format(user_id=context.viewer_token_user.id),
            json={"is_platform_viewer": False, "reason": "Left sales"},
            headers=_auth(context.admin_token),
        )
        usage = context.client.get(USAGE, headers=_auth(context.viewer_token))

    assert_that(response.json(), has_entries(is_platform_viewer=False))
    assert_that(events_named(context, PLATFORM_USER_VIEWER_REVOKED), has_length(1))
    assert_that(usage.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_granting_platform_viewer_twice_is_a_conflict():
    with given(_given(an_owner_on_credit(), a_platform_viewer(), a_platform_administrator())) as context:
        response = context.client.patch(
            VIEWER.format(user_id=context.viewer_token_user.id),
            json={"is_platform_viewer": True, "reason": "again"},
            headers=_auth(context.admin_token),
        )

    assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_platform_viewer_for_an_unknown_user_is_not_found():
    with given(_given(a_platform_administrator())) as context:
        response = context.client.patch(
            VIEWER.format(user_id=uuid7()),
            json={"is_platform_viewer": True, "reason": "who"},
            headers=_auth(context.admin_token),
        )

    assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_platform_viewer_needs_a_reason():
    with given(_given(an_owner_on_credit(), a_platform_administrator())) as context:
        response = context.client.patch(
            VIEWER.format(user_id=context.user.id),
            json={"is_platform_viewer": True, "reason": "  "},
            headers=_auth(context.admin_token),
        )

    assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))


# --- the figures -------------------------------------------------------------------


def test_spend_is_counted_per_organization_within_and_outside_the_period():
    with given(
        _given(
            an_owner_on_credit(),
            another_organization("Second Organization", "second@example.com"),
            there_are_cost_records(count=2, spend="1.25", without_agent=True),
            there_are_cost_records(spend="4.0", without_agent=True, occurred_at=datetime.now(UTC) - timedelta(days=60)),
            a_platform_viewer(),
        )
    ) as context:
        there_are_cost_records(
            spend="0.5",
            without_agent=True,
            organization_id=context.second_organization.id,
            organization_name=context.second_organization.name,
        )(context)
        body = context.client.get(USAGE, headers=_auth(context.viewer_token)).json()

    first, second = row_for(body, context.organization.id), row_for(body, context.second_organization.id)
    assert_that(first, has_entries(period_spend=2.5, period_calls=2, total_spend=6.5))
    assert_that(second, has_entries(period_spend=0.5, period_calls=1, total_spend=0.5))
    assert_that(body["totals"], has_entries(period_spend=3.0, period_calls=3))


def test_a_custom_period_counts_only_its_calls():
    with given(
        _given(
            an_owner_on_credit(),
            there_are_cost_records(spend="1.0", without_agent=True),
            there_are_cost_records(spend="4.0", without_agent=True, occurred_at=datetime.now(UTC) - timedelta(days=60)),
            a_platform_viewer(),
        )
    ) as context:
        start = (datetime.now(UTC) - timedelta(days=61)).isoformat()
        end = (datetime.now(UTC) - timedelta(days=59)).isoformat()
        body = context.client.get(
            USAGE, params={"from_date": start, "to_date": end}, headers=_auth(context.viewer_token)
        ).json()

    assert_that(row_for(body, context.organization.id), has_entries(period_spend=4.0, total_spend=5.0))
    assert_that(body["period"], none())


def test_unattributed_spend_is_reported_apart_but_counted_in_the_total():
    with given(
        _given(
            an_owner_on_credit(),
            there_are_cost_records(spend="1.0", without_agent=True),
            there_are_cost_records(spend="0.75", unattributed=True),
            a_platform_viewer(),
        )
    ) as context:
        body = context.client.get(USAGE, headers=_auth(context.viewer_token)).json()

    assert_that(body["unattributed"], has_entries(period_spend=0.75, period_calls=1, total_spend=0.75))
    assert_that(body["totals"], has_entries(period_spend=1.75))
    assert_that(body["organizations"], has_length(1))


def test_an_organization_deleted_since_it_spent_keeps_its_row():
    gone = uuid7()
    with given(
        _given(
            an_owner_on_credit(),
            there_are_cost_records(
                spend="2.0", without_agent=True, organization_id=gone, organization_name="Gone Organization"
            ),
            a_platform_viewer(),
        )
    ) as context:
        body = context.client.get(USAGE, headers=_auth(context.viewer_token)).json()

    assert_that(
        row_for(body, gone),
        has_entries(organization_name="Gone Organization", exists=False, owner=none(), period_spend=2.0),
    )


def test_owners_are_credited_with_the_spend_of_the_organizations_they_own():
    with given(
        _given(
            an_owner_on_credit(),
            there_are_cost_records(spend="1.5", without_agent=True),
            another_organization("Second Organization", "second@example.com"),
            a_platform_viewer(),
        )
    ) as context:
        there_are_cost_records(
            spend="0.5",
            without_agent=True,
            organization_id=context.second_organization.id,
            organization_name=context.second_organization.name,
        )(context)
        body = context.client.get(USAGE, headers=_auth(context.viewer_token)).json()

    assert_that(
        [owner["email"] for owner in body["owners"]], contains_exactly("owner@example.com", "second@example.com")
    )
    assert_that(body["owners"][0], has_entries(period_spend=1.5, total_spend=1.5))
    assert_that(
        body["owners"][0]["organizations"],
        contains_exactly(has_entries(organization_id=str(context.organization.id))),
    )


def test_an_owner_of_two_organizations_is_credited_with_both():
    with given(
        _given(
            an_owner_on_credit(),
            there_are_cost_records(spend="1.5", without_agent=True),
            a_platform_viewer(),
        )
    ) as context:
        first = context.organization
        there_is_an_organization(name="Owner's Second Organization", owner_id=context.user.id)(context)
        there_are_cost_records(spend="2.0", without_agent=True)(context)
        context.organization = first
        body = context.client.get(USAGE, headers=_auth(context.viewer_token)).json()

    assert_that(body["owners"], has_length(1))
    assert_that(body["owners"][0], has_entries(period_spend=3.5))
    assert_that(body["owners"][0]["organizations"], has_length(2))


def test_credit_bought_and_paid_follow_the_ledger():
    with given(_given(an_owner_on_credit(), a_platform_viewer())) as context:
        grant(context, CreditGrantKind.PURCHASE, "20", amount_paid_usd=Decimal("21.00"), external_ref="pi_1")
        grant(context, CreditGrantKind.REFUND, "-5", external_ref="re_1")
        body = context.client.get(USAGE, headers=_auth(context.viewer_token)).json()

    with then("the refund takes back its credit's share of what was paid"):
        assert_that(
            row_for(body, context.organization.id),
            has_entries(credit_purchased_usd=20.0, amount_paid_usd=close_to(15.75, 1e-9)),
        )
        assert_that(body["totals"], has_entries(credit_sold_usd=20.0, amount_paid_usd=close_to(15.75, 1e-9)))


def test_a_refund_given_back_is_paid_again():
    with given(_given(an_owner_on_credit(), a_platform_viewer())) as context:
        grant(context, CreditGrantKind.PURCHASE, "20", amount_paid_usd=Decimal("20.00"), external_ref="pi_1")
        grant(context, CreditGrantKind.REFUND, "-5", external_ref="re_1")
        grant(context, CreditGrantKind.ADJUSTMENT, "5", external_ref="re_1:failed")
        body = context.client.get(USAGE, headers=_auth(context.viewer_token)).json()

    assert_that(row_for(body, context.organization.id), has_entries(amount_paid_usd=20.0))


def test_the_balance_matches_the_organizations_billing_page():
    with given(_given(an_owner_on_credit(), a_platform_viewer())) as context:
        grant(context, CreditGrantKind.PURCHASE, "20", amount_paid_usd=Decimal("21.00"), external_ref="pi_1")
        spend_observed(context, 2.5)
        # A cost the team never counted, found by healing, lowers the balance too.
        there_are_cost_records(spend="1.5", without_agent=True, minutes_ago=0, healed_at=datetime.now(UTC))(context)
        billing = context.client.get(
            BILLING.format(organization_id=context.organization.id), headers=_auth(context.access_token)
        ).json()
        body = context.client.get(USAGE, headers=_auth(context.viewer_token)).json()

    with then("both read 30 granted less 2.5 observed and 1.5 healed"):
        assert_that(billing["balance_usd"], close_to(26.0, 1e-9))
        assert_that(row_for(body, context.organization.id)["balance_usd"], close_to(billing["balance_usd"], 1e-9))
        assert_that(body["totals"]["balance_usd"], close_to(26.0, 1e-9))


def test_an_organization_whose_spend_was_never_observed_has_no_balance():
    with given(_given(an_owner_on_credit(), a_platform_viewer())) as context:
        body = context.client.get(USAGE, headers=_auth(context.viewer_token)).json()

    assert_that(row_for(body, context.organization.id), has_entries(on_credit=True, balance_usd=none()))


def test_an_organization_on_a_renewing_limit_has_no_balance():
    with given(
        _given(
            there_is_an_organization_with_user_and_access_token(email="renewing@example.com"),
            a_platform_viewer(),
        )
    ) as context:
        spend_observed(context, 1.0)
        body = context.client.get(USAGE, headers=_auth(context.viewer_token)).json()

    assert_that(
        row_for(body, context.organization.id),
        has_entries(on_credit=False, balance_usd=none(), owner=has_entries(email="renewing@example.com")),
    )


def test_usage_carries_no_chat_identity():
    with given(
        _given(an_owner_on_credit(), there_are_cost_records(without_agent=True), a_platform_viewer())
    ) as context:
        body = context.client.get(USAGE, headers=_auth(context.viewer_token)).json()

    keys = set(row_for(body, context.organization.id)) | set(body["owners"][0])
    assert_that(keys & {"sender_id", "sender_name", "session_key", "channel_id"}, equal_to(set()))


def test_a_platform_viewer_with_a_membership_still_reads_only_platform_usage():
    """A viewer who is also an Organization Member keeps their Membership's access and
    gains nothing else on the platform."""
    with given(_given(an_owner_on_credit())) as context:
        there_is_a_user(email="member-viewer@example.com", role=OrganizationRole.MEMBER)(context)
        delegate = context.injector.get(PostgresRepositoryDelegate)
        with Session(delegate.engine) as session:
            user = session.get(User, context.user.id)
            assert user is not None
            user.is_platform_viewer = True
            session.add(user)
            session.commit()
        there_is_an_access_token_for_user()(context)
        usage = context.client.get(USAGE, headers=_auth(context.access_token))
        users = context.client.get("/api/v1/platform/users", headers=_auth(context.access_token))

    assert_that([usage.status_code, users.status_code], equal_to([200, 403]))


def test_bulk_spend_outside_the_team_matches_each_organizations_own():
    """The page reads healed and legacy memory spend for every Organization on credit at
    once; it must come to what the Billing page reads for each one."""
    legacy_hash = "legacy-memory-key-hash"
    with given(_given(an_owner_on_credit())) as context:
        now = datetime.now(UTC)
        rows = [
            # Legacy shared-key memory, healed or not, counts once, as legacy spend.
            (legacy_hash, True, "0.40", now),
            (legacy_hash, True, "0.10", now),
            # A healed Agent call counts as healed spend.
            ("agent-key-hash", False, "0.25", now),
        ]
        delegate = context.injector.get(PostgresRepositoryDelegate)
        with Session(delegate.engine) as session:
            for index, (key_hash, is_memory, spend, healed_at) in enumerate(rows):
                session.add(
                    CostRecord(
                        request_id=f"gen-bulk-{index}-{uuid7().hex}",
                        litellm_key_hash=key_hash,
                        occurred_at=now,
                        spend=Decimal(spend),
                        model="m",
                        status="success",
                        organization_id=context.organization.id,
                        organization_name=context.organization.name,
                        is_memory=is_memory,
                        healed_at=healed_at if index != 1 else None,
                    )
                )
            session.commit()
        config = cast(Config, SimpleNamespace(memory_cost_key_hashes=frozenset({legacy_hash})))
        accounting = MemoryBudgetAccounting(costs=context.injector.get(CostRepository), config=config)
        organization = context.injector.get(OrganizationRepository).get(context.organization.id)
        one = accounting.spend_outside_team(organization)
        bulk = accounting.spend_outside_team_on_credit([organization])

    assert_that(one, close_to(0.75, 1e-9))
    assert_that(bulk[context.organization.id], close_to(one, 1e-9))


# --- the Overview's monthly chart and changes -------------------------------------

MONTHLY = "/api/v1/platform/usage/monthly"


def _month_start(months_back: int) -> datetime:
    now = datetime.now(UTC)
    year, month = now.year, now.month - months_back
    while month < 1:
        year, month = year - 1, month + 12
    return datetime(year, month, 1, tzinfo=UTC)


def _spent(context, organization_id, name: str, spend: str, occurred_at: datetime) -> None:
    there_are_cost_records(
        spend=spend,
        without_agent=True,
        organization_id=organization_id,
        organization_name=name,
        occurred_at=occurred_at,
    )(context)


def test_monthly_usage_is_refused_to_a_user_without_platform_access():
    with given(_given(an_owner_on_credit())) as context:
        response = context.client.get(MONTHLY, headers=_auth(context.access_token))

    assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_monthly_usage_covers_twelve_months_ending_with_this_one():
    with given(_given(a_platform_viewer())) as context:
        body = context.client.get(MONTHLY, headers=_auth(context.viewer_token)).json()

    assert_that(body["months"], has_length(12))
    assert_that(datetime.fromisoformat(body["months"][-1]), equal_to(_month_start(0)))
    assert_that(datetime.fromisoformat(body["months"][0]), equal_to(_month_start(11)))
    assert_that(body["series"], has_length(0))


def test_monthly_usage_names_the_top_five_and_folds_the_rest_into_other():
    organizations = [uuid7() for _ in range(6)]
    with given(_given(a_platform_viewer())) as context:
        this_month = _month_start(0) + timedelta(hours=1)
        for index, organization_id in enumerate(organizations):
            _spent(context, organization_id, f"Org {index}", str(6 - index), this_month)
        _spent(context, organizations[0], "Org 0", "2.0", _month_start(2) + timedelta(days=3))
        _spent(context, organizations[0], "Org 0", "9.0", _month_start(13))
        there_are_cost_records(spend="0.5", unattributed=True, occurred_at=this_month)(context)
        body = context.client.get(MONTHLY, headers=_auth(context.viewer_token)).json()

    labels = [series["label"] for series in body["series"]]
    assert_that(
        labels, contains_exactly("Org 0", "Org 1", "Org 2", "Org 3", "Org 4", "Other organizations", "Unattributed")
    )
    first = body["series"][0]
    assert_that(first["spend"][-1], close_to(6.0, 1e-9))
    assert_that(first["spend"][-3], close_to(2.0, 1e-9))
    assert_that(body["series"][5]["spend"][-1], close_to(1.0, 1e-9))
    assert_that(body["totals"][-1], close_to(21.5, 1e-9))
    assert_that(sum(body["totals"]), close_to(23.5, 1e-9))


def test_totals_carry_the_window_just_before_for_comparison():
    with given(
        _given(
            an_owner_on_credit(),
            there_are_cost_records(spend="3.0", without_agent=True, occurred_at=datetime.now(UTC) - timedelta(days=5)),
            there_are_cost_records(spend="2.0", without_agent=True, occurred_at=datetime.now(UTC) - timedelta(days=35)),
            a_platform_viewer(),
        )
    ) as context:
        body = context.client.get(USAGE, params={"period": "THIRTY_DAYS"}, headers=_auth(context.viewer_token)).json()

    assert_that(body["totals"], has_entries(period_spend=3.0))
    assert_that(body["totals"]["previous"], has_entries(period_spend=2.0, period_calls=1))


def test_credit_granted_is_reported_for_an_organization_on_credit():
    with given(_given(an_owner_on_credit(), a_platform_viewer())) as context:
        body = context.client.get(USAGE, headers=_auth(context.viewer_token)).json()

    assert_that(row_for(body, context.organization.id), has_entries(credit_granted_usd=10.0))


def test_each_organization_and_owner_carries_its_spend_in_the_window_before():
    with given(
        _given(
            an_owner_on_credit(),
            there_are_cost_records(spend="3.0", without_agent=True, occurred_at=datetime.now(UTC) - timedelta(days=5)),
            there_are_cost_records(spend="2.0", without_agent=True, occurred_at=datetime.now(UTC) - timedelta(days=35)),
            a_platform_viewer(),
        )
    ) as context:
        body = context.client.get(USAGE, params={"period": "THIRTY_DAYS"}, headers=_auth(context.viewer_token)).json()

    assert_that(row_for(body, context.organization.id), has_entries(period_spend=3.0, previous_period_spend=2.0))
    assert_that(body["owners"][0], has_entries(period_spend=3.0, previous_period_spend=2.0))


# --- one Organization ----------------------------------------------------------------

DETAIL = "/api/v1/platform/usage/organizations/{organization_id}"


def test_organization_detail_is_refused_to_a_user_without_platform_access():
    with given(_given(an_owner_on_credit())) as context:
        response = context.client.get(
            DETAIL.format(organization_id=context.organization.id), headers=_auth(context.access_token)
        )

    assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_an_unknown_organization_is_not_found():
    with given(_given(a_platform_viewer())) as context:
        response = context.client.get(DETAIL.format(organization_id=uuid7()), headers=_auth(context.viewer_token))

    assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_organization_detail_reads_its_agents_models_and_facts():
    with given(
        _given(
            an_owner_on_credit(),
            there_is_a_template(),
            there_is_an_agent(name="Sales Agent"),
            there_are_cost_records(count=2, spend="1.5", model="openrouter/a"),
            there_are_cost_records(spend="1.0", model="openrouter/b"),
            there_are_cost_records(spend="2.0", occurred_at=datetime.now(UTC) - timedelta(days=35)),
            there_are_cost_records(spend="0.25", without_agent=True, agent_name="Agent Memory", is_memory=True),
            a_platform_viewer(),
        )
    ) as context:
        body = context.client.get(
            DETAIL.format(organization_id=context.organization.id),
            params={"period": "THIRTY_DAYS"},
            headers=_auth(context.viewer_token),
        ).json()

    assert_that(body["organization"], has_entries(organization_name="Jane's Organization", period_spend=4.25))
    assert_that(body, has_entries(live_agents=1, members=1))
    assert_that(
        body["agents"],
        contains_exactly(
            has_entries(agent_name="Sales Agent", period_spend=4.0, previous_period_spend=2.0, calls=3),
            has_entries(agent_id=none(), agent_name="Agent Memory", period_spend=0.25),
        ),
    )
    assert_that(body["models"][0], has_entries(model="openrouter/a", period_spend=3.0, calls=2))
    assert_that(
        [series["label"] for series in body["monthly"]["series"]], contains_exactly("Sales Agent", "Agent Memory")
    )


def test_organization_detail_lists_credit_newest_first_without_payment_references():
    with given(_given(an_owner_on_credit(), a_platform_viewer())) as context:
        grant(context, CreditGrantKind.PURCHASE, "20", amount_paid_usd=Decimal("21.00"), external_ref="pi_secret")
        body = context.client.get(
            DETAIL.format(organization_id=context.organization.id), headers=_auth(context.viewer_token)
        ).json()

    history = body["credit_history"]
    assert_that([entry["kind"] for entry in history], contains_exactly("purchase", "trial"))
    assert_that(history[0], has_entries(credit_usd=20.0, amount_paid_usd=21.0))
    assert_that("pi_secret" in str(body), equal_to(False))


def test_an_organization_deleted_since_it_spent_has_a_detail_from_its_records():
    gone = uuid7()
    with given(
        _given(
            there_are_cost_records(
                spend="2.0", without_agent=True, organization_id=gone, organization_name="Gone Organization"
            ),
            a_platform_viewer(),
        )
    ) as context:
        body = context.client.get(DETAIL.format(organization_id=gone), headers=_auth(context.viewer_token)).json()

    assert_that(body["organization"], has_entries(organization_name="Gone Organization", exists=False))
    assert_that(body, has_entries(live_agents=0, credit_history=[]))


# --- guards and money rules the first review found untested ----------------------------


def test_the_viewer_guard_refuses_a_write_even_to_a_platform_administrator():
    """No write route uses `require_platform_viewer`; one put behind it by mistake is refused."""
    with given(_given(a_platform_viewer(), a_platform_administrator())) as context:
        subapi = next(route.app for route in context.app.routes if getattr(route, "path", None) == "/api/v1")
        subapi.add_api_route(
            "/platform/usage/test-write",
            lambda _=Depends(require_platform_viewer()): {"written": True},
            methods=["POST"],
        )
        try:
            viewer = context.client.post("/api/v1/platform/usage/test-write", headers=_auth(context.viewer_token))
            admin = context.client.post("/api/v1/platform/usage/test-write", headers=_auth(context.admin_token))
        finally:
            # The app is built per scenario, but leave it as it was all the same.
            subapi.router.routes.pop()

    assert_that([viewer.status_code, admin.status_code], equal_to([403, 403]))


def _backdate_grant(context, external_ref: str, days: int) -> None:
    delegate = context.injector.get(PostgresRepositoryDelegate)
    with Session(delegate.engine) as session:
        grant_row = session.exec(
            select(OrganizationCreditGrant).where(OrganizationCreditGrant.external_ref == external_ref)
        ).one()
        grant_row.created_at = datetime.now(UTC) - timedelta(days=days)
        session.add(grant_row)
        session.commit()


def test_a_platform_administrators_adjustment_is_not_money_paid():
    with given(_given(an_owner_on_credit(), a_platform_viewer())) as context:
        grant(context, CreditGrantKind.PURCHASE, "20", amount_paid_usd=Decimal("21.00"), external_ref="pi_1")
        grant(context, CreditGrantKind.ADJUSTMENT, "5")
        body = context.client.get(USAGE, headers=_auth(context.viewer_token)).json()

    assert_that(row_for(body, context.organization.id), has_entries(amount_paid_usd=21.0))


def test_a_give_back_outside_the_period_does_not_move_the_periods_amount_paid():
    with given(_given(an_owner_on_credit(), a_platform_viewer())) as context:
        grant(context, CreditGrantKind.PURCHASE, "20", amount_paid_usd=Decimal("20.00"), external_ref="pi_1")
        grant(context, CreditGrantKind.REFUND, "-5", external_ref="re_1")
        grant(context, CreditGrantKind.ADJUSTMENT, "5", external_ref="re_1:failed")
        _backdate_grant(context, "re_1:failed", 60)
        body = context.client.get(USAGE, params={"period": "THIRTY_DAYS"}, headers=_auth(context.viewer_token)).json()

    assert_that(body["totals"], has_entries(amount_paid_usd=close_to(15.0, 1e-9)))
    assert_that(row_for(body, context.organization.id), has_entries(amount_paid_usd=close_to(20.0, 1e-9)))


def test_a_refund_in_the_period_is_priced_at_the_organizations_average_not_the_periods():
    with given(_given(an_owner_on_credit(), a_platform_viewer())) as context:
        grant(context, CreditGrantKind.PURCHASE, "20", amount_paid_usd=Decimal("21.00"), external_ref="pi_1")
        _backdate_grant(context, "pi_1", 60)
        grant(context, CreditGrantKind.PURCHASE, "10", amount_paid_usd=Decimal("12.00"), external_ref="pi_2")
        grant(context, CreditGrantKind.REFUND, "-5", external_ref="re_1")
        body = context.client.get(USAGE, params={"period": "THIRTY_DAYS"}, headers=_auth(context.viewer_token)).json()

    with then("the refund's money is 5 credit at the lifetime 33/30, taken from the period's 12 paid"):
        assert_that(body["totals"], has_entries(credit_sold_usd=10.0, amount_paid_usd=close_to(6.5, 1e-9)))
        assert_that(row_for(body, context.organization.id), has_entries(amount_paid_usd=close_to(27.5, 1e-9)))


def test_healed_spend_from_before_the_organization_began_is_not_counted_in_bulk_or_alone():
    with given(_given(an_owner_on_credit())) as context:
        before = datetime.now(UTC) - timedelta(days=1)
        there_are_cost_records(spend="0.75", without_agent=True, occurred_at=before, healed_at=datetime.now(UTC))(
            context
        )
        accounting = context.injector.get(MemoryBudgetAccounting)
        organization = context.injector.get(OrganizationRepository).get(context.organization.id)
        one = accounting.spend_outside_team(organization)
        bulk = accounting.spend_outside_team_on_credit([organization])

    assert_that([one, bulk[context.organization.id]], equal_to([0.0, 0.0]))


def test_a_renamed_agent_keeps_its_spend_from_the_window_before():
    with given(
        _given(
            an_owner_on_credit(),
            there_is_a_template(),
            there_is_an_agent(name="Beta"),
            there_are_cost_records(spend="1.0"),
            a_platform_viewer(),
        )
    ) as context:
        there_are_cost_records(spend="2.0", agent_name="Alpha", occurred_at=datetime.now(UTC) - timedelta(days=35))(
            context
        )
        body = context.client.get(
            DETAIL.format(organization_id=context.organization.id),
            params={"period": "THIRTY_DAYS"},
            headers=_auth(context.viewer_token),
        ).json()

    assert_that(body["agents"], contains_exactly(has_entries(agent_name="Beta", previous_period_spend=2.0)))


def test_a_range_reaching_the_earliest_dates_is_answered():
    with given(_given(a_platform_viewer())) as context:
        response = context.client.get(
            USAGE,
            params={"from_date": "0001-06-01T00:00:00+00:00", "to_date": "0050-01-01T00:00:00+00:00"},
            headers=_auth(context.viewer_token),
        )

    assert_that(response.status_code, equal_to(status.HTTP_200_OK))
