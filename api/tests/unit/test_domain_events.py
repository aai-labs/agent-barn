from datetime import UTC, datetime
from typing import Any, cast
from uuid import uuid4

import pytest
from hamcrest import assert_that, equal_to, is_in
from pydantic import BaseModel, ConfigDict, Field

from api.domains.events import (
    ActorIdentity,
    ActorIdentityType,
    DomainEventDefinition,
    DomainEventRegistry,
    DomainEventValidationError,
    EventScope,
    SubjectIdentity,
    SubjectIdentityType,
    UnsupportedDomainEventError,
)
from api.domains.events.catalog import (
    AGENT_SECRET_ADDED,
    EVENT_REGISTRY,
    ORGANIZATION_MODEL_ALLOWLIST_CHANGED,
)

MODEL_ID_LISTS = ["added_model_ids", "removed_model_ids", "repriced_model_ids"]
ORGANIZATION_ID_LISTS = ["added_organization_ids", "removed_organization_ids"]


class SamplePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: str
    organization_id: str
    nested: dict[str, Any] = Field(default_factory=dict)


class AnyPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    value: Any


def _registry(max_payload_bytes: int = 16 * 1024) -> DomainEventRegistry:
    registry = DomainEventRegistry(max_payload_bytes=max_payload_bytes)
    registry.register(
        DomainEventDefinition(
            event_name="agent.sampled",
            schema_version=1,
            payload_model=SamplePayload,
            handler_names=("audit.projection", "activity.projection"),
        )
    )
    registry.register(
        DomainEventDefinition(
            event_name="agent.anything_sampled",
            schema_version=1,
            payload_model=AnyPayload,
        )
    )
    return registry


def _actor(organization_id):
    return ActorIdentity(
        type=ActorIdentityType.USER,
        id=uuid4(),
        organization_id=organization_id,
    )


def _subject(organization_id):
    return SubjectIdentity(
        type=SubjectIdentityType.AGENT,
        id=uuid4(),
        organization_id=organization_id,
    )


def test_build_event_accepts_registered_schema_version_and_returns_envelope():
    organization_id = uuid4()
    event = _registry().build_event(
        event_name="agent.sampled",
        schema_version=1,
        occurred_at=datetime(2026, 7, 25, tzinfo=UTC),
        organization_id=organization_id,
        actor=_actor(organization_id),
        subject=_subject(organization_id),
        correlation_id=uuid4(),
        payload={"agent_id": str(uuid4()), "organization_id": str(organization_id)},
    )

    assert event.event_name == "agent.sampled"
    assert event.schema_version == 1
    assert event.organization_id == organization_id
    assert event.causation_id is None
    assert event.payload["organization_id"] == str(organization_id)


def test_build_platform_event_requires_no_organization_reference():
    event = _registry().build_event(
        event_name="agent.anything_sampled",
        schema_version=1,
        occurred_at=datetime(2026, 7, 31, tzinfo=UTC),
        event_scope=EventScope.PLATFORM,
        organization_id=None,
        actor=ActorIdentity(type=ActorIdentityType.USER, id=uuid4()),
        subject=SubjectIdentity(type=SubjectIdentityType.USER, id=uuid4()),
        correlation_id=uuid4(),
        payload={"value": "platform change"},
    )

    assert event.event_scope == EventScope.PLATFORM
    assert event.organization_id is None


def test_build_platform_event_rejects_organization_identity():
    organization_id = uuid4()

    with pytest.raises(DomainEventValidationError, match="cannot reference"):
        _registry().build_event(
            event_name="agent.anything_sampled",
            schema_version=1,
            occurred_at=datetime(2026, 7, 31, tzinfo=UTC),
            event_scope=EventScope.PLATFORM,
            organization_id=organization_id,
            actor=ActorIdentity(type=ActorIdentityType.USER, id=uuid4()),
            subject=SubjectIdentity(type=SubjectIdentityType.USER, id=uuid4()),
            correlation_id=uuid4(),
            payload={"value": "platform change"},
        )


