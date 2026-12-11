import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier, Event, Lock
from unittest.mock import patch
from uuid import UUID, uuid4, uuid5, uuid7

import pytest
from hamcrest import assert_that, contains_string, equal_to, has_entries, has_key, is_not

from api.domains.analytics.event_handlers import ProductAnalyticsHandler
from api.domains.analytics.repository import InstallationRepository
from api.domains.events.catalog import (
    AGENT_CREATED,
    AGENT_FILE_SYNC_DISABLED,
    AGENT_MEMORY_ENABLED,
    AGENT_STOPPED,
    AGENT_UPDATED,
    API_KEY_CREATED,
    COMMUNICATION_CONNECTION_CREATED,
    ORGANIZATION_CREATED,
    ORGANIZATION_LLM_BUDGET_EXHAUSTED,
    ORGANIZATION_LLM_BUDGET_THRESHOLD_REACHED,
    ORGANIZATION_MCP_SERVER_CREATED,
    ORGANIZATION_MEMBER_REMOVED,
    ORGANIZATION_ROLE_CHANGED,
    ORGANIZATION_SUBSCRIPTION_CHANGED,
    PLAYBOOK_EXTRACTION_REQUESTED,
    PRODUCT_ANALYTICS_HANDLER,
    SHARED_TRANSCRIPT_CREATED,
    TELEGRAM_ACCOUNT_LINKED,
    TELEGRAM_ACCOUNT_UNLINKED,
    TELEGRAM_FIRST_MESSAGE_RECEIVED,
    USER_ONBOARDING_COMPLETED,
    USER_SIGNED_UP,
)
from api.domains.events.handlers import (
    EventDeliveryContext,
    EventHandlerRegistry,
    RetryableEventHandlerError,
    TerminalEventHandlerError,
)
from api.domains.events.models import (
    ActorIdentity,
    ActorIdentityType,
    DomainEventEnvelope,
    EventScope,
    SubjectIdentity,
    SubjectIdentityType,
)
from api.domains.organizations.repository import OrganizationRepository
from api.domains.users.organization_users.models import OrganizationRole
from api.domains.users.organization_users.repository import OrganizationUserRepository
from api.infrastructure.posthog.exceptions import RetryablePostHogException, TerminalPostHogException
from api.tests.core.givenpy import given
from api.tests.core.modules import prepare_injector, set_env_variable
from api.tests.mocks.posthog import MockPostHogModule
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization, there_is_an_organization_with_user_and_access_token
from api.tests.steps.user import there_is_a_user

OCCURRED_AT = datetime(2026, 10, 6, 12, 0, tzinfo=UTC)


def _given(
    posthog: MockPostHogModule,
    *,
    enabled: bool = True,
    web_app_url: str = "https://app.example.com",
):
    return [
        set_env_variable(
            {
                "ANALYTICS_ENABLED": str(enabled).lower(),
                "WEB_APP_URL": web_app_url,
            }
        ),
        prepare_injector(modules=[posthog]),
        database_repo_is_ready(),
        database_is_clean(),
        there_is_an_organization_with_user_and_access_token(),
    ]


def _membership_actor(context) -> ActorIdentity:
    return ActorIdentity(
        type=ActorIdentityType.MEMBERSHIP, id=str(context.organization_user.id), organization_id=context.organization.id
    )


def _envelope(context, event_name: str, payload: dict, actor: ActorIdentity | None = None) -> DomainEventEnvelope:
    return DomainEventEnvelope(
        event_name=event_name,
        schema_version=1,
        occurred_at=OCCURRED_AT,
        event_scope=EventScope.ORGANIZATION,
        organization_id=context.organization.id,
        actor=actor or _membership_actor(context),
        subject=SubjectIdentity(type=SubjectIdentityType.AGENT, id=uuid7(), organization_id=context.organization.id),
        correlation_id=uuid4(),
        payload=payload,
    )


def _agent_created(context, actor: ActorIdentity | None = None) -> DomainEventEnvelope:
    return _envelope(
        context,
        AGENT_CREATED,
        {
            "organization_id": str(context.organization.id),
            "agent_id": str(uuid7()),
            "agent_name": "Secret Project Agent",
            "created_by_user_id": str(context.user.id),
            "runtime": "HERMES",
        },
        actor,
    )


def _delivery(event: DomainEventEnvelope, attempt_count: int = 1) -> EventDeliveryContext:
    return EventDeliveryContext(
        delivery_id=uuid7(),
        event_id=event.event_id,
        handler_name=PRODUCT_ANALYTICS_HANDLER,
        attempt_count=attempt_count,
        correlation_id=event.correlation_id,
        organization_id=event.organization_id,
    )


