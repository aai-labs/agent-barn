"""The deployment's default decision model: a slug the Platform uses until one is chosen."""

from hamcrest import assert_that, equal_to

from api.core.config import Config


def test_jev_answers_by_default():
    config = Config(
        db_connection_url="postgresql://user:pass@localhost:5432/db",
        secret_signing_key="signing-key",
        platform_admin_credentials="admin@example.com:StrongPass123",
        organization_default_llm_budget_usd=100,
        agent_default_llm_budget_usd=25,
    )

    assert_that(config.decision_default_model, equal_to("openrouter/typesafe/jev-1.14"))