def test_registered_platform_scope_rejects_organization_subject_without_metadata():
    registry = DomainEventRegistry()
    registry.register(
        DomainEventDefinition(
            event_name="platform.sampled",
            schema_version=1,
            payload_model=AnyPayload,
            event_scope=EventScope.PLATFORM,
        )
    )

    with pytest.raises(DomainEventValidationError, match="subject cannot reference"):
        registry.build_event(
            event_name="platform.sampled",
            schema_version=1,
            occurred_at=datetime(2026, 7, 31, tzinfo=UTC),
            organization_id=None,
            actor=ActorIdentity(type=ActorIdentityType.USER, id=uuid4()),
            subject=SubjectIdentity(type=SubjectIdentityType.AGENT, id=uuid4()),
            correlation_id=uuid4(),
            payload={"value": "platform change"},
        )


def test_build_organization_event_rejects_missing_organization():
    with pytest.raises(DomainEventValidationError, match="require an Organization"):
        _registry().build_event(
            event_name="agent.anything_sampled",
            schema_version=1,
            occurred_at=datetime(2026, 7, 31, tzinfo=UTC),
            event_scope=EventScope.ORGANIZATION,
            organization_id=None,
            actor=ActorIdentity(type=ActorIdentityType.USER, id=uuid4()),
            subject=SubjectIdentity(type=SubjectIdentityType.USER, id=uuid4()),
            correlation_id=uuid4(),
            payload={"value": "organization change"},
        )


def test_registry_returns_handler_names_for_registered_event():
    assert _registry().handler_names_for("agent.sampled", 1) == ("audit.projection", "activity.projection")


def test_build_event_rejects_unsupported_schema_version():
    organization_id = uuid4()

    with pytest.raises(UnsupportedDomainEventError):
        _registry().build_event(
            event_name="agent.sampled",
            schema_version=2,
            occurred_at=datetime.now(UTC),
            organization_id=organization_id,
            actor=_actor(organization_id),
            subject=_subject(organization_id),
            correlation_id=uuid4(),
            payload={"agent_id": str(uuid4()), "organization_id": str(organization_id)},
        )


def test_build_event_rejects_non_object_top_level_payload():
    organization_id = uuid4()

    non_object_payload = cast(dict[str, Any], [])

    with pytest.raises(DomainEventValidationError, match="JSON object"):
        _registry().build_event(
            event_name="agent.sampled",
            schema_version=1,
            occurred_at=datetime.now(UTC),
            organization_id=organization_id,
            actor=_actor(organization_id),
            subject=_subject(organization_id),
            correlation_id=uuid4(),
            payload=non_object_payload,
        )


def test_build_event_rejects_secret_like_payload_keys():
    organization_id = uuid4()

    with pytest.raises(DomainEventValidationError, match="sensitive key"):
        _registry().build_event(
            event_name="agent.sampled",
            schema_version=1,
            occurred_at=datetime.now(UTC),
            organization_id=organization_id,
            actor=_actor(organization_id),
            subject=_subject(organization_id),
            correlation_id=uuid4(),
            payload={
                "agent_id": str(uuid4()),
                "organization_id": str(organization_id),
                "nested": {"api_token": "should-not-persist"},
            },
        )


def test_build_event_rejects_unsupported_payload_values():
    organization_id = uuid4()

    with pytest.raises(DomainEventValidationError, match="Unsupported payload value"):
        _registry().build_event(
            event_name="agent.anything_sampled",
            schema_version=1,
            occurred_at=datetime.now(UTC),
            organization_id=organization_id,
            actor=_actor(organization_id),
            subject=_subject(organization_id),
            correlation_id=uuid4(),
            payload={"value": object()},
        )


