from unittest.mock import Mock

import pytest
from hamcrest import assert_that, equal_to, is_

from api.domains.agents.event_handlers import AgentFailureEmailHandler, AgentLifecycleEmailHandler
from api.domains.analytics.event_handlers import ProductAnalyticsHandler
from api.domains.events.catalog import (
    AGENT_ACCESS_GRANTED,
    AGENT_ACCESS_REVOKED,
    AGENT_CRASHED,
    AGENT_CREATED,
    AGENT_DELETED,
    AGENT_FAILED,
    AGENT_FAILURE_EMAIL_HANDLER,
    AGENT_FILE_SYNC_ENABLED,
    AGENT_GENERAL_ACCESS_CHANGED,
    AGENT_LIFECYCLE_EMAIL_HANDLER,
    AGENT_MEMORY_DISABLED,
    AGENT_MEMORY_ENABLED,
    AGENT_SECRET_ADDED,
    AGENT_SECRET_REMOVED,
    AGENT_SECRET_UPDATED,
    AGENT_STARTED,
    AGENT_STOPPED,
    AGENT_TEMPLATE_OVERRIDE_DRAFT_SAVED,
    AGENT_TEMPLATE_OVERRIDE_PUBLISHED,
    AGENT_TEMPLATE_OVERRIDE_SELECTED,
    AGENT_UPDATED,
    COMMUNICATION_CONNECTION_CREATED,
    COMMUNICATION_CONNECTION_HEALTH_CHANGED,
    COMMUNICATION_CONNECTION_RECONNECT_REQUESTED,
    COMMUNICATION_DELIVERY_DEAD_LETTERED,
    COMMUNICATION_DELIVERY_RECOVERED,
    COMMUNICATION_DELIVERY_RETRY_REQUESTED,
    EVENT_REGISTRY,
    ORGANIZATION_CREATED,
    ORGANIZATION_DELETED,
    ORGANIZATION_LLM_BUDGET_EMAIL_HANDLER,
    ORGANIZATION_LLM_BUDGET_EXHAUSTED,
    ORGANIZATION_LLM_BUDGET_THRESHOLD_REACHED,
    ORGANIZATION_MCP_SERVER_CREATED,
    ORGANIZATION_MCP_SERVER_UPDATED,
    ORGANIZATION_MEMBER_ADDED,
    ORGANIZATION_MEMBER_REMOVED,
    ORGANIZATION_MODEL_ALLOWLIST_CHANGED,
    ORGANIZATION_OWNERSHIP_TRANSFERRED,
    ORGANIZATION_ROLE_CHANGED,
    ORGANIZATION_SUBSCRIPTION_CHANGED,
    ORGANIZATION_SUBSCRIPTION_ENDED,
    ORGANIZATION_TRIAL_EXPIRY_HANDLER,
    ORGANIZATION_UPDATED,
    ORGANIZATION_VALUE_SETTINGS_CHANGED,
    PLATFORM_USER_PRIVILEGE_GRANTED,
    PLATFORM_USER_PRIVILEGE_REVOKED,
    PLAYBOOK_EXTRACTION_REQUESTED,
    PRODUCT_ANALYTICS_HANDLER,
    SECURITY_AUDIT_HANDLER,
    SHARED_TRANSCRIPT_CREATED,
    SHARED_TRANSCRIPT_REVOKED,
    TELEGRAM_ACCOUNT_LINKED,
    TELEGRAM_ACCOUNT_UNLINKED,
    TELEGRAM_FIRST_MESSAGE_RECEIVED,
    TEMPLATE_CREATED,
    TEMPLATE_DELETED,
    TEMPLATE_UPDATED,
    USER_LOGGED_IN,
    USER_ONBOARDING_COMPLETED,
    USER_SIGNED_UP,
)
from api.domains.events.handlers import EventHandlerRegistry
from api.domains.events.security_audit import SecurityAuditProjection
from api.domains.organizations.event_handlers import OrganizationBudgetEmailHandler, OrganizationTrialExpiryHandler


def _build_production_handler_registry() -> EventHandlerRegistry:
    return EventHandlerRegistry(
        [
            AgentLifecycleEmailHandler(repository=Mock(), email_service=Mock(), config=Mock()),
            AgentFailureEmailHandler(repository=Mock(), authorization=Mock(), email_service=Mock(), config=Mock()),
            SecurityAuditProjection(repository=Mock()),
            OrganizationBudgetEmailHandler(repository=Mock(), email_service=Mock()),
            OrganizationTrialExpiryHandler(repository=Mock(), event_delivery_dispatcher=Mock()),
            ProductAnalyticsHandler(
                config=Mock(),
                installation_repository=Mock(),
                organization_user_repository=Mock(),
                organization_repository=Mock(),
                user_repository=Mock(),
                posthog_client=Mock(),
            ),
        ]
    )