def _handle(context, event: DomainEventEnvelope, attempt_count: int = 1) -> None:
    context.injector.get(ProductAnalyticsHandler).handle(event, _delivery(event, attempt_count))


def _identifies(batch: list[dict], group_type: str) -> list[dict]:
    return [
        message
        for message in batch
        if message["event"] == "$groupidentify" and message["properties"]["$group_type"] == group_type
    ]


def _identify(batch: list[dict], group_type: str) -> dict:
    (message,) = _identifies(batch, group_type)
    return message


def _set_trial(context, is_trial: bool) -> None:
    organizations = context.injector.get(OrganizationRepository)
    organization = organizations.get(context.organization.id)
    organization.is_trial = is_trial
    organizations.save(organization)


def _platform_event(context) -> DomainEventEnvelope:
    return DomainEventEnvelope(
        event_name=API_KEY_CREATED,
        schema_version=1,
        occurred_at=OCCURRED_AT,
        event_scope=EventScope.PLATFORM,
        organization_id=None,
        actor=ActorIdentity(type=ActorIdentityType.USER, id=context.user.id),
        subject=SubjectIdentity(type=SubjectIdentityType.USER, id=context.user.id),
        correlation_id=uuid4(),
        payload={"user_id": str(context.user.id)},
    )


def test_a_platform_event_is_sent_with_only_the_installation_group():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        _handle(context, _platform_event(context))

        installation_id = str(context.injector.get(InstallationRepository).get_id())
        capture = posthog.batches[0][0]
        assert_that(capture["distinct_id"], equal_to(str(context.user.id)))
        assert_that(capture["properties"]["$groups"], equal_to({"installation": installation_id}))
        assert_that(capture["properties"], is_not(has_key("organization_id")))
        assert_that(capture["properties"], is_not(has_key("is_trial")))
        assert_that(_identifies(posthog.batches[0], "organization"), equal_to([]))
        assert_that(
            (capture["properties"]["installation_name"], capture["properties"]["installation_environment"]),
            equal_to(("app.example.com", "remote")),
        )


def test_a_local_installation_is_named_local_and_its_short_id():
    posthog = MockPostHogModule()
    with given(_given(posthog, web_app_url="http://localhost:3000")) as context:
        _handle(context, _agent_created(context))

        expected = f"local-{str(context.injector.get(InstallationRepository).get_id())[:8]}"
        capture, group_identify = posthog.batches[0][0], _identify(posthog.batches[0], "installation")
        assert_that(
            (capture["properties"]["installation_name"], capture["properties"]["installation_environment"]),
            equal_to((expected, "local")),
        )
        assert_that(group_identify["properties"]["$group_set"], equal_to({"name": expected}))


def test_a_domain_change_renames_the_group_without_changing_installation_identity():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        handler = context.injector.get(ProductAnalyticsHandler)
        _handle(context, _agent_created(context))
        handler.config.web_app_url = "https://renamed.example.com:8443/app"

        _handle(context, _agent_created(context))

        first_capture, first_identify = posthog.batches[0][0], _identify(posthog.batches[0], "installation")
        second_capture, second_identify = posthog.batches[1][0], _identify(posthog.batches[1], "installation")
        assert_that(
            second_capture["properties"]["installation_id"], equal_to(first_capture["properties"]["installation_id"])
        )
        assert_that(second_capture["properties"]["$groups"], equal_to(first_capture["properties"]["$groups"]))
        assert_that(second_capture["properties"]["installation_name"], equal_to("renamed.example.com"))
        assert_that(second_identify["properties"]["$group_key"], equal_to(first_identify["properties"]["$group_key"]))
        assert_that(second_identify["properties"]["$group_set"], equal_to({"name": "renamed.example.com"}))


def test_is_registered_in_the_application_handler_registry():
    with given(_given(MockPostHogModule())) as context:
        registry = context.injector.get(EventHandlerRegistry)

        assert_that(registry.get(PRODUCT_ANALYTICS_HANDLER).name, equal_to(PRODUCT_ANALYTICS_HANDLER))


