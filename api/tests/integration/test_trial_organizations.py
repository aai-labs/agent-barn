"""Trial Organizations (AF-368): a self-signed-up user gets one trial Organization with one
Agent, and creates no others, until a Platform Administrator ends the trial."""

import threading
from datetime import UTC, datetime
from uuid import UUID, uuid7

from fastapi import status
from hamcrest import assert_that, contains_string, equal_to, has_entries, has_length, not_none
from sqlmodel import Session, select

from api.domains.agents.exceptions import AgentLimitReached
from api.domains.agents.models import Agent, AgentType
from api.domains.agents.repository import AgentRepository
from api.domains.events import ActorIdentity, ActorIdentityType
from api.domains.events.catalog import ORGANIZATION_TRIAL_ENDED
from api.domains.events.models import OutboxMessage
from api.domains.onboarding.models import TrialGrant
from api.domains.onboarding.repository import TrialSettingsRepository
from api.domains.onboarding.settings_service import TrialSettingsService
from api.domains.organizations.models import CreditGrantKind
from api.domains.organizations.repository import OrganizationRepository
from api.domains.users.organization_users.models import OrganizationRole
from api.domains.users.repository import UserRepository
from api.infrastructure.litellm.client import ONE_OFF_BUDGET_WINDOW, LiteLLMClient, LiteLLMError
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector, set_env_variable
from api.tests.steps.agent import TEST_ENCRYPTION_KEY, MockK8sModule, MockLiteLLMModule, use_org_for_auth
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.events import event_delivery_tables_are_clean
from api.tests.steps.onboarding import sign_up_domains_are, the_free_tier_has, trial_settings_are_configured
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token
from api.tests.steps.template import there_is_a_template
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

AGENTS = "/api/v1/organizations/{organization_id}/agents"
CREATE = {"name": "Trial Agent", "template_key": "test-template"}


def _setup(*steps, self_signup: bool = True):
    return [
        set_env_variable(
            {
                "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
                "LITELLM_BASE_URL": "http://litellm:4000",
                "LITELLM_SECRET_NAME": "litellm",
                "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
                "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
            }
        ),
        prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
        prepare_api_server(),
        create_test_client(),
        database_repo_is_ready(),
        database_is_clean(),
        event_delivery_tables_are_clean(),
        trial_settings_are_configured(enabled=self_signup, credit=10 if self_signup else 0),
        there_is_an_organization_with_user_and_access_token(),
        use_org_for_auth(),
        there_is_a_template(),
        *steps,
    ]


def the_organization_is_a_trial():
    def step(context):
        organizations = context.injector.get(OrganizationRepository)
        organization = organizations.get(context.organization.id)
        organization.is_trial = True
        organization.created_by_user_id = context.user.id
        organization.llm_budget_usd = 10
        organization.llm_budget_duration = ONE_OFF_BUDGET_WINDOW
        organizations.save(organization)

    return step


def the_user_signed_themselves_up():
    def step(context):
        users = context.injector.get(UserRepository)
        user = users.get(context.user.id)
        user.signed_up_at = datetime.now(UTC)
        user.platform_provisioned_at = None
        users.save(user)

    return step


def a_platform_admin_token():
    def step(context):
        context.owner_token = context.access_token
        organization, owner = context.organization, context.user
        del context.organization
        user_id = uuid7()
        # Platform Privilege only: no Membership in the trial.
        there_is_a_user(id=user_id, email=f"platform-{user_id}@example.com", is_platform_admin=True)(context)
        there_is_an_access_token_for_user(user_id)(context)
        context.organization, context.user = organization, owner

    return step


def auth(context, token: str | None = None):
    return {"Authorization": f"Bearer {token or context.access_token}"}


NEW_LIMIT = {"budget_usd": 50, "budget_duration": "30d"}


def _end_trial(context, organization_id=None, body=None):
    return context.client.post(
        f"/api/v1/platform/organizations/{organization_id or context.organization.id}/end-trial",
        json=NEW_LIMIT if body is None else body,
        headers=auth(context),
    )