@pytest.mark.parametrize(
    ("event_name", "expected_handlers"),
    [
        (AGENT_CREATED, {PRODUCT_ANALYTICS_HANDLER}),
        (ORGANIZATION_CREATED, {PRODUCT_ANALYTICS_HANDLER}),
        (ORGANIZATION_UPDATED, {PRODUCT_ANALYTICS_HANDLER}),
        (ORGANIZATION_DELETED, {PRODUCT_ANALYTICS_HANDLER}),
        (USER_LOGGED_IN, {PRODUCT_ANALYTICS_HANDLER}),
        (USER_SIGNED_UP, {PRODUCT_ANALYTICS_HANDLER}),
        (USER_ONBOARDING_COMPLETED, {PRODUCT_ANALYTICS_HANDLER}),
        (TELEGRAM_ACCOUNT_LINKED, {PRODUCT_ANALYTICS_HANDLER}),
        (TELEGRAM_ACCOUNT_UNLINKED, {PRODUCT_ANALYTICS_HANDLER}),
        (TELEGRAM_FIRST_MESSAGE_RECEIVED, {PRODUCT_ANALYTICS_HANDLER}),
        (AGENT_UPDATED, {SECURITY_AUDIT_HANDLER, PRODUCT_ANALYTICS_HANDLER}),
        (AGENT_STARTED, {AGENT_LIFECYCLE_EMAIL_HANDLER, PRODUCT_ANALYTICS_HANDLER}),
        (AGENT_STOPPED, {AGENT_LIFECYCLE_EMAIL_HANDLER, PRODUCT_ANALYTICS_HANDLER}),
        (AGENT_FAILED, {AGENT_FAILURE_EMAIL_HANDLER}),
        (AGENT_CRASHED, {AGENT_FAILURE_EMAIL_HANDLER}),
        (AGENT_DELETED, {SECURITY_AUDIT_HANDLER, PRODUCT_ANALYTICS_HANDLER}),
        (ORGANIZATION_MEMBER_ADDED, {SECURITY_AUDIT_HANDLER, PRODUCT_ANALYTICS_HANDLER}),
        (ORGANIZATION_MEMBER_REMOVED, {SECURITY_AUDIT_HANDLER, PRODUCT_ANALYTICS_HANDLER}),
        (ORGANIZATION_ROLE_CHANGED, {SECURITY_AUDIT_HANDLER, PRODUCT_ANALYTICS_HANDLER}),
        (ORGANIZATION_OWNERSHIP_TRANSFERRED, {SECURITY_AUDIT_HANDLER, PRODUCT_ANALYTICS_HANDLER}),
        (
            ORGANIZATION_LLM_BUDGET_EXHAUSTED,
            {ORGANIZATION_LLM_BUDGET_EMAIL_HANDLER, ORGANIZATION_TRIAL_EXPIRY_HANDLER, PRODUCT_ANALYTICS_HANDLER},
        ),
        (ORGANIZATION_LLM_BUDGET_THRESHOLD_REACHED, {ORGANIZATION_LLM_BUDGET_EMAIL_HANDLER}),
        (AGENT_ACCESS_GRANTED, {SECURITY_AUDIT_HANDLER}),
        (COMMUNICATION_CONNECTION_CREATED, {PRODUCT_ANALYTICS_HANDLER}),
        (ORGANIZATION_SUBSCRIPTION_CHANGED, {SECURITY_AUDIT_HANDLER, PRODUCT_ANALYTICS_HANDLER}),
        (ORGANIZATION_SUBSCRIPTION_ENDED, {SECURITY_AUDIT_HANDLER}),
        (ORGANIZATION_MCP_SERVER_CREATED, {SECURITY_AUDIT_HANDLER, PRODUCT_ANALYTICS_HANDLER}),
        (ORGANIZATION_MCP_SERVER_UPDATED, {SECURITY_AUDIT_HANDLER}),
        (AGENT_MEMORY_ENABLED, {SECURITY_AUDIT_HANDLER, PRODUCT_ANALYTICS_HANDLER}),
        (AGENT_MEMORY_DISABLED, {SECURITY_AUDIT_HANDLER}),
        (AGENT_FILE_SYNC_ENABLED, {SECURITY_AUDIT_HANDLER, PRODUCT_ANALYTICS_HANDLER}),
        (SHARED_TRANSCRIPT_CREATED, {SECURITY_AUDIT_HANDLER, PRODUCT_ANALYTICS_HANDLER}),
        (SHARED_TRANSCRIPT_REVOKED, {SECURITY_AUDIT_HANDLER}),
        (PLAYBOOK_EXTRACTION_REQUESTED, {SECURITY_AUDIT_HANDLER, PRODUCT_ANALYTICS_HANDLER}),
        (TEMPLATE_CREATED, {SECURITY_AUDIT_HANDLER}),
    ],
)
def test_product_analytics_is_added_to_exactly_the_slice_events(event_name, expected_handlers):
    assert_that(set(EVENT_REGISTRY.handler_names_for(event_name, 1)), equal_to(expected_handlers))