def test_sends_the_event_as_the_acting_user_with_installation_and_organization_groups():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        event = _agent_created(context)

        _handle(context, event)

        installation_id = str(context.injector.get(InstallationRepository).get_id())
        assert_that(len(posthog.batches), equal_to(1))
        capture, group_identify = posthog.batches[0][0], _identify(posthog.batches[0], "installation")
        assert_that(
            capture,
            has_entries(
                {
                    "event": AGENT_CREATED,
                    "distinct_id": str(context.user.id),
                    "uuid": str(event.event_id),
                    "timestamp": OCCURRED_AT.isoformat(),
                }
            ),
        )
        assert_that(
            capture["properties"],
            equal_to(
                {
                    "agent_id": event.payload["agent_id"],
                    "runtime": "HERMES",
                    "source": "agentbarn-api",
                    "organization_id": str(context.organization.id),
                    "is_trial": False,
                    "installation_id": installation_id,
                    "installation_name": "app.example.com",
                    "installation_environment": "remote",
                    "$groups": {"installation": installation_id, "organization": str(context.organization.id)},
                    "$geoip_disable": True,
                    "$lib": "agentbarn-api",
                }
            ),
        )
        assert_that(group_identify["event"], equal_to("$groupidentify"))
        assert_that(group_identify["distinct_id"], equal_to(str(context.user.id)))
        assert_that(
            group_identify["properties"],
            has_entries(
                {
                    "$group_type": "installation",
                    "$group_key": installation_id,
                    "$group_set": {"name": "app.example.com"},
                }
            ),
        )


def test_sends_only_the_role_change_fields_for_a_role_change():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        membership_id = str(uuid7())
        event = _envelope(
            context,
            ORGANIZATION_ROLE_CHANGED,
            {
                "organization_id": str(context.organization.id),
                "membership_id": membership_id,
                "user_id": str(uuid7()),
                "previous_role": "MEMBER",
                "new_role": "ADMIN",
                "actor_display": "Admin Person",
                "subject_display": "Member Person",
            },
        )

        _handle(context, event)

        properties = posthog.batches[0][0]["properties"]
        assert_that(
            {key: properties[key] for key in ("membership_id", "previous_role", "new_role")},
            equal_to({"membership_id": membership_id, "previous_role": "MEMBER", "new_role": "ADMIN"}),
        )
        assert_that(properties, is_not(has_key("actor_display")))
        assert_that(properties, is_not(has_key("subject_display")))
        assert_that(properties, is_not(has_key("user_id")))


def test_sends_changed_field_names_but_never_their_values():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        event = _envelope(
            context,
            AGENT_UPDATED,
            {
                "organization_id": str(context.organization.id),
                "agent_id": str(uuid7()),
                "field_changes": {"name": {"from": "Old", "to": "New"}, "model": {"from": "a", "to": "b"}},
                "actor_display": "Admin Person",
                "subject_display": "New",
            },
        )

        _handle(context, event)

        properties = posthog.batches[0][0]["properties"]
        assert_that(sorted(properties["changed_fields"]), equal_to(["model", "name"]))
        assert_that(properties, is_not(has_key("field_changes")))


def test_a_member_who_left_is_attributed_to_themselves():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        organization = context.organization
        there_is_a_user(email="leaver@example.com", role=OrganizationRole.MEMBER)(context)
        leaver, membership = context.user, context.organization_user
        context.injector.get(OrganizationUserRepository).delete(membership)
        event = _envelope(
            context,
            ORGANIZATION_MEMBER_REMOVED,
            {
                "organization_id": str(organization.id),
                "membership_id": str(membership.id),
                "user_id": str(leaver.id),
                "role": "MEMBER",
                "actor_display": "Leaver",
                "subject_display": "Leaver",
            },
            ActorIdentity(type=ActorIdentityType.MEMBERSHIP, id=str(membership.id), organization_id=organization.id),
        )

        _handle(context, event)

        assert_that(posthog.batches[0][0]["distinct_id"], equal_to(str(leaver.id)))


def test_an_actor_whose_membership_is_gone_is_skipped():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        actor = ActorIdentity(
            type=ActorIdentityType.MEMBERSHIP, id=str(uuid7()), organization_id=context.organization.id
        )

        _handle(context, _agent_created(context, actor))

        assert_that(posthog.batches, equal_to([]))


def test_a_membership_from_another_organization_is_not_resolved():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        foreign_actor = _membership_actor(context)
        there_is_an_organization(name="Other Organization")(context)

        _handle(context, _agent_created(context, foreign_actor))

        assert_that(posthog.batches, equal_to([]))


def test_a_user_actor_without_membership_is_resolved_by_user_id():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        actor = ActorIdentity(type=ActorIdentityType.USER, id=context.user.id)

        _handle(context, _agent_created(context, actor))

        assert_that(posthog.batches[0][0]["distinct_id"], equal_to(str(context.user.id)))


