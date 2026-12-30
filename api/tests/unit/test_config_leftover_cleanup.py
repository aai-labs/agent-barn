"""The leftover cleanup's switch: off unless a deployment turns it on."""

import pytest
from hamcrest import assert_that, equal_to

from api.core.config import Config


def _config(**values) -> Config:
    return Config(
        db_connection_url="postgresql://user:pass@localhost:5432/db",
        secret_signing_key="signing-key",
        platform_admin_credentials="admin@example.com:StrongPass123",
        organization_default_llm_budget_usd=100,
        agent_default_llm_budget_usd=25,
        **values,
    )


@pytest.mark.parametrize(
    ("value", "enabled"), [(None, False), ("", False), ("  ", False), ("false", False), ("true", True)]
)
def test_the_cleanup_is_off_unless_turned_on(value, enabled, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("AGENT_LEFTOVER_CLEANUP_ENABLED", raising=False)
    config = _config() if value is None else _config(agent_leftover_cleanup_enabled=value)
    assert_that(config.agent_leftover_cleanup_enabled, equal_to(enabled))