def test_every_catalog_handler_name_has_a_registered_handler():
    """Regression test: every handler name a Domain Event declares in the catalog must
    resolve to a registered Event Handler, or its deliveries permanently dead-letter
    with UNKNOWN_HANDLER as soon as a worker claims them."""
    handlers = _build_production_handler_registry()

    for event_name in (
        AGENT_CREATED,
        ORGANIZATION_ROLE_CHANGED,
        AGENT_ACCESS_GRANTED,
        AGENT_ACCESS_REVOKED,
        AGENT_GENERAL_ACCESS_CHANGED,
        AGENT_STARTED,
        AGENT_STOPPED,
        AGENT_TEMPLATE_OVERRIDE_DRAFT_SAVED,
        AGENT_TEMPLATE_OVERRIDE_PUBLISHED,
        AGENT_TEMPLATE_OVERRIDE_SELECTED,
        PLATFORM_USER_PRIVILEGE_GRANTED,
        PLATFORM_USER_PRIVILEGE_REVOKED,
        AGENT_UPDATED,
        AGENT_DELETED,
        AGENT_SECRET_ADDED,
        AGENT_SECRET_UPDATED,
        AGENT_SECRET_REMOVED,
        TEMPLATE_CREATED,
        TEMPLATE_UPDATED,
        TEMPLATE_DELETED,
        ORGANIZATION_MODEL_ALLOWLIST_CHANGED,
        ORGANIZATION_VALUE_SETTINGS_CHANGED,
        ORGANIZATION_MEMBER_ADDED,
        ORGANIZATION_MEMBER_REMOVED,
        ORGANIZATION_OWNERSHIP_TRANSFERRED,
        COMMUNICATION_CONNECTION_HEALTH_CHANGED,
        COMMUNICATION_CONNECTION_RECONNECT_REQUESTED,
        COMMUNICATION_DELIVERY_DEAD_LETTERED,
        COMMUNICATION_DELIVERY_RETRY_REQUESTED,
        COMMUNICATION_DELIVERY_RECOVERED,
        ORGANIZATION_LLM_BUDGET_THRESHOLD_REACHED,
        ORGANIZATION_LLM_BUDGET_EXHAUSTED,
        COMMUNICATION_CONNECTION_CREATED,
        ORGANIZATION_SUBSCRIPTION_CHANGED,
        ORGANIZATION_MCP_SERVER_CREATED,
        AGENT_MEMORY_ENABLED,
        AGENT_FILE_SYNC_ENABLED,
        SHARED_TRANSCRIPT_CREATED,
        PLAYBOOK_EXTRACTION_REQUESTED,
    ):
        for handler_name in EVENT_REGISTRY.handler_names_for(event_name, 1):
            assert_that(handlers.supports(handler_name, event_name, 1), is_(True))


@pytest.mark.parametrize("event_name", ["agent.file_sync.disabled"])
def test_file_sync_switch_events_reach_only_the_security_audit(event_name):
    handler_names = {
        definition.event_name: definition.handler_names
        for definition in EVENT_REGISTRY.list_definitions()
        if definition.schema_version == 1
    }

    assert_that(handler_names.get(event_name), equal_to((SECURITY_AUDIT_HANDLER,)))
    assert_that(_build_production_handler_registry().supports(SECURITY_AUDIT_HANDLER, event_name, 1), is_(True))


@pytest.mark.parametrize(
    "event_name",
    [
        "platform.llm_provider.created",
        "platform.llm_provider.deleted",
        "platform.llm_provider.models_changed",
        "platform.llm_provider.organizations_changed",
        "platform.llm_provider.platform_features_changed",
    ],
)
def test_the_llm_provider_events_reach_only_the_security_audit(event_name):
    handler_names = {
        definition.event_name: definition.handler_names
        for definition in EVENT_REGISTRY.list_definitions()
        if definition.schema_version == 1
    }

    assert_that(handler_names.get(event_name), equal_to((SECURITY_AUDIT_HANDLER,)))
    assert_that(_build_production_handler_registry().supports(SECURITY_AUDIT_HANDLER, event_name, 1), is_(True))