def test_build_event_rejects_oversized_payload():
    organization_id = uuid4()

    with pytest.raises(DomainEventValidationError, match="maximum size"):
        _registry(max_payload_bytes=80).build_event(
            event_name="agent.sampled",
            schema_version=1,
            occurred_at=datetime.now(UTC),
            organization_id=organization_id,
            actor=_actor(organization_id),
            subject=_subject(organization_id),
            correlation_id=uuid4(),
            payload={"agent_id": str(uuid4()), "organization_id": str(organization_id)},
        )


def test_build_event_rejects_actor_from_different_organization():
    organization_id = uuid4()

    with pytest.raises(DomainEventValidationError, match="actor belongs"):
        _registry().build_event(
            event_name="agent.sampled",
            schema_version=1,
            occurred_at=datetime.now(UTC),
            organization_id=organization_id,
            actor=_actor(uuid4()),
            subject=_subject(organization_id),
            correlation_id=uuid4(),
            payload={"agent_id": str(uuid4()), "organization_id": str(organization_id)},
        )


def test_build_event_rejects_subject_from_different_organization():
    organization_id = uuid4()

    with pytest.raises(DomainEventValidationError, match="subject belongs"):
        _registry().build_event(
            event_name="agent.sampled",
            schema_version=1,
            occurred_at=datetime.now(UTC),
            organization_id=organization_id,
            actor=_actor(organization_id),
            subject=_subject(uuid4()),
            correlation_id=uuid4(),
            payload={"agent_id": str(uuid4()), "organization_id": str(organization_id)},
        )


def test_build_event_rejects_payload_reference_from_different_organization():
    organization_id = uuid4()

    with pytest.raises(DomainEventValidationError, match="different Organization"):
        _registry().build_event(
            event_name="agent.sampled",
            schema_version=1,
            occurred_at=datetime.now(UTC),
            organization_id=organization_id,
            actor=_actor(organization_id),
            subject=_subject(organization_id),
            correlation_id=uuid4(),
            payload={"agent_id": str(uuid4()), "organization_id": str(uuid4())},
        )


def test_build_event_rejects_payload_missing_tenant_metadata():
    organization_id = uuid4()

    with pytest.raises(DomainEventValidationError):
        _registry().build_event(
            event_name="agent.sampled",
            schema_version=1,
            occurred_at=datetime.now(UTC),
            organization_id=organization_id,
            actor=_actor(organization_id),
            subject=_subject(organization_id),
            correlation_id=uuid4(),
            payload={"agent_id": str(uuid4())},
        )


def test_build_event_requires_schema_fields():
    organization_id = uuid4()

    with pytest.raises(DomainEventValidationError):
        _registry().build_event(
            event_name="agent.sampled",
            schema_version=1,
            occurred_at=datetime.now(UTC),
            organization_id=organization_id,
            actor=_actor(organization_id),
            subject=_subject(organization_id),
            correlation_id=uuid4(),
            payload={"organization_id": str(organization_id)},
        )


def test_register_rejects_duplicate_event_definition():
    registry = _registry()

    with pytest.raises(DomainEventValidationError, match="already registered"):
        registry.register(
            DomainEventDefinition(
                event_name="agent.sampled",
                schema_version=1,
                payload_model=SamplePayload,
            )
        )


def test_agent_secret_added_payload_builds_without_sensitive_field_names():
    """Regression guard (AF-167): AgentSecretChangedPayload's fields were
    deliberately renamed away from secret_id/secret_name/shared_credential_id
    (all of which the sensitive-key filter above would reject) to
    record_id/label/shared_reference_id. This proves the real production
    payload model still builds successfully and never carries a literal
    `content` key, which is the actual secret-safety property that matters."""
    organization_id = uuid4()
    agent_id = uuid4()

    event = EVENT_REGISTRY.build_event(
        event_name=AGENT_SECRET_ADDED,
        schema_version=1,
        occurred_at=datetime.now(UTC),
        organization_id=organization_id,
        actor=_actor(organization_id),
        subject=SubjectIdentity(type=SubjectIdentityType.AGENT, id=agent_id, organization_id=organization_id),
        correlation_id=uuid4(),
        payload={
            "organization_id": str(organization_id),
            "agent_id": str(agent_id),
            "record_id": str(uuid4()),
            "provider": "jira",
            "label": "Jira credential",
            "shared_reference_id": None,
            "actor_display": "USER",
            "subject_display": "My Agent",
        },
    )

    assert "content" not in event.payload
    assert "secret_name" not in event.payload
    assert "shared_credential_id" not in event.payload
    assert event.payload["provider"] == "jira"