@pytest.mark.parametrize("actor_type", [ActorIdentityType.SYSTEM, ActorIdentityType.RUNTIME])
def test_events_without_a_human_actor_are_skipped(actor_type):
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        actor = ActorIdentity(type=actor_type, id="agent-maintenance", organization_id=context.organization.id)

        _handle(context, _agent_created(context, actor))

        assert_that(posthog.batches, equal_to([]))


def test_nothing_is_sent_while_analytics_is_disabled():
    posthog = MockPostHogModule()
    with given(_given(posthog, enabled=False)) as context:
        _handle(context, _agent_created(context))

        assert_that(posthog.batches, equal_to([]))


@pytest.mark.parametrize("legacy_setting", ["false", "true"])
def test_user_details_are_never_sent_even_with_a_legacy_setting(monkeypatch, legacy_setting):
    monkeypatch.setenv("ANALYTICS_INCLUDE_USER_DETAILS", legacy_setting)
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        _handle(context, _agent_created(context))

        messages = posthog.batches[0]
        capture = messages[0]
        assert_that(capture["distinct_id"], equal_to(str(context.user.id)))
        for message in messages:
            assert_that(message["properties"], is_not(has_key("$set")))
        serialized = json.dumps(messages)
        assert_that(serialized, is_not(contains_string(context.user.email)))
        assert_that(serialized, is_not(contains_string(context.user.full_name)))


@pytest.mark.parametrize("attempt_count", [1, 2])
def test_an_unreachable_posthog_is_retried_on_early_attempts(attempt_count):
    with given(_given(MockPostHogModule(error=RetryablePostHogException("down")))) as context:
        with pytest.raises(RetryableEventHandlerError):
            _handle(context, _agent_created(context), attempt_count)


def test_an_unreachable_posthog_is_given_up_on_the_third_attempt():
    with given(_given(MockPostHogModule(error=RetryablePostHogException("down")))) as context:
        _handle(context, _agent_created(context), attempt_count=3)


def test_a_rejected_batch_is_terminal():
    with given(_given(MockPostHogModule(error=TerminalPostHogException("bad")))) as context:
        with pytest.raises(TerminalEventHandlerError):
            _handle(context, _agent_created(context))


def test_a_redelivered_event_carries_the_same_ids():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        event = _agent_created(context)

        _handle(context, event)
        _handle(context, event, attempt_count=2)

        first, second = posthog.batches
        assert_that(
            [(m["uuid"], m["timestamp"], m["distinct_id"]) for m in second if m["event"] == AGENT_CREATED],
            equal_to([(m["uuid"], m["timestamp"], m["distinct_id"]) for m in first if m["event"] == AGENT_CREATED]),
        )
        assert_that(UUID(_identify(first, "installation")["uuid"]), is_not(equal_to(event.event_id)))


def test_the_installation_is_identified_once_per_process():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        _handle(context, _agent_created(context))
        _handle(context, _agent_created(context))

        first, second = posthog.batches
        assert_that(len(_identifies(first, "installation")), equal_to(1))
        assert_that(_identifies(second, "installation"), equal_to([]))