def the_trial_agent_limit_is(limit: int):
    def step(context):
        the_free_tier_has(context, agent_limit=limit)

    return step


# --- one Agent per trial -------------------------------------------------------------


def test_a_trial_organization_hires_its_first_agent():
    with given(_setup(the_organization_is_a_trial())) as context:
        with when("the trial's owner hires an Agent"):
            response = context.client.post(AGENTS, json=CREATE, headers=auth(context))

        with then("it is created"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)


def test_a_trial_organization_cannot_hire_a_second_agent():
    with given(_setup(the_organization_is_a_trial())) as context:
        context.client.post(AGENTS, json=CREATE, headers=auth(context))

        with when("the trial's owner hires another"):
            response = context.client.post(AGENTS, json={**CREATE, "name": "Second"}, headers=auth(context))

        with then("it is refused, saying why"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(response.json()["detail"], contains_string("one agent"))


def test_the_trial_agent_limit_is_the_one_platform_administrators_set():
    with given(_setup(the_organization_is_a_trial(), the_trial_agent_limit_is(2))) as context:
        first = context.client.post(AGENTS, json=CREATE, headers=auth(context))
        second = context.client.post(AGENTS, json={**CREATE, "name": "Second"}, headers=auth(context))

        with when("the owner hires a third"):
            third = context.client.post(AGENTS, json={**CREATE, "name": "Third"}, headers=auth(context))

        with then("the first two were hired and the third is refused"):
            assert_that([first.status_code, second.status_code], equal_to([201, 201]))
            assert_that(third.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(third.json()["detail"], contains_string("2 agents"))


def test_two_hires_racing_for_a_trials_last_slot_cannot_both_win():
    """The limit is counted under a lock held until commit, so two concurrent creates
    cannot both see a free slot."""
    with given(_setup(the_organization_is_a_trial())) as context:
        repository = context.injector.get(AgentRepository)
        actor = ActorIdentity(type=ActorIdentityType.USER, id=context.user.id)
        barrier = threading.Barrier(2)
        outcomes: list[str] = []

        def hire(name: str) -> None:
            agent = Agent(
                organization_id=context.organization.id,
                name=name,
                agent_template_id=context.template.id,
                agent_type=AgentType.HERMES,
            )
            barrier.wait()
            try:
                repository.create_with_creator_access(agent, None, actor=actor, agent_limit=1)
                outcomes.append("hired")
            except AgentLimitReached:
                outcomes.append("refused")

        with when("two hires race for the trial's one slot"):
            threads = [threading.Thread(target=hire, args=(name,)) for name in ("First", "Second")]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=30)

        with then("exactly one is hired"):
            assert_that(sorted(outcomes), equal_to(["hired", "refused"]))
            assert_that(repository.count_active_by_org(context.organization.id), equal_to(1))


def test_an_owner_of_a_trial_who_did_not_sign_up_still_creates_no_organizations():
    """Someone who became a trial's Owner another way (e.g. an ownership transfer) is
    held to the trial's rules while it runs."""
    with given(_setup(the_organization_is_a_trial())) as context:
        response = context.client.post("/api/v1/organizations", json={"name": "Side Org"}, headers=auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_an_organization_that_is_not_a_trial_hires_as_many_agents_as_it_likes():
    with given(_setup()) as context:
        context.client.post(AGENTS, json=CREATE, headers=auth(context))

        response = context.client.post(AGENTS, json={**CREATE, "name": "Second"}, headers=auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)


def test_the_organization_read_says_whether_it_is_a_trial():
    with given(_setup(the_organization_is_a_trial())) as context:
        response = context.client.get(f"/api/v1/organizations/{context.organization.id}", headers=auth(context))

        assert_that(
            response.json(),
            has_entries(is_trial=True, agent_limit=1, trial_agent_limit=1, trial_agent_limit_reached=False),
        )


def test_trial_capacity_counts_hidden_and_stopped_agents_but_not_deleted_agents():
    with given(_setup(the_organization_is_a_trial())) as context:
        created = context.client.post(AGENTS, json=CREATE, headers=auth(context))
        assert_that(created.status_code, equal_to(201), created.text)
        repository = context.injector.get(AgentRepository)
        agent = repository.get_by_id(UUID(created.json()["id"]))
        agent.general_access_role_id = None
        repository.save(agent)
        there_is_a_user(email="trial-member@example.com", role=OrganizationRole.MEMBER)(context)
        there_is_an_access_token_for_user()(context)

        visible = context.client.get(AGENTS, headers=auth(context))
        assert_that(visible.json()["items"], has_length(0))
        organization_url = f"/api/v1/organizations/{context.organization.id}"
        capacity = context.client.get(organization_url, headers=auth(context))
        assert_that(capacity.json(), has_entries(trial_agent_limit_reached=True))
        assert_that(capacity.json().get("trial_agent_count"), equal_to(None))

        agent.deleted_at = datetime.now(UTC)
        repository.save(agent)
        capacity = context.client.get(organization_url, headers=auth(context))
        assert_that(capacity.json(), has_entries(trial_agent_limit_reached=False))


# --- no further Organizations for self-signed-up users -----------------------------------


def test_a_self_signed_up_user_cannot_create_another_organization():
    with given(_setup(the_organization_is_a_trial(), the_user_signed_themselves_up())) as context:
        with when("they try to create an Organization"):
            response = context.client.post("/api/v1/organizations", json={"name": "Second Org"}, headers=auth(context))

        with then("it is refused"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_deleting_the_trial_does_not_let_its_owner_create_organizations():
    with given(_setup(the_organization_is_a_trial(), the_user_signed_themselves_up())) as context:
        deleted = context.client.delete(f"/api/v1/organizations/{context.organization.id}", headers=auth(context))
        assert_that(deleted.status_code, equal_to(status.HTTP_204_NO_CONTENT), deleted.text)

        with when("they try to create an ordinary Organization instead"):
            response = context.client.post("/api/v1/organizations", json={"name": "Fresh Org"}, headers=auth(context))

        with then("it is refused: only ending the trial lifts the block"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_a_self_signed_up_user_creates_organizations_once_their_trial_has_ended():
    with given(
        _setup(the_organization_is_a_trial(), the_user_signed_themselves_up(), a_platform_admin_token())
    ) as context:
        _end_trial(context)

        with when("the former trial's owner creates an Organization"):
            response = context.client.post(
                "/api/v1/organizations", json={"name": "Second Org"}, headers=auth(context, context.owner_token)
            )

        with then("it is created on credit, with none yet: it spends only what is bought for it"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
            created = context.injector.get(OrganizationRepository).get(UUID(response.json()["id"]))
            assert created is not None
            assert_that((created.llm_budget_duration, created.llm_budget_usd), equal_to((ONE_OFF_BUDGET_WINDOW, 0.0)))
            grants = context.injector.get(OrganizationRepository).list_credit_grants(created.id)
            assert_that(
                [(grant.kind, grant.credit_usd) for grant in grants], equal_to([(CreditGrantKind.ADJUSTMENT, 0)])
            )


def _organization_created_by(context, token: str):
    response = context.client.post(
        "/api/v1/organizations", json={"name": "Side Org"}, headers={"Authorization": f"Bearer {token}"}
    )
    assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
    created = context.injector.get(OrganizationRepository).get(UUID(response.json()["id"]))
    assert created is not None
    return created


def _token_for(context, email: str) -> str:
    """Sign in as an account someone else set up, as if its invite had been accepted."""
    users = context.injector.get(UserRepository)
    user = users.get_by_email(email)
    assert user is not None
    user.email_verified_at = datetime.now(UTC)
    users.save(user)
    previous_token, previous_user = context.access_token, context.user
    there_is_an_access_token_for_user(user.id)(context)
    token, context.access_token, context.user = context.access_token, previous_token, previous_user
    return token


def a_member_invited_by_email(email: str):
    """Someone this Organization's Owner invited, who has accepted: not set up by the
    platform, and never signed themselves up."""

    def step(context):
        invited = context.client.post(
            f"/api/v1/organizations/{context.organization.id}/members",
            json={"email": email, "role": "MEMBER"},
            headers=auth(context),
        )
        assert_that(invited.status_code, equal_to(status.HTTP_201_CREATED), invited.text)
        context.member_token = _token_for(context, email)

    return step


def _trial_grants(context) -> int:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        return len(session.exec(select(TrialGrant)).all())


def test_an_invited_members_first_organization_of_their_own_is_a_trial():
    with given(_setup(a_member_invited_by_email("colleague@example.com"))) as context:
        created = _organization_created_by(context, context.member_token)

        with then("it is a trial with the trial's credit, and their address has had its trial"):
            assert_that(
                (created.is_trial, created.llm_budget_duration, created.llm_budget_usd),
                equal_to((True, ONE_OFF_BUDGET_WINDOW, 10.0)),
            )
            grants = context.injector.get(OrganizationRepository).list_credit_grants(created.id)
            assert_that([(g.kind, g.credit_usd) for g in grants], equal_to([(CreditGrantKind.TRIAL, 10)]))
            assert_that(_trial_grants(context), equal_to(1))


def test_an_invited_member_on_a_trial_creates_no_more_organizations():
    with given(_setup(a_member_invited_by_email("colleague@example.com"))) as context:
        _organization_created_by(context, context.member_token)

        second = context.client.post(
            "/api/v1/organizations", json={"name": "Another"}, headers=auth(context, context.member_token)
        )

        assert_that(second.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_someone_whose_address_has_had_a_trial_gets_an_organization_on_credit_instead():
    """Inviting an address of your own gets it no more than signing up with it would:
    one trial per address, then credit."""
    with given(_setup(a_member_invited_by_email("second-self@example.com"))) as context:
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            context.injector.get(TrialSettingsService).record_trial("second-self@example.com", session)
            session.commit()

        created = _organization_created_by(context, context.member_token)

        assert_that(
            (created.is_trial, created.llm_budget_duration, created.llm_budget_usd),
            equal_to((False, ONE_OFF_BUDGET_WINDOW, 0.0)),
        )


def test_an_invited_member_with_a_refused_domain_cannot_create_their_first_organization():
    with given(
        _setup(
            a_member_invited_by_email("colleague@gmail.com"),
            sign_up_domains_are("blocklist", blocked=["gmail.com"]),
        )
    ) as context:
        response = context.client.post(
            "/api/v1/organizations", json={"name": "Side Org"}, headers=auth(context, context.member_token)
        )

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN), response.text)
        assert_that(response.json()["detail"], contains_string("email domain"))
        assert_that(_trial_grants(context), equal_to(0))


def test_an_invited_member_with_a_refused_domain_that_may_subscribe_gets_an_organization_on_credit():
    with given(
        _setup(
            a_member_invited_by_email("colleague@gmail.com"),
            sign_up_domains_are("blocklist", blocked=["gmail.com"], may_subscribe=True),
        )
    ) as context:
        created = _organization_created_by(context, context.member_token)

        assert_that(
            (created.is_trial, created.llm_budget_duration, created.llm_budget_usd),
            equal_to((False, ONE_OFF_BUDGET_WINDOW, 0.0)),
        )
        assert_that(_trial_grants(context), equal_to(0))


def test_an_invited_member_with_an_allowed_domain_still_gets_a_trial():
    with given(
        _setup(
            a_member_invited_by_email("colleague@acme.com"),
            sign_up_domains_are("allowlist", allowed=["acme.com"]),
        )
    ) as context:
        created = _organization_created_by(context, context.member_token)

        assert_that(created.is_trial, equal_to(True))


def test_an_invited_member_is_told_when_no_trials_are_available():
    with given(_setup(a_member_invited_by_email("colleague@example.com"))) as context:
        context.injector.get(TrialSettingsRepository).set_settings(
            {"max_active_trials": 1}, context.user.id, "Platform Admin"
        )
        the_organization_is_a_trial()(context)

        response = context.client.post(
            "/api/v1/organizations", json={"name": "Side Org"}, headers=auth(context, context.member_token)
        )

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(response.json()["detail"], contains_string("No free trials are available right now"))
        assert_that(_trial_grants(context), equal_to(0))


def test_a_trial_taken_by_the_same_inbox_meanwhile_is_a_clean_refusal_and_a_retry_gets_credit(monkeypatch):
    """A double submit, or a sign-up with a variant of the same inbox, can record the
    address's trial after it was looked up but before the cap is checked under the lock."""
    with given(_setup(a_member_invited_by_email("colleague@example.com"))) as context:
        trials_full = TrialSettingsService.trials_full

        def a_sign_up_lands_first(service, session):
            with Session(context.injector.get(PostgresRepositoryDelegate).engine) as other:
                service.record_trial("colleague+side@example.com", other)
                other.commit()
            monkeypatch.setattr(TrialSettingsService, "trials_full", trials_full)
            return trials_full(service, session)

        monkeypatch.setattr(TrialSettingsService, "trials_full", a_sign_up_lands_first)

        with when("the member creates their first Organization"):
            response = context.client.post(
                "/api/v1/organizations", json={"name": "Side Org"}, headers=auth(context, context.member_token)
            )

        with then("it is refused cleanly, with no second trial recorded"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT), response.text)
            assert_that(response.json()["detail"], contains_string("Try again"))
            assert_that(_trial_grants(context), equal_to(1))

        with then("trying again creates it on credit"):
            created = _organization_created_by(context, context.member_token)
            assert_that((created.is_trial, created.llm_budget_usd), equal_to((False, 0.0)))


def test_without_self_signup_someone_an_organization_invites_creates_organizations_on_the_platform_budget():
    """With nobody able to sign themselves up, every account traces back to a Platform
    Administrator or an Organization they set up: no credit to buy, nothing to close."""
    with given(_setup(self_signup=False)) as context:
        invited = context.client.post(
            f"/api/v1/organizations/{context.organization.id}/members",
            json={"email": "colleague@example.com", "role": "MEMBER"},
            headers=auth(context),
        )
        assert_that(invited.status_code, equal_to(status.HTTP_201_CREATED), invited.text)

        created = _organization_created_by(context, _token_for(context, "colleague@example.com"))

        assert_that(created.runs_on_credit, equal_to(False))


def test_someone_a_platform_administrator_sets_up_creates_organizations_on_the_platform_budget():
    with given(_setup(a_platform_admin_token())) as context:
        set_up = context.client.post(
            "/api/v1/platform/users",
            json={"email": "customer@example.com", "full_name": "Customer"},
            headers=auth(context),
        )
        assert_that(set_up.status_code, equal_to(status.HTTP_201_CREATED), set_up.text)

        created = _organization_created_by(context, _token_for(context, "customer@example.com"))

        assert_that(created.runs_on_credit, equal_to(False))


def test_a_platform_administrator_creates_organizations_on_the_platform_budget():
    with given(_setup(a_platform_admin_token())) as context:
        created = _organization_created_by(context, context.access_token)

        assert_that(created.runs_on_credit, equal_to(False))


def test_a_user_brought_in_by_an_administrator_still_creates_organizations():
    with given(_setup()) as context:
        response = context.client.post("/api/v1/organizations", json={"name": "Second Org"}, headers=auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
        created = context.injector.get(OrganizationRepository).get(UUID(response.json()["id"]))
        assert created is not None
        assert_that(created.runs_on_credit, equal_to(False))


# --- ending a trial ---------------------------------------------------------------------


def test_a_platform_administrator_ends_a_trial():
    with given(_setup(the_organization_is_a_trial(), a_platform_admin_token())) as context:
        with when("they end the trial"):
            response = _end_trial(context)

        with then("the Organization is no longer a trial, on the spend limit they chose"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            assert_that(response.json(), has_entries(is_trial=False, llm_budget_usd=50.0, llm_budget_duration="30d"))
            assert_that(
                context.injector.get(OrganizationRepository).get(context.organization.id).is_trial, equal_to(False)
            )

        with then("the change is audited"):
            assert_that(_trial_ended_events(context), has_length(1))

        with then("its owner is recorded as past their trial"):
            owner = context.injector.get(UserRepository).get(context.user.id)
            assert_that(owner.trial_ended_at, not_none())


def test_an_ended_trial_hires_more_agents():
    with given(_setup(the_organization_is_a_trial(), a_platform_admin_token())) as context:
        owner = context.owner_token
        context.client.post(AGENTS, json=CREATE, headers=auth(context, owner))
        _end_trial(context)

        with when("the owner hires a second Agent"):
            response = context.client.post(AGENTS, json={**CREATE, "name": "Second"}, headers=auth(context, owner))

        with then("it is created"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)


def test_ending_a_trial_twice_is_refused_the_second_time():
    with given(_setup(the_organization_is_a_trial(), a_platform_admin_token())) as context:
        _end_trial(context)

        response = _end_trial(context)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(_trial_ended_events(context), has_length(1))


def test_ending_a_trial_that_already_ended_changes_nothing_at_all():
    with given(_setup(a_platform_admin_token())) as context:
        before = context.injector.get(OrganizationRepository).get(context.organization.id)

        with when("an administrator ends the trial of an Organization that is not one"):
            response = _end_trial(context)

        with then("it is refused, and its spend limit is left alone"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            after = context.injector.get(OrganizationRepository).get(context.organization.id)
            assert_that(
                (after.llm_budget_usd, after.llm_budget_duration),
                equal_to((before.llm_budget_usd, before.llm_budget_duration)),
            )


def test_a_trial_still_ends_when_its_new_limit_cannot_be_applied_yet():
    """The proxy failing must not leave a trial on a renewing budget: everything is
    saved, the trial ends, and the reconciler applies the limit later."""
    with given(_setup(the_organization_is_a_trial(), a_platform_admin_token())) as context:
        context.injector.get(LiteLLMClient).apply_team_budget.side_effect = LiteLLMError("proxy down")

        with when("the administrator ends the trial while the proxy is down"):
            response = _end_trial(context)

        with then("they are told it isn't applied yet, but the trial has ended on the new limit"):
            assert_that(response.status_code, equal_to(status.HTTP_502_BAD_GATEWAY))
            organization = context.injector.get(OrganizationRepository).get(context.organization.id)
            assert_that(
                (organization.is_trial, organization.llm_budget_usd, organization.llm_budget_duration),
                equal_to((False, 50.0, "30d")),
            )


def test_ending_a_trial_needs_a_spend_limit():
    with given(_setup(the_organization_is_a_trial(), a_platform_admin_token())) as context:
        response = _end_trial(context, body={})

        assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))
        assert_that(context.injector.get(OrganizationRepository).get(context.organization.id).is_trial, equal_to(True))


def test_ending_the_trial_of_an_unknown_organization_is_not_found():
    with given(_setup(a_platform_admin_token())) as context:
        response = _end_trial(context, organization_id=uuid7())

        assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_an_organization_owner_cannot_end_their_own_trial():
    with given(_setup(the_organization_is_a_trial())) as context:
        response = _end_trial(context)

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_raising_a_trials_credit_keeps_it_one_off():
    with given(_setup(the_organization_is_a_trial(), a_platform_admin_token())) as context:
        with when("a Platform Administrator raises the amount without choosing a window"):
            response = context.client.put(
                f"/api/v1/platform/organizations/{context.organization.id}/llm-budget",
                json={"budget_usd": 25},
                headers=auth(context),
            )

        with then("the trial gets the new amount, still granted once"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            assert_that(response.json(), has_entries(llm_budget_usd=25.0, llm_budget_duration=ONE_OFF_BUDGET_WINDOW))


def _trial_ended_events(context) -> list[OutboxMessage]:
    delegate = context.injector.get(PostgresRepositoryDelegate)
    with Session(delegate.engine) as session:
        return list(session.exec(select(OutboxMessage).where(OutboxMessage.event_name == ORGANIZATION_TRIAL_ENDED)))