def test_agent_secret_added_payload_rejects_content_field():
    """The payload model is `extra="forbid"`, so even a buggy caller that tried
    to smuggle the encrypted secret blob into the payload as `content` would be
    rejected outright, independent of the registry's sensitive-key filter."""
    organization_id = uuid4()
    agent_id = uuid4()

    with pytest.raises(DomainEventValidationError):
        EVENT_REGISTRY.build_event(
            event_name=AGENT_SECRET_ADDED,
            schema_version=1,
            occurred_at=datetime.now(UTC),
            organization_id=organization_id,
            actor=_actor(organization_id),
            subject=SubjectIdentity(type=SubjectIdentityType.AGENT, id=agent_id, organization_id=organization_id),
            correlation_id=uuid4(),
            payload={
                "organization_id": str(organization_id),
                "agent_id": str(agent_id),
                "record_id": str(uuid4()),
                "provider": "jira",
                "label": "Jira credential",
                "shared_reference_id": None,
                "actor_display": "USER",
                "subject_display": "My Agent",
                "content": "should-never-be-accepted",
            },
        )


def test_organization_model_allowlist_changed_payload_carries_a_diff_not_full_lists():
    """Regression: the payload carries added/removed, not full before/after lists.
    Full lists hit the 16KB payload bound at roughly 230 entries per list, and once
    an org's allowlist grew that large, *any* further edit — including shrinking it
    back down — would 500 forever, since the payload for the shrink itself would
    also exceed the cap. A diff is bounded by the size of the actual change, not
    the accumulated allowlist size, so a small edit stays small no matter how large
    the allowlist has grown. This asserts a diff double the size of the old cliff
    still fits comfortably."""
    organization_id = uuid4()
    added_models = [f"openai/gpt-{i}" for i in range(300)]
    removed_models = [f"anthropic/claude-{i}" for i in range(300)]

    event = EVENT_REGISTRY.build_event(
        event_name=ORGANIZATION_MODEL_ALLOWLIST_CHANGED,
        schema_version=1,
        occurred_at=datetime.now(UTC),
        organization_id=organization_id,
        actor=_actor(organization_id),
        subject=SubjectIdentity(
            type=SubjectIdentityType.ORGANIZATION, id=organization_id, organization_id=organization_id
        ),
        correlation_id=uuid4(),
        payload={
            "organization_id": str(organization_id),
            "added": added_models,
            "removed": removed_models,
            "actor_display": "USER",
            "subject_display": "My Org",
        },
    )

    assert event.payload["added"] == added_models
    assert event.payload["removed"] == removed_models


def _file_sync_payload(organization_id, agent_id, **extra) -> dict[str, object]:
    return {
        "organization_id": str(organization_id),
        "agent_id": str(agent_id),
        "actor_display": "Ana",
        "subject_display": "Sales Bot",
        **extra,
    }


def _build_file_sync_event(event_name: str, payload: dict[str, object], organization_id, agent_id):
    return EVENT_REGISTRY.build_event(
        event_name=event_name,
        schema_version=1,
        occurred_at=datetime.now(UTC),
        organization_id=organization_id,
        actor=_actor(organization_id),
        subject=SubjectIdentity(type=SubjectIdentityType.AGENT, id=agent_id, organization_id=organization_id),
        correlation_id=uuid4(),
        payload=payload,
    )