def test_concurrent_first_deliveries_identify_the_installation_only_once():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        handler = context.injector.get(ProductAnalyticsHandler)
        events = [_agent_created(context), _agent_created(context)]
        ready = Barrier(2)
        second_send = Event()
        first_send_started = Event()
        send_lock = Lock()
        send_batch = handler.posthog_client.send_batch
        resolve_user = handler._resolve_user

        def record_batch(messages):
            with send_lock:
                first_send = not first_send_started.is_set()
                first_send_started.set()
            if first_send:
                # Keep the first capture in flight while the other delivery tries
                # to send. With synchronization it waits until this send finishes.
                second_send.wait(timeout=1)
            else:
                second_send.set()
            send_batch(messages)

        def resolve_when_ready(event, organization_id):
            user = resolve_user(event, organization_id)
            ready.wait(timeout=5)
            return user

        def deliver(event):
            handler.handle(event, _delivery(event))

        with (
            patch.object(handler, "_resolve_user", side_effect=resolve_when_ready),
            patch.object(handler.posthog_client, "send_batch", side_effect=record_batch),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            list(pool.map(deliver, events))

        captures = [message for batch in posthog.batches for message in batch]
        assert_that(
            sorted(message["uuid"] for message in captures if message["event"] == AGENT_CREATED),
            equal_to(sorted(str(event.event_id) for event in events)),
        )
        assert_that(
            sum(
                message["event"] == "$groupidentify" and message["properties"]["$group_type"] == "installation"
                for message in captures
            ),
            equal_to(1),
        )


def test_the_installation_is_identified_again_after_a_failed_send():
    posthog = MockPostHogModule(error=RetryablePostHogException("down"))
    with given(_given(posthog)) as context:
        with pytest.raises(RetryableEventHandlerError):
            _handle(context, _agent_created(context))
        posthog.error = None

        _handle(context, _agent_created(context))

        assert_that(len(_identifies(posthog.batches[0], "installation")), equal_to(1))


def test_organization_created_is_sent_with_the_organization_group_and_no_extra_fields():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        event = _envelope(
            context,
            ORGANIZATION_CREATED,
            {"organization_id": str(context.organization.id), "created_by_user_id": str(context.user.id)},
            ActorIdentity(type=ActorIdentityType.USER, id=context.user.id),
        )

        _handle(context, event)

        capture = posthog.batches[0][0]
        assert_that(capture["event"], equal_to(ORGANIZATION_CREATED))
        assert_that(capture["distinct_id"], equal_to(str(context.user.id)))
        assert_that(
            set(capture["properties"]),
            equal_to(
                {
                    "source",
                    "installation_id",
                    "installation_name",
                    "installation_environment",
                    "organization_id",
                    "is_trial",
                    "$groups",
                    "$geoip_disable",
                    "$lib",
                }
            ),
        )


@pytest.mark.parametrize("is_trial", [True, False])
def test_an_organization_event_carries_whether_the_organization_is_a_trial(is_trial):
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        _set_trial(context, is_trial)

        _handle(context, _agent_created(context))

        assert_that(posthog.batches[0][0]["properties"]["is_trial"], equal_to(is_trial))


def test_the_organization_group_is_identified_with_its_trial_flag():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        _set_trial(context, True)
        event = _agent_created(context)

        _handle(context, event)

        identify = _identify(posthog.batches[0], "organization")
        assert_that(
            identify,
            has_entries(
                {
                    "distinct_id": str(context.user.id),
                    "uuid": str(uuid5(event.event_id, "organization")),
                    "timestamp": OCCURRED_AT.isoformat(),
                }
            ),
        )
        assert_that(
            identify["properties"],
            has_entries(
                {
                    "$group_type": "organization",
                    "$group_key": str(context.organization.id),
                    "$group_set": {"is_trial": True},
                }
            ),
        )


def test_the_organization_is_identified_once_and_again_after_its_trial_flag_changes():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        _handle(context, _agent_created(context))
        _handle(context, _agent_created(context))
        _set_trial(context, True)
        _handle(context, _agent_created(context))

        first, second, third = posthog.batches
        assert_that(_identify(first, "organization")["properties"]["$group_set"], equal_to({"is_trial": False}))
        assert_that(_identifies(second, "organization"), equal_to([]))
        assert_that(_identify(third, "organization")["properties"]["$group_set"], equal_to({"is_trial": True}))


def test_the_organization_is_identified_again_after_a_failed_send():
    posthog = MockPostHogModule(error=RetryablePostHogException("down"))
    with given(_given(posthog)) as context:
        with pytest.raises(RetryableEventHandlerError):
            _handle(context, _agent_created(context))
        posthog.error = None

        _handle(context, _agent_created(context))

        assert_that(len(_identifies(posthog.batches[0], "organization")), equal_to(1))


def test_a_deleted_organization_sends_no_trial_flag_and_no_organization_identify():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        event = _agent_created(context, ActorIdentity(type=ActorIdentityType.USER, id=context.user.id))
        context.injector.get(OrganizationRepository).delete(context.organization.id)

        _handle(context, event)

        assert_that(posthog.batches[0][0]["properties"], is_not(has_key("is_trial")))
        assert_that(_identifies(posthog.batches[0], "organization"), equal_to([]))


def _created_by(context, user_id) -> None:
    organizations = context.injector.get(OrganizationRepository)
    organization = organizations.get(context.organization.id)
    organization.created_by_user_id = user_id
    organizations.save(organization)


def _budget_event(context, event_name: str = ORGANIZATION_LLM_BUDGET_EXHAUSTED) -> DomainEventEnvelope:
    return _envelope(
        context,
        event_name,
        {
            "organization_id": str(context.organization.id),
            "threshold_percent": 100,
            "spend_usd": 10.25,
            "limit_usd": 10.0,
            "renews_at": None,
            "subject_display": "Secret Organization Name",
        },
        ActorIdentity(type=ActorIdentityType.SYSTEM, id="llm-budget-alerts"),
    )


def test_exhausted_credit_is_sent_as_the_organization_creator():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        _created_by(context, context.user.id)
        _set_trial(context, True)
        event = _budget_event(context)

        _handle(context, event)

        capture = posthog.batches[0][0]
        assert_that(
            capture,
            has_entries(
                {
                    "event": ORGANIZATION_LLM_BUDGET_EXHAUSTED,
                    "distinct_id": str(context.user.id),
                    "uuid": str(event.event_id),
                }
            ),
        )
        assert_that(
            capture["properties"],
            has_entries(
                {
                    "limit_usd": 10.0,
                    "is_trial": True,
                    "organization_id": str(context.organization.id),
                }
            ),
        )
        assert_that(capture["properties"]["$groups"], has_entries({"organization": str(context.organization.id)}))
        for key in ("spend_usd", "threshold_percent", "renews_at", "subject_display"):
            assert_that(capture["properties"], is_not(has_key(key)))


def test_exhausted_credit_of_an_organization_without_a_creator_is_skipped():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        _created_by(context, None)

        _handle(context, _budget_event(context))

        assert_that(posthog.batches, equal_to([]))


def test_a_reached_budget_threshold_is_not_sent():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        _created_by(context, context.user.id)

        _handle(context, _budget_event(context, ORGANIZATION_LLM_BUDGET_THRESHOLD_REACHED))

        assert_that(posthog.batches, equal_to([]))


def test_onboarding_completed_is_sent_as_the_user_with_no_extra_fields():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        event = _envelope(
            context,
            USER_ONBOARDING_COMPLETED,
            {"user_id": str(context.user.id)},
            ActorIdentity(type=ActorIdentityType.USER, id=context.user.id),
        )

        _handle(context, event)

        capture = posthog.batches[0][0]
        assert_that(capture["event"], equal_to(USER_ONBOARDING_COMPLETED))
        assert_that(capture["distinct_id"], equal_to(str(context.user.id)))
        assert_that(capture["properties"], is_not(has_key("user_id")))
        assert_that(capture["properties"]["is_trial"], equal_to(False))


@pytest.mark.parametrize(
    ("event_name", "extra", "expected"),
    [
        (TELEGRAM_ACCOUNT_LINKED, {}, {}),
        (TELEGRAM_FIRST_MESSAGE_RECEIVED, {}, {}),
        (TELEGRAM_ACCOUNT_UNLINKED, {"reason": "relinked"}, {"reason": "relinked"}),
    ],
)
def test_telegram_link_events_are_sent_as_the_linker_with_the_agent_and_connection(event_name, extra, expected):
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        agent_id, connection_id, link_id = str(uuid7()), str(uuid7()), str(uuid7())
        event = _envelope(
            context,
            event_name,
            {
                "organization_id": str(context.organization.id),
                "agent_id": agent_id,
                "connection_id": connection_id,
                "link_id": link_id,
                **extra,
            },
        )

        _handle(context, event)

        capture = posthog.batches[0][0]
        assert_that(capture["distinct_id"], equal_to(str(context.user.id)))
        assert_that(
            {key: capture["properties"].get(key) for key in ("agent_id", "connection_id", *expected)},
            equal_to({"agent_id": agent_id, "connection_id": connection_id, **expected}),
        )
        assert_that(capture["properties"], is_not(has_key("link_id")))


def test_a_signup_is_sent_with_its_method():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        event = DomainEventEnvelope(
            event_name=USER_SIGNED_UP,
            schema_version=1,
            occurred_at=OCCURRED_AT,
            event_scope=EventScope.PLATFORM,
            organization_id=None,
            actor=ActorIdentity(type=ActorIdentityType.USER, id=context.user.id),
            subject=SubjectIdentity(type=SubjectIdentityType.USER, id=context.user.id),
            correlation_id=uuid4(),
            payload={"user_id": str(context.user.id), "method": "google"},
        )

        _handle(context, event)

        capture = posthog.batches[0][0]
        assert_that(capture["properties"]["method"], equal_to("google"))
        assert_that(capture["properties"], is_not(has_key("user_id")))


def _events(batch: list[dict]) -> list[str]:
    return [message["event"] for message in batch if message["event"] != "$groupidentify"]


def _capture(batch: list[dict], name: str) -> dict:
    (message,) = [message for message in batch if message["event"] == name]
    return message


def _agent_updated(context) -> DomainEventEnvelope:
    return _envelope(
        context,
        AGENT_UPDATED,
        {
            "organization_id": str(context.organization.id),
            "agent_id": str(uuid7()),
            "field_changes": {"name": {"from": "Old", "to": "New"}},
            "actor_display": "Admin Person",
            "subject_display": "New",
        },
    )


def test_an_agent_update_is_also_sent_as_agent_configured_with_its_own_stable_id():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        event = _agent_updated(context)

        _handle(context, event)
        _handle(context, event, attempt_count=2)

        first, second = posthog.batches
        assert_that(_events(first), equal_to([AGENT_UPDATED, "agent.configured"]))
        configured = _capture(first, "agent.configured")
        assert_that(configured["uuid"], equal_to(str(uuid5(event.event_id, "agent.configured"))))
        assert_that(_capture(second, "agent.configured")["uuid"], equal_to(configured["uuid"]))
        assert_that(_capture(first, AGENT_UPDATED)["uuid"], equal_to(str(event.event_id)))
        assert_that(
            configured["properties"],
            has_entries(
                {
                    "agent_id": event.payload["agent_id"],
                    "changed_fields": ["name"],
                    "organization_id": str(context.organization.id),
                }
            ),
        )
        assert_that(json.dumps(configured), is_not(contains_string("Old")))


def _agent_stopped(context, agent_id: str, **extra) -> DomainEventEnvelope:
    return _envelope(
        context,
        AGENT_STOPPED,
        {
            "organization_id": str(context.organization.id),
            "agent_id": agent_id,
            "agent_name": "Secret Project Agent",
            "previous_status": "RUNNING",
            "new_status": "STOPPED",
            "runtime": "HERMES",
            **extra,
        },
    )


def test_a_stop_a_person_asked_for_is_also_sent_as_agent_paused():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        agent_id = str(uuid7())

        _handle(context, _agent_stopped(context, agent_id, requested=True))

        assert_that(_events(posthog.batches[0]), equal_to([AGENT_STOPPED, "agent.paused"]))
        paused = _capture(posthog.batches[0], "agent.paused")["properties"]
        assert_that(paused, has_entries({"agent_id": agent_id, "runtime": "HERMES"}))
        assert_that(paused, is_not(has_key("agent_name")))
        assert_that(paused, is_not(has_key("requested")))


def test_a_stop_made_to_restart_the_agent_is_not_a_pause():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        _handle(context, _agent_stopped(context, str(uuid7())))

        assert_that(_events(posthog.batches[0]), equal_to([AGENT_STOPPED]))


def test_an_idle_autostop_is_not_a_pause():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        event = _envelope(
            context,
            AGENT_STOPPED,
            {
                "organization_id": str(context.organization.id),
                "agent_id": str(uuid7()),
                "agent_name": "Agent",
                "previous_status": "RUNNING",
                "new_status": "STOPPED",
                "runtime": "HERMES",
                "idle_days": 7,
            },
            ActorIdentity(type=ActorIdentityType.SYSTEM, id="agent-autostop", organization_id=context.organization.id),
        )

        _handle(context, event)

        assert_that(posthog.batches, equal_to([]))


def _subscription_changed(context, change: str | None, scheduled_tier_id: str | None = None) -> DomainEventEnvelope:
    return _envelope(
        context,
        ORGANIZATION_SUBSCRIPTION_CHANGED,
        {
            "organization_id": str(context.organization.id),
            "subscription_id": str(uuid7()),
            "tier_id": str(uuid7()),
            "provider": "stripe",
            "status": "active",
            "current_period_end": OCCURRED_AT.isoformat(),
            "cancel_at_period_end": change == "cancel_scheduled",
            "change": change,
            "scheduled_tier_id": scheduled_tier_id,
            "actor_display": "Owner Person",
            "subject_display": "Acme",
        },
    )


def test_a_scheduled_cancellation_is_sent_as_subscription_cancelled():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        event = _subscription_changed(context, "cancel_scheduled")

        _handle(context, event)

        (capture,) = [m for m in posthog.batches[0] if m["event"] != "$groupidentify"]
        assert_that(capture["event"], equal_to("subscription.cancelled"))
        assert_that(capture["uuid"], equal_to(str(uuid5(event.event_id, "subscription.cancelled"))))
        assert_that(
            capture["properties"],
            has_entries(
                {
                    "subscription_id": event.payload["subscription_id"],
                    "tier_id": event.payload["tier_id"],
                    "provider": "stripe",
                    "organization_id": str(context.organization.id),
                }
            ),
        )
        assert_that(capture["properties"], is_not(has_key("subject_display")))


def test_a_scheduled_downgrade_is_sent_as_subscription_downgraded_with_the_lower_tier():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        scheduled_tier_id = str(uuid7())

        _handle(context, _subscription_changed(context, "downgrade_scheduled", scheduled_tier_id))

        assert_that(_events(posthog.batches[0]), equal_to(["subscription.downgraded"]))
        properties = _capture(posthog.batches[0], "subscription.downgraded")["properties"]
        assert_that(properties["scheduled_tier_id"], equal_to(scheduled_tier_id))


@pytest.mark.parametrize("change", ["tier", "cancel_withdrawn", "downgrade_withdrawn", None])
def test_other_subscription_changes_send_nothing(change):
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        _handle(context, _subscription_changed(context, change))

        assert_that(posthog.batches, equal_to([]))


def _connection_created(context, first_in_organization: bool) -> DomainEventEnvelope:
    return _envelope(
        context,
        COMMUNICATION_CONNECTION_CREATED,
        {
            "organization_id": str(context.organization.id),
            "agent_id": str(uuid7()),
            "connection_id": str(uuid7()),
            "platform_key": "slack",
            "runtime": "OPENCLAW",
            "first_in_organization": first_in_organization,
            "actor_display": "Admin Person",
            "subject_display": "Support Slack",
        },
    )


def test_the_first_connection_is_sent_as_agent_deployed_and_integration_connected():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        event = _connection_created(context, first_in_organization=True)

        _handle(context, event)

        batch = posthog.batches[0]
        assert_that(_events(batch), equal_to(["agent.deployed", "integration.connected"]))
        expected = {
            "agent_id": event.payload["agent_id"],
            "connection_id": event.payload["connection_id"],
            "channel": "slack",
            "runtime": "OPENCLAW",
        }
        for name in ("agent.deployed", "integration.connected"):
            assert_that(_capture(batch, name)["properties"], has_entries(expected))
            assert_that(_capture(batch, name)["properties"], is_not(has_key("first_in_organization")))
        assert_that(json.dumps(batch), is_not(contains_string("Support Slack")))


def test_a_later_connection_is_sent_only_as_agent_deployed():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        _handle(context, _connection_created(context, first_in_organization=False))

        assert_that(_events(posthog.batches[0]), equal_to(["agent.deployed"]))


@pytest.mark.parametrize(
    ("event_name", "feature_name", "extra"),
    [
        (AGENT_MEMORY_ENABLED, "agent_memory", {}),
        (AGENT_FILE_SYNC_DISABLED, None, {}),
        (
            SHARED_TRANSCRIPT_CREATED,
            "shared_transcript",
            {"shared_transcript_id": str(uuid7()), "title": "Private title", "message_count": 3},
        ),
        (
            PLAYBOOK_EXTRACTION_REQUESTED,
            "playbook_extraction",
            {"extraction_id": str(uuid7()), "skill_id": None, "skill_name": "Private skill", "window_days": 7},
        ),
    ],
)
def test_feature_events_are_sent_as_feature_used_with_the_feature_name(event_name, feature_name, extra):
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        agent_id = str(uuid7())
        event = _envelope(
            context,
            event_name,
            {
                "organization_id": str(context.organization.id),
                "agent_id": agent_id,
                **extra,
                "actor_display": "Admin Person",
                "subject_display": "Agent",
            },
        )

        _handle(context, event)

        if feature_name is None:
            # Not a feature use, and not subscribed: sent under its own name only if delivered.
            assert_that(_events(posthog.batches[0]), equal_to([AGENT_FILE_SYNC_DISABLED]))
            return
        assert_that(_events(posthog.batches[0]), equal_to(["feature.used"]))
        properties = _capture(posthog.batches[0], "feature.used")["properties"]
        assert_that(properties, has_entries({"feature_name": feature_name, "agent_id": agent_id}))
        assert_that(json.dumps(properties), is_not(contains_string("Private")))


def test_an_organization_mcp_server_is_sent_as_feature_used_without_an_agent():
    posthog = MockPostHogModule()
    with given(_given(posthog)) as context:
        event = _envelope(
            context,
            ORGANIZATION_MCP_SERVER_CREATED,
            {"organization_id": str(context.organization.id), "mcp_server_id": str(uuid7()), "agent_id": None},
        )

        _handle(context, event)

        properties = _capture(posthog.batches[0], "feature.used")["properties"]
        assert_that(properties["feature_name"], equal_to("mcp_server"))
        assert_that(properties, is_not(has_key("agent_id")))