@pytest.mark.parametrize("event_name", ["agent.file_sync.enabled", "agent.file_sync.disabled"])
def test_file_sync_switch_payload_carries_only_scoped_ids_and_display_names(event_name):
    organization_id = uuid4()
    agent_id = uuid4()
    registered = sorted(definition.event_name for definition in EVENT_REGISTRY.list_definitions())

    assert_that(event_name, is_in(registered))

    event = _build_file_sync_event(event_name, _file_sync_payload(organization_id, agent_id), organization_id, agent_id)

    assert_that(
        set(event.payload),
        equal_to({"organization_id", "agent_id", "actor_display", "subject_display"}),
    )


@pytest.mark.parametrize("event_name", ["agent.file_sync.enabled", "agent.file_sync.disabled"])
def test_file_sync_switch_payload_rejects_any_other_field(event_name):
    organization_id = uuid4()
    agent_id = uuid4()
    payload = _file_sync_payload(organization_id, agent_id, folder_url="https://contoso.sharepoint.com/x")

    with pytest.raises(DomainEventValidationError) as raised:
        _build_file_sync_event(event_name, payload, organization_id, agent_id)

    assert_that(type(raised.value), equal_to(DomainEventValidationError))


def _llm_provider_created_payload(**extra) -> dict[str, object]:
    return {
        "connection_id": str(uuid4()),
        "slug": "azure-eu",
        "provider_type": "azure",
        "base_url": "https://contoso.openai.azure.com",
        "revived": False,
        "actor_display": "Platform Person",
        "subject_display": "Azure Europe",
        **extra,
    }


def _build_llm_provider_created_event(payload: dict[str, object]):
    return EVENT_REGISTRY.build_event(
        event_name="platform.llm_provider.created",
        schema_version=1,
        occurred_at=datetime.now(UTC),
        organization_id=None,
        actor=ActorIdentity(type=ActorIdentityType.USER, id=uuid4()),
        subject=SubjectIdentity(type=SubjectIdentityType.SYSTEM, id=str(uuid4())),
        correlation_id=uuid4(),
        payload=payload,
    )


@pytest.mark.parametrize(
    "overrides",
    [{}, {"slug": "anthropic", "provider_type": "anthropic", "base_url": None, "revived": True}],
)
def test_the_llm_provider_created_event_carries_the_connection_but_no_part_of_its_key(overrides):
    event = _build_llm_provider_created_event(_llm_provider_created_payload(**overrides))

    assert_that(event.event_scope, equal_to(EventScope.PLATFORM))
    assert_that(
        set(event.payload),
        equal_to({"connection_id", "slug", "provider_type", "base_url", "revived", "actor_display", "subject_display"}),
    )


@pytest.mark.parametrize("extra", [{"api_key_last4": "a1b2"}, {"key_hint": "sk-******a1b2"}])
def test_the_llm_provider_created_event_refuses_any_other_field(extra):
    with pytest.raises(DomainEventValidationError) as raised:
        _build_llm_provider_created_event(_llm_provider_created_payload(**extra))

    assert_that(type(raised.value), equal_to(DomainEventValidationError))


def _llm_provider_deleted_payload(**extra) -> dict[str, object]:
    return {
        "connection_id": str(uuid4()),
        "slug": "azure-eu",
        "provider_type": "azure",
        "base_url": "https://contoso.openai.azure.com",
        "key_purged": True,
        "actor_display": "Platform Person",
        "subject_display": "Azure Europe",
        **extra,
    }


def _build_llm_provider_deleted_event(payload: dict[str, object]):
    return EVENT_REGISTRY.build_event(
        event_name="platform.llm_provider.deleted",
        schema_version=1,
        occurred_at=datetime.now(UTC),
        organization_id=None,
        actor=ActorIdentity(type=ActorIdentityType.USER, id=uuid4()),
        subject=SubjectIdentity(type=SubjectIdentityType.SYSTEM, id=str(uuid4())),
        correlation_id=uuid4(),
        payload=payload,
    )


@pytest.mark.parametrize(
    "overrides",
    [{}, {"slug": "deepseek", "provider_type": "deepseek", "base_url": None, "key_purged": False}],
)
def test_the_llm_provider_deleted_event_carries_the_connection_but_no_part_of_its_key(overrides):
    payload = _llm_provider_deleted_payload(**overrides)

    event = _build_llm_provider_deleted_event(payload)

    assert_that(event.event_scope, equal_to(EventScope.PLATFORM))
    assert_that(event.payload, equal_to(payload))


@pytest.mark.parametrize(
    "extra", [{"api_key_last4": "a1b2"}, {"key_hint": "sk-******a1b2"}, {"replaced_existing": True}]
)
def test_the_llm_provider_deleted_event_refuses_any_other_field(extra):
    with pytest.raises(DomainEventValidationError) as raised:
        _build_llm_provider_deleted_event(_llm_provider_deleted_payload(**extra))

    assert_that(type(raised.value), equal_to(DomainEventValidationError))


@pytest.mark.parametrize("missing", ["connection_id", "slug", "provider_type", "key_purged"])
def test_the_llm_provider_deleted_event_needs_the_connection_and_whether_its_key_was_purged(missing):
    payload = _llm_provider_deleted_payload()
    del payload[missing]

    with pytest.raises(DomainEventValidationError) as raised:
        _build_llm_provider_deleted_event(payload)

    assert_that(type(raised.value), equal_to(DomainEventValidationError))


def _llm_provider_models_changed_payload(**extra) -> dict[str, object]:
    return {
        "connection_id": str(uuid4()),
        "slug": "azure-eu",
        "provider_type": "azure",
        "added_count": 2,
        "removed_count": 1,
        "repriced_count": 1,
        "added_model_ids": ["gpt-4o", "gpt-4o-mini"],
        "removed_model_ids": ["gpt-35-turbo"],
        "repriced_model_ids": ["o3"],
        "model_ids_truncated": False,
        "actor_display": "Platform Person",
        "subject_display": "Azure Europe",
        **extra,
    }


def _build_llm_provider_models_changed_event(payload: dict[str, object]):
    return EVENT_REGISTRY.build_event(
        event_name="platform.llm_provider.models_changed",
        schema_version=1,
        occurred_at=datetime.now(UTC),
        organization_id=None,
        actor=ActorIdentity(type=ActorIdentityType.USER, id=uuid4()),
        subject=SubjectIdentity(type=SubjectIdentityType.SYSTEM, id=str(uuid4())),
        correlation_id=uuid4(),
        payload=payload,
    )


def test_the_llm_provider_models_changed_event_carries_counts_and_model_ids():
    payload = _llm_provider_models_changed_payload()

    event = _build_llm_provider_models_changed_event(payload)

    assert_that(event.event_scope, equal_to(EventScope.PLATFORM))
    assert_that(event.payload, equal_to(payload))


@pytest.mark.parametrize(
    "extra", [{"api_key_last4": "a1b2"}, {"key_hint": "sk-******a1b2"}, {"input_cost_per_token": 0.000003}]
)
def test_the_llm_provider_models_changed_event_refuses_any_other_field(extra):
    with pytest.raises(DomainEventValidationError) as raised:
        _build_llm_provider_models_changed_event(_llm_provider_models_changed_payload(**extra))

    assert_that(type(raised.value), equal_to(DomainEventValidationError))


@pytest.mark.parametrize(
    "missing",
    [
        "connection_id",
        "slug",
        "provider_type",
        "added_count",
        "removed_count",
        "repriced_count",
        *MODEL_ID_LISTS,
        "model_ids_truncated",
    ],
)
def test_the_llm_provider_models_changed_event_needs_the_connection_its_counts_and_its_lists(missing):
    payload = _llm_provider_models_changed_payload()
    del payload[missing]

    with pytest.raises(DomainEventValidationError) as raised:
        _build_llm_provider_models_changed_event(payload)

    assert_that(type(raised.value), equal_to(DomainEventValidationError))


@pytest.mark.parametrize("field", MODEL_ID_LISTS)
def test_the_llm_provider_models_changed_event_lists_at_most_20_ids_each(field):
    with pytest.raises(DomainEventValidationError) as raised:
        _build_llm_provider_models_changed_event(
            _llm_provider_models_changed_payload(**{field: [f"model-{index}" for index in range(21)]})
        )

    assert_that(type(raised.value), equal_to(DomainEventValidationError))


@pytest.mark.parametrize("field", MODEL_ID_LISTS)
def test_the_llm_provider_models_changed_event_refuses_a_model_id_over_200_characters(field):
    with pytest.raises(DomainEventValidationError) as raised:
        _build_llm_provider_models_changed_event(_llm_provider_models_changed_payload(**{field: ["m" * 201]}))

    assert_that(type(raised.value), equal_to(DomainEventValidationError))


def test_the_llm_provider_models_changed_event_at_its_limits_fits_the_payload_cap():
    longest = [f"{index:02d}{'m' * 198}" for index in range(20)]
    payload = _llm_provider_models_changed_payload(
        slug="s" * 32,
        subject_display="n" * 64,
        added_count=50,
        removed_count=50,
        repriced_count=50,
        added_model_ids=longest,
        removed_model_ids=longest,
        repriced_model_ids=longest,
        model_ids_truncated=True,
    )

    event = _build_llm_provider_models_changed_event(payload)

    assert_that(event.payload, equal_to(payload))


def _llm_provider_organizations_changed_payload(**extra) -> dict[str, object]:
    return {
        "connection_id": str(uuid4()),
        "slug": "openrouter",
        "previous_organization_access": "all",
        "organization_access": "all_except",
        "added_count": 2,
        "removed_count": 0,
        "added_organization_ids": [str(uuid4()), str(uuid4())],
        "removed_organization_ids": [],
        "organization_ids_truncated": False,
        "actor_display": "Platform Person",
        "subject_display": "OpenRouter",
        **extra,
    }


def _build_llm_provider_organizations_changed_event(payload: dict[str, object]):
    return EVENT_REGISTRY.build_event(
        event_name="platform.llm_provider.organizations_changed",
        schema_version=1,
        occurred_at=datetime.now(UTC),
        organization_id=None,
        actor=ActorIdentity(type=ActorIdentityType.USER, id=uuid4()),
        subject=SubjectIdentity(type=SubjectIdentityType.SYSTEM, id=str(uuid4())),
        correlation_id=uuid4(),
        payload=payload,
    )


def test_the_llm_provider_organizations_changed_event_carries_the_modes_counts_and_ids():
    payload = _llm_provider_organizations_changed_payload()

    event = _build_llm_provider_organizations_changed_event(payload)

    assert_that(event.event_scope, equal_to(EventScope.PLATFORM))
    assert_that(event.payload, equal_to(payload))


@pytest.mark.parametrize("extra", [{"organization_names": ["Acme"]}, {"api_key_last4": "a1b2"}])
def test_the_llm_provider_organizations_changed_event_refuses_any_other_field(extra):
    with pytest.raises(DomainEventValidationError) as raised:
        _build_llm_provider_organizations_changed_event(_llm_provider_organizations_changed_payload(**extra))

    assert_that(type(raised.value), equal_to(DomainEventValidationError))


@pytest.mark.parametrize(
    "missing",
    [
        "connection_id",
        "slug",
        "previous_organization_access",
        "organization_access",
        "added_count",
        "removed_count",
        *ORGANIZATION_ID_LISTS,
        "organization_ids_truncated",
    ],
)
def test_the_llm_provider_organizations_changed_event_needs_the_connection_its_modes_counts_and_lists(missing):
    payload = _llm_provider_organizations_changed_payload()
    del payload[missing]

    with pytest.raises(DomainEventValidationError) as raised:
        _build_llm_provider_organizations_changed_event(payload)

    assert_that(type(raised.value), equal_to(DomainEventValidationError))


@pytest.mark.parametrize("field", ["previous_organization_access", "organization_access"])
def test_the_llm_provider_organizations_changed_event_refuses_an_unknown_mode(field):
    with pytest.raises(DomainEventValidationError) as raised:
        _build_llm_provider_organizations_changed_event(_llm_provider_organizations_changed_payload(**{field: "some"}))

    assert_that(type(raised.value), equal_to(DomainEventValidationError))


def _llm_provider_platform_features_changed_payload(**extra) -> dict[str, object]:
    return {
        "connection_id": str(uuid4()),
        "slug": "openrouter",
        "platform_features": False,
        "actor_display": "Platform Person",
        "subject_display": "OpenRouter",
        **extra,
    }


def _build_llm_provider_platform_features_changed_event(payload: dict[str, object]):
    return EVENT_REGISTRY.build_event(
        event_name="platform.llm_provider.platform_features_changed",
        schema_version=1,
        occurred_at=datetime.now(UTC),
        organization_id=None,
        actor=ActorIdentity(type=ActorIdentityType.USER, id=uuid4()),
        subject=SubjectIdentity(type=SubjectIdentityType.SYSTEM, id=str(uuid4())),
        correlation_id=uuid4(),
        payload=payload,
    )


def test_the_llm_provider_platform_features_changed_event_carries_the_new_setting():
    payload = _llm_provider_platform_features_changed_payload()

    event = _build_llm_provider_platform_features_changed_event(payload)

    assert_that(event.event_scope, equal_to(EventScope.PLATFORM))
    assert_that(event.payload, equal_to(payload))


@pytest.mark.parametrize("extra", [{"organization_access": "all"}, {"api_key_last4": "a1b2"}])
def test_the_llm_provider_platform_features_changed_event_refuses_any_other_field(extra):
    with pytest.raises(DomainEventValidationError) as raised:
        _build_llm_provider_platform_features_changed_event(_llm_provider_platform_features_changed_payload(**extra))

    assert_that(type(raised.value), equal_to(DomainEventValidationError))


@pytest.mark.parametrize("field", ORGANIZATION_ID_LISTS)
def test_the_llm_provider_organizations_changed_event_lists_at_most_20_ids_each(field):
    with pytest.raises(DomainEventValidationError) as raised:
        _build_llm_provider_organizations_changed_event(
            _llm_provider_organizations_changed_payload(**{field: [str(uuid4()) for _ in range(21)]})
        )

    assert_that(type(raised.value), equal_to(DomainEventValidationError))


@pytest.mark.parametrize("field", ORGANIZATION_ID_LISTS)
def test_the_llm_provider_organizations_changed_event_lists_only_organization_ids(field):
    with pytest.raises(DomainEventValidationError) as raised:
        _build_llm_provider_organizations_changed_event(
            _llm_provider_organizations_changed_payload(**{field: ["Acme"]})
        )

    assert_that(type(raised.value), equal_to(DomainEventValidationError))


def test_the_llm_provider_organizations_changed_event_at_its_limits_fits_the_payload_cap():
    payload = _llm_provider_organizations_changed_payload(
        slug="s" * 32,
        subject_display="n" * 64,
        previous_organization_access="all_except",
        organization_access="only",
        added_count=1000,
        removed_count=1000,
        added_organization_ids=[str(uuid4()) for _ in range(20)],
        removed_organization_ids=[str(uuid4()) for _ in range(20)],
        organization_ids_truncated=True,
    )

    event = _build_llm_provider_organizations_changed_event(payload)

    assert_that(event.payload, equal_to(payload))
