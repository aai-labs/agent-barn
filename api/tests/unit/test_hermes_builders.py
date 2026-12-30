import importlib.util
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID

import pytest
import yaml
from kubernetes import client

from api.core.config import Config
from api.domains.agent_sizes.models import (
    STANDARD_CPU_LIMIT_MILLICORES,
    STANDARD_CPU_REQUEST_MILLICORES,
    STANDARD_MEMORY_LIMIT_BYTES,
    STANDARD_MEMORY_REQUEST_BYTES,
)
from api.domains.agents.builders import (
    agentbarn_telegram_env,
    build_hermes_config_map,
    build_hermes_deployment,
    build_hermes_gateway_config,
    build_secret_hermes_runtime,
    build_service,
    container_resources,
    native_discord_env,
    native_slack_env,
    native_telegram_env,
    native_whatsapp_env,
    runtime_teams_env,
    slack_bot_policy,
)
from api.domains.agents.builders.artifacts import (
    ARTIFACT_INSTRUCTIONS,
    ARTIFACT_INSTRUCTIONS_WITH_CHAT_ATTACHMENTS,
)
from api.domains.agents.builders.common import BOT_CONFIG_ROOT, BOT_SECRET_ROOT
from api.domains.agents.builders.hermes import (
    BOT_ENV_DIR,
    HERMES_BOOT_RUN_PY,
    HERMES_BOOTLOADER_FOOTER,
    HERMES_DEFAULT_MAX_TURNS,
    HERMES_START_SH,
    bot_gateway_config,
    bot_passthrough_names,
    with_passthrough_placeholders,
)
from api.domains.agents.runtime_policy import build_precedence_policy_md, build_scheduled_runs_policy_md
from api.domains.communications.models import ConversationLocation
from api.domains.communications.plugins.agentbarn_telegram import AgentBarnTelegramRuntime
from api.domains.egress.pod_settings import proxy_environment
from api.domains.file_sync.rules import rules_manifest

_AGENT_ID = UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
_ORG_ID = UUID("11111111-2222-3333-4444-555555555555")
_NS = "agent-farm"
_LISTEN_IN_CHECK = Path(__file__).parents[2] / "domains" / "agents" / "scripts" / "hermes" / "listen-in-check.py"
_LISTENING_CONFIG = {
    "plugins": {"enabled": ["telemetry-push", "agentbarn-listen-in"]},
    "slack": {"reply_in_thread": True, "free_response_channels": ["C1"]},
    "discord": {"require_mention": True, "free_response_channels": ["channel-1"]},
    "telegram": {"free_response_chats": ["-1001"]},
}

# The Standard size, which every Agent ran on before sizes existed.
STANDARD = container_resources(
    cpu_request_millicores=STANDARD_CPU_REQUEST_MILLICORES,
    cpu_limit_millicores=STANDARD_CPU_LIMIT_MILLICORES,
    memory_request_bytes=STANDARD_MEMORY_REQUEST_BYTES,
    memory_limit_bytes=STANDARD_MEMORY_LIMIT_BYTES,
)


def test_gateway_config_is_headless_and_keeps_telemetry() -> None:
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000")

    assert config["display"]["platforms"] == {}
    assert config["plugins"]["enabled"] == [
        "telemetry-push",
        "agentbarn-tasks",
        "agentbarn-workflows",
        "agentbarn-notices",
    ]
    assert "slack" not in config
    assert "telegram" not in config
    assert "discord" not in config


def test_native_slack_config_enables_the_observer_and_ignores_unknown_dms() -> None:
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000", native_slack=True)

    assert config["plugins"]["enabled"] == [
        "telemetry-push",
        "agentbarn-tasks",
        "agentbarn-workflows",
        "agentbarn-notices",
        "agentbarn-observer",
        "agentbarn-slack-access",
    ]
    assert config["slack"]["unauthorized_dm_behavior"] == "ignore"
    assert config["platforms"]["slack"]["extra"]["markdown_blocks"] is True
    assert config["display"]["platforms"]["slack"]["tool_progress"] == "off"
    assert config["display"]["platforms"]["slack"]["interim_assistant_messages"] is False

    verbose = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000", native_slack=True, verbose_mode=True)
    assert verbose["display"]["platforms"]["slack"]["tool_progress"] == "all"
    assert verbose["display"]["platforms"]["slack"]["tool_progress_grouping"] == "accumulate"
    assert verbose["display"]["platforms"]["slack"]["interim_assistant_messages"] is True


def test_config_map_ships_the_listen_in_guard_but_only_listening_agents_enable_it() -> None:
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000", native_discord=True)
    config_map = build_hermes_config_map(
        _AGENT_ID, _ORG_ID, _NS, "soul", "identity", "user", "tools", "agents", "boot", "heartbeat", config
    )

    assert "agentbarn-listen-in" not in config["plugins"]["enabled"]
    for key, target in (
        ("agentbarn-listen-in-plugin.yaml", "plugin.yaml"),
        ("agentbarn-listen-in-init.py", "__init__.py"),
    ):
        assert key in config_map.data
        assert f"cp /app/config/{key} /opt/data/plugins/agentbarn-listen-in/{target}" in config_map.data["start.sh"]


def test_native_slack_env_ignores_listen_in_channels() -> None:
    credentials = {"bot_token": "xoxb-1", "app_token": "xapp-1"}
    settings = {"group_policy": "allowlist", "channel_ids": ["C1"]}

    assert native_slack_env({**settings, "listen_in_channel_ids": ["C1"]}, credentials) == native_slack_env(
        settings, credentials
    )


def test_native_slack_env_maps_connection_policy() -> None:
    credentials = {"bot_token": "xoxb-1", "app_token": "xapp-1"}

    locked = native_slack_env(
        {"group_policy": "allowlist", "channel_ids": ["C1", "C2"], "dm_policy": "off"},
        credentials,
    )
    assert locked["SLACK_BOT_TOKEN"] == "xoxb-1"
    assert locked["SLACK_APP_TOKEN"] == "xapp-1"
    assert locked["SLACK_ALLOWED_CHANNELS"] == "C1,C2"
    assert locked["SLACK_DISABLE_DMS"] == "true"
    assert locked["SLACK_ALLOW_ALL_USERS"] == "true"
    assert locked["AGENTBARN_SLACK_DM_POLICY"] == "off"
    assert locked["AGENTBARN_SLACK_GROUP_POLICY"] == "allowlist"
    assert locked["SLACK_THREAD_REQUIRE_MENTION"] == "true"

    open_env = native_slack_env(
        {
            "group_policy": "open",
            "dm_policy": "allowlist",
            "dm_user_ids": ["U1"],
            "thread_mention_policy": "start_only",
        },
        credentials,
    )
    assert "SLACK_ALLOWED_CHANNELS" not in open_env
    assert open_env["SLACK_DISABLE_DMS"] == "false"
    assert open_env["AGENTBARN_SLACK_DM_ALLOWED_USERS"] == "U1"
    assert "SLACK_ALLOWED_USERS" not in open_env
    assert open_env["AGENTBARN_SLACK_DM_POLICY"] == "allowlist"
    assert open_env["AGENTBARN_SLACK_GROUP_POLICY"] == "open"
    assert open_env["SLACK_ALLOW_ALL_USERS"] == "true"
    assert open_env["SLACK_THREAD_REQUIRE_MENTION"] == "false"
    assert open_env["SLACK_HOME_CHANNEL"] == "__agentbarn_no_home_channel__"

    home = native_slack_env(
        {},
        credentials,
        ConversationLocation(id="C9", type="CHANNEL", display_name="alerts", thread_id="1700000000.000100"),
    )
    assert home["SLACK_HOME_CHANNEL"] == "C9"
    assert home["SLACK_HOME_CHANNEL_NAME"] == "alerts"
    assert home["SLACK_HOME_CHANNEL_THREAD_ID"] == "1700000000.000100"


def test_native_discord_config_enables_observer_and_maps_verbose_mode() -> None:
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000", native_discord=True)

    assert config["plugins"]["enabled"] == [
        "telemetry-push",
        "agentbarn-tasks",
        "agentbarn-workflows",
        "agentbarn-notices",
        "agentbarn-observer",
    ]
    assert config["discord"] == {"require_mention": True, "thread_require_mention": True}
    assert config["display"]["platforms"]["discord"]["tool_progress"] == "off"

    verbose = build_hermes_gateway_config(
        "litellm/gpt-5", "http://litellm:4000", native_discord=True, verbose_mode=True
    )
    assert verbose["display"]["platforms"]["discord"]["tool_progress"] == "all"
    assert verbose["display"]["platforms"]["discord"]["tool_progress_grouping"] == "accumulate"
    assert verbose["display"]["platforms"]["discord"]["interim_assistant_messages"] is True


def test_native_discord_config_follows_require_mention() -> None:
    config = build_hermes_gateway_config(
        "litellm/gpt-5", "http://litellm:4000", native_discord=True, discord_require_mention=False
    )

    assert config["discord"] == {"require_mention": False, "thread_require_mention": False}


def test_native_discord_env_maps_hermes_authorization_gates() -> None:
    settings = {
        "allowed_channel_ids": ["channel-1"],
        "allowed_user_ids": ["user-1"],
        "allowed_role_ids": ["role-1"],
        "allow_all_users": False,
        "home_channel_id": "channel-home",
    }

    env = native_discord_env(settings, {"bot_token": "discord-token"})

    assert env["DISCORD_BOT_TOKEN"] == "discord-token"
    assert env["DISCORD_ALLOW_ALL_USERS"] == "false"
    assert env["DISCORD_ALLOWED_CHANNELS"] == "channel-1"
    assert env["DISCORD_ALLOWED_USERS"] == "user-1"
    assert env["DISCORD_ALLOWED_ROLES"] == "role-1"
    assert env["DISCORD_HOME_CHANNEL"] == "channel-home"
    assert "AGENTBARN_DISCORD_POLICY" not in env


def test_native_discord_env_ignores_listen_in_channels() -> None:
    credentials = {"bot_token": "discord-token"}
    settings = {"allowed_channel_ids": ["channel-1"]}

    assert native_discord_env({**settings, "listen_in_channel_ids": ["channel-1"]}, credentials) == native_discord_env(
        settings, credentials
    )


def test_native_discord_env_uses_a_sentinel_when_home_is_unset() -> None:
    env = native_discord_env({}, {"bot_token": "discord-token"})

    assert env["DISCORD_HOME_CHANNEL"] == "__agentbarn_no_home_channel__"


_TELEGRAM_TOKEN = {"bot_token": "123:abc"}


def test_native_telegram_config_ignores_unknown_dms() -> None:
    config = build_hermes_gateway_config(
        "litellm/gpt-5", "http://litellm:4000", telegram_settings={"group_policy": "open"}
    )

    assert config["plugins"]["enabled"] == [
        "telemetry-push",
        "agentbarn-tasks",
        "agentbarn-workflows",
        "agentbarn-notices",
        "agentbarn-observer",
    ]
    assert config["telegram"] == {"unauthorized_dm_behavior": "ignore"}
    assert config["display"]["platforms"]["telegram"]["tool_progress"] == "off"


def test_native_telegram_config_closes_groups_without_an_allowlist() -> None:
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000", telegram_settings={})

    assert config["telegram"]["group_allow_from"] == []


def test_native_telegram_config_treats_blank_chat_ids_as_no_allowlist() -> None:
    # Hermes reads a missing chat allowlist as "any group", so blanks must close groups.
    config = build_hermes_gateway_config(
        "litellm/gpt-5", "http://litellm:4000", telegram_settings={"allowed_chat_ids": [""], "dm_policy": "open"}
    )

    assert config["telegram"]["group_allow_from"] == []


def test_native_telegram_config_shows_tool_progress_in_verbose_mode() -> None:
    config = build_hermes_gateway_config(
        "litellm/gpt-5", "http://litellm:4000", telegram_settings={}, verbose_mode=True
    )

    assert config["display"]["platforms"]["telegram"]["tool_progress"] == "all"


def test_native_telegram_env_confines_groups_to_the_allowlist_and_requires_mentions() -> None:
    env = native_telegram_env({"allowed_chat_ids": ["-1001"], "allowed_user_ids": ["111"]}, _TELEGRAM_TOKEN)

    assert env == {
        "TELEGRAM_BOT_TOKEN": "123:abc",
        "TELEGRAM_REQUIRE_MENTION": "true",
        "TELEGRAM_ALLOWED_CHATS": "-1001",
        "TELEGRAM_GROUP_ALLOWED_CHATS": "-1001",
        "TELEGRAM_HOME_CHANNEL": "__agentbarn_no_home_channel__",
    }


def test_native_telegram_env_ignores_listen_in_groups() -> None:
    settings = {"allowed_chat_ids": ["-1001"]}

    assert native_telegram_env({**settings, "listen_in_chat_ids": ["-1001"]}, _TELEGRAM_TOKEN) == native_telegram_env(
        settings, _TELEGRAM_TOKEN
    )


def test_native_telegram_env_opens_groups_and_dms() -> None:
    env = native_telegram_env({"group_policy": "open", "dm_policy": "open"}, _TELEGRAM_TOKEN)

    assert env["TELEGRAM_GROUP_ALLOWED_CHATS"] == "*"
    assert "TELEGRAM_ALLOWED_CHATS" not in env
    assert env["TELEGRAM_ALLOW_ALL_USERS"] == "true"


def test_native_telegram_env_maps_the_dm_allowlist() -> None:
    env = native_telegram_env({"dm_policy": "allowlist", "allowed_user_ids": ["111"]}, _TELEGRAM_TOKEN)

    assert env["TELEGRAM_ALLOWED_USERS"] == "111"
    assert "TELEGRAM_GROUP_ALLOWED_CHATS" not in env
    assert "TELEGRAM_ALLOW_ALL_USERS" not in env


_WHATSAPP_DEFAULTS = {
    "dm_policy": "allowlist",
    "allowed_numbers": ["15551234567"],
    "group_policy": "off",
    "allowed_group_ids": [],
    "require_mention": True,
}


def test_native_whatsapp_config_hands_the_connection_policy_to_the_adapter() -> None:
    config = build_hermes_gateway_config(
        "litellm/gpt-5", "http://litellm:4000", whatsapp_settings=_WHATSAPP_DEFAULTS, native_slack=True
    )

    assert config["plugins"]["enabled"][-2:] == ["agentbarn-observer", "agentbarn-slack-access"]
    assert config["platforms"]["slack"] == {"extra": {"markdown_blocks": True}}
    assert config["platforms"]["whatsapp"] == {
        "extra": {
            "dm_policy": "allowlist",
            "allow_from": ["15551234567"],
            "group_policy": "disabled",
            "group_allow_from": [],
            "require_mention": True,
        }
    }
    assert config["display"]["platforms"]["whatsapp"]["tool_progress"] == "off"


def test_native_whatsapp_config_maps_open_and_allowlisted_groups() -> None:
    settings = {**_WHATSAPP_DEFAULTS, "dm_policy": "off", "group_policy": "allowlist"}
    settings["allowed_group_ids"] = ["120363001234567890@g.us"]

    extra = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000", whatsapp_settings=settings)[
        "platforms"
    ]["whatsapp"]["extra"]

    assert extra["dm_policy"] == "disabled"
    assert extra["group_policy"] == "allowlist"
    assert extra["group_allow_from"] == ["120363001234567890@g.us"]


def test_native_whatsapp_env_gives_the_bridge_only_the_allowed_numbers_for_dm_only_access() -> None:
    assert native_whatsapp_env({**_WHATSAPP_DEFAULTS, "allowed_numbers": ["15551234567", "251911234567"]}) == {
        "WHATSAPP_ENABLED": "true",
        "WHATSAPP_MODE": "bot",
        "WHATSAPP_ALLOWED_USERS": "15551234567,251911234567",
        "WHATSAPP_ALLOW_ALL_USERS": "true",
        "WHATSAPP_HOME_CHANNEL": "__agentbarn_no_home_channel__",
    }


def test_native_whatsapp_env_keeps_the_bridge_closed_without_allowed_numbers() -> None:
    assert native_whatsapp_env({**_WHATSAPP_DEFAULTS, "allowed_numbers": []})["WHATSAPP_ALLOWED_USERS"] == ""


def test_native_whatsapp_env_lets_group_and_open_dm_senders_through_the_bridge() -> None:
    # The bridge's sender gate also applies in groups, so the adapter's policy decides there.
    assert native_whatsapp_env({**_WHATSAPP_DEFAULTS, "group_policy": "allowlist"})["WHATSAPP_ALLOWED_USERS"] == "*"
    assert native_whatsapp_env({**_WHATSAPP_DEFAULTS, "dm_policy": "open"})["WHATSAPP_ALLOWED_USERS"] == "*"


def test_native_whatsapp_self_chat_answers_only_the_owner_and_marks_replies() -> None:
    settings = {**_WHATSAPP_DEFAULTS, "mode": "self_chat", "dm_policy": "open", "group_policy": "open"}

    extra = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000", whatsapp_settings=settings)[
        "platforms"
    ]["whatsapp"]["extra"]
    env = native_whatsapp_env(settings)

    # The bridge passes only the owner's Message yourself chat, so the access settings are ignored.
    assert env["WHATSAPP_MODE"] == "self-chat"
    assert env["WHATSAPP_ALLOWED_USERS"] == "*"
    assert extra["group_policy"] == "disabled"
    assert extra["reply_prefix"] == "🤖 "


def test_native_telegram_env_sets_the_home_chat() -> None:
    env = native_telegram_env({"home_channel_id": "-1009"}, _TELEGRAM_TOKEN)

    assert env["TELEGRAM_HOME_CHANNEL"] == "-1009"


def test_runtime_teams_config_enables_observer_and_verbose_progress() -> None:
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000", runtime_teams=True, verbose_mode=True)

    assert "agentbarn-observer" in config["plugins"]["enabled"]
    assert config["display"]["platforms"]["teams"] == {
        "tool_progress": "all",
        "tool_progress_grouping": "accumulate",
        "interim_assistant_messages": True,
        "long_running_notifications": False,
    }


def test_runtime_teams_env_keeps_credentials_in_the_secret_and_sets_home() -> None:
    env = runtime_teams_env(
        {"home_channel_id": "19:home@thread.tacv2"},
        {"app_id": "app-id", "app_password": "secret", "tenant_id": "tenant-id"},
    )

    assert env == {
        "TEAMS_CLIENT_ID": "app-id",
        "TEAMS_CLIENT_SECRET": "secret",
        "TEAMS_TENANT_ID": "tenant-id",
        "TEAMS_ALLOW_ALL_USERS": "true",
        "TEAMS_PORT": "3978",
        "TEAMS_HOME_CHANNEL": "19:home@thread.tacv2",
    }


def test_runtime_teams_env_uses_no_home_sentinel() -> None:
    env = runtime_teams_env({}, {"app_id": "app-id", "app_password": "secret", "tenant_id": "tenant-id"})

    assert env["TEAMS_HOME_CHANNEL"] == "__agentbarn_no_home_channel__"


def test_runtime_does_not_install_or_drain_the_retired_bridge() -> None:
    assert "agentbarn_message.py" not in HERMES_START_SH
    assert "AGENTBARN_SCHEDULED_DELIVERY" not in HERMES_START_SH
    assert "retire-messaging.py hermes /opt/data" in HERMES_START_SH


def test_gateway_config_enables_persistent_memory_for_scheduled_runs() -> None:
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000")

    assert config["memory"]["memory_enabled"] is True
    assert config["memory"]["user_profile_enabled"] is True


def test_gateway_config_raises_the_memory_file_limits() -> None:
    """Hermes defaults (2,200 and 1,375 characters) fill up fast; once full, older
    entries are dropped to make room. Roughly double them."""
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000")

    assert config["memory"]["memory_char_limit"] == 5000
    assert config["memory"]["user_char_limit"] == 3000


def test_hermes_startup_context_exposes_runtime_memory_paths() -> None:
    assert "/opt/data/memories/USER.md" in HERMES_BOOTLOADER_FOOTER
    assert "/opt/data/memories/MEMORY.md" in HERMES_BOOTLOADER_FOOTER
    assert "/workspace/memory/YYYY-MM-DD.md" in HERMES_BOOTLOADER_FOOTER
    assert "Do not\nread or write `/workspace/USER.md`" in HERMES_BOOTLOADER_FOOTER


def test_gateway_config_maps_approval_mode_onto_approvals_policy() -> None:
    """Hermes is the only runtime that maps approval_mode onto a runtime policy
    (AF-272): manual/auto/off must keep mapping to manual/smart/off.
    """

    def approvals(mode: str) -> dict:
        return build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000", approval_mode=mode)["approvals"]

    policy = {"timeout": 300, "cron_mode": "deny", "single_query_mode": "deny"}
    assert approvals("manual") == {"mode": "manual", **policy}
    assert approvals("auto") == {"mode": "smart", **policy}
    assert approvals("off") == {"mode": "off", **policy}


def test_gateway_config_caps_turns_at_the_platform_default_unless_the_agent_sets_its_own() -> None:
    """A run stops at `agent.max_turns`; an Agent reviewing large pull requests
    needs more than the default, so its own limit replaces it rather than adding to it.
    """
    default = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000")
    assert default["agent"]["max_turns"] == HERMES_DEFAULT_MAX_TURNS == 50

    own = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000", max_turns=150)
    assert own["agent"]["max_turns"] == 150


def test_gateway_config_delivers_scheduled_results_without_the_cron_header_and_footer() -> None:
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000")
    assert config["cron"] == {"wrap_response": False}


def test_gateway_config_compresses_long_sessions_so_they_stay_within_the_model_window() -> None:
    """Hermes never resets a chat session on its own, so without compression a long
    Slack DM or thread outgrows the model's context window and stops answering."""
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000")
    assert config["compression"] == {"enabled": True}


def test_gateway_config_prunes_old_sessions_so_state_db_stays_bounded() -> None:
    """Hermes keeps every session forever unless told otherwise, and its own 90-day
    default outlives the cron churn that grew one Agent's state.db past 1 GB."""
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000")
    assert config["sessions"] == {"auto_prune": True, "retention_days": 30}


def test_start_script_prunes_cron_sessions_at_boot_and_daily_before_the_gateway() -> None:
    """Every cron run adds a session, and Hermes' own prune keeps 30 days of them and runs
    only at gateway start; one Agent's 1 GiB volume filled with cron transcripts."""
    data = _config_map_with().data
    start = data["start.sh"]
    once = "/opt/hermes/.venv/bin/python /app/config/session-prune.py || true"
    daily = "/opt/hermes/.venv/bin/python /app/config/session-prune.py --every 86400 &"

    assert "CRON_RETENTION_DAYS = 7" in data["session-prune.py"]
    assert start.index(once) < start.index(daily) < start.index("exec hermes gateway run")


def test_gateway_config_routes_auxiliary_llm_tasks_through_the_litellm_proxy() -> None:
    """Auxiliary tasks left on the openrouter lane reach the proxy without the
    agent's key; smart approval then escalates every flagged command to the user.
    """
    auxiliary = build_hermes_gateway_config("litellm/gpt-5", "http://localhost:8090")["auxiliary"]

    expected = {"provider": "custom", "base_url": "http://localhost:8090", "model": "gpt-5"}
    assert {"approval", "title_generation", "vision"} <= auxiliary.keys()
    assert all(task == expected for task in auxiliary.values())


def test_gateway_config_leaves_the_forking_tasks_on_the_main_model() -> None:
    """Pinned to "custom", these resolve a placeholder key and every call gets a 401.
    ``runtime_tests/test_hermes_auxiliary_credentials.py`` proves which key each task
    resolves; this only keeps them out of the pin list.
    """
    auxiliary = build_hermes_gateway_config("litellm/gpt-5", "http://localhost:8090")["auxiliary"]

    assert auxiliary.keys().isdisjoint({"curator", "background_review"})


def test_gateway_config_pins_approval_policy_rather_than_inheriting_upstream_defaults() -> None:
    """Every key here matches the pinned image's own default, so this changes no
    behaviour today -- it stops a Hermes upgrade from moving the policy silently.
    `unattended_mode` is deliberately absent: v2026.8.19 does not read it, so
    writing it would be a no-op rather than an error.
    """
    approvals = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000")["approvals"]

    assert approvals == {
        "mode": "smart",
        "timeout": 300,
        "cron_mode": "deny",
        "single_query_mode": "deny",
    }


def test_config_map_contains_runtime_adapter_and_scoped_slack_access_plugin() -> None:
    config_map = build_hermes_config_map(
        _AGENT_ID,
        _ORG_ID,
        _NS,
        "soul",
        "identity",
        "user",
        "tools",
        "agents",
        "boot",
        "heartbeat",
        build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000"),
    )

    assert "communications-runtime-adapter.py" in config_map.data
    assert "agent-trigger-server.py" in config_map.data
    # Pinned Hermes ships no gateway:startup hook, so BOOT.md only runs if we drive it.
    assert "boot-run.py" in config_map.data
    assert "agentbarn_message.py" not in config_map.data
    assert "retire-messaging.py" in config_map.data
    assert "slack-access-plugin.yaml" in config_map.data
    assert "slack-access-init.py" in config_map.data
    # OpenClaw's plugin has no business in a Hermes ConfigMap.
    assert "openclaw-messaging.js" not in config_map.data
    assert not any("allowlist" in name or "deny-dms" in name for name in config_map.data)


def test_soul_md_carries_the_precedence_and_scheduled_runs_policies() -> None:
    """Pinned Hermes builds a cron run with `skip_context_files` unless the job has a
    workdir, so it loads SOUL.md but not /workspace/AGENTS.md. The scheduled-runs
    policy appended to AGENTS.md never reached those runs, and a Scrum Master's cron
    run went looking for the retired `agentbarn-message` client to send a ping."""
    config_map = build_hermes_config_map(
        _AGENT_ID,
        _ORG_ID,
        _NS,
        "soul",
        "identity",
        "user",
        "tools",
        "agents",
        "boot",
        "heartbeat",
        build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000"),
    )

    assert config_map.data["SOUL.md"].startswith("soul")
    assert config_map.data["SOUL.md"].endswith(build_precedence_policy_md() + build_scheduled_runs_policy_md())


def test_runtime_secret_contains_only_runtime_and_llm_credentials() -> None:
    secret = build_secret_hermes_runtime(
        _AGENT_ID,
        _ORG_ID,
        _NS,
        "Test Agent",
        runtime_api_key="runtime-key",
        litellm_api_key="llm-key",
        litellm_base_url="http://litellm:4000",
    )

    assert secret.string_data["RUNTIME_API_KEY"] == "runtime-key"
    assert secret.string_data["API_SERVER_KEY"] == "runtime-key"
    assert secret.string_data["RUNTIME_KIND"] == "hermes"
    assert secret.string_data["VERBOSE_MODE"] == "false"
    assert not any(key.startswith(("SLACK_", "TELEGRAM_", "DISCORD_", "MSTEAMS_")) for key in secret.string_data)


def test_runtime_secret_verbose_mode_toggle() -> None:
    secret = build_secret_hermes_runtime(
        _AGENT_ID,
        _ORG_ID,
        _NS,
        "Test Agent",
        runtime_api_key="runtime-key",
        litellm_api_key="llm-key",
        litellm_base_url="http://litellm:4000",
        verbose_mode=True,
    )

    assert secret.string_data["VERBOSE_MODE"] == "true"


def test_runtime_secret_tells_the_adapter_the_approval_mode() -> None:
    secret = build_secret_hermes_runtime(
        _AGENT_ID,
        _ORG_ID,
        _NS,
        "Test Agent",
        runtime_api_key="runtime-key",
        litellm_api_key="llm-key",
        litellm_base_url="http://litellm:4000",
        approval_mode="manual",
    )

    assert secret.string_data["APPROVAL_MODE"] == "manual"


def test_deployment_runs_one_headless_runtime_container() -> None:
    deployment = build_hermes_deployment(_AGENT_ID, _ORG_ID, _NS, "hermes:test", resources=STANDARD)

    assert deployment.spec.replicas == 1
    assert deployment.spec.template.spec.containers[0].name == "agent"


def test_deployment_runs_start_sh_under_tini() -> None:
    deployment = build_hermes_deployment(_AGENT_ID, _ORG_ID, _NS, "hermes:test", resources=STANDARD)

    assert deployment.spec.template.spec.containers[0].command == ["/usr/bin/tini", "--", "sh", "/app/config/start.sh"]


def test_init_container_costs_no_more_quota_than_the_agent() -> None:
    """Same rule as OpenClaw: the pod is charged for its biggest container, so the init
    container must not default to the LimitRange's larger values."""
    deployment = build_hermes_deployment(_AGENT_ID, _ORG_ID, _NS, "hermes:test", resources=STANDARD)
    pod = deployment.spec.template.spec
    init = pod.init_containers[0]

    assert init.resources == pod.containers[0].resources


def test_a_larger_size_grows_the_agent_container_and_not_the_init_container() -> None:
    """The init container only runs chown, so it keeps its fixed block whatever the size."""
    large = container_resources(
        cpu_request_millicores=500,
        cpu_limit_millicores=2000,
        memory_request_bytes=2 * 1024**3,
        memory_limit_bytes=4 * 1024**3,
    )
    pod = build_hermes_deployment(_AGENT_ID, _ORG_ID, _NS, "hermes:test", resources=large).spec.template.spec

    assert pod.containers[0].resources.requests == {"memory": "2Gi", "cpu": "500m"}
    assert pod.containers[0].resources.limits == {"memory": "4Gi", "cpu": "2000m"}
    assert pod.init_containers[0].resources == STANDARD


def test_deployment_declares_explicit_resources_matching_openclaw() -> None:
    """Both runtimes get 1Gi so limits.memory (100Gi quota) never binds before
    requests.memory (20Gi) -- a 2Gi Hermes limit would cap an all-Hermes fleet at
    50 agents instead of 64. Unlike OpenClaw's V8 heap, this is a hard cap on
    Hermes' real working set, not a GC trigger."""
    deployment = build_hermes_deployment(_AGENT_ID, _ORG_ID, _NS, "hermes:test", resources=STANDARD)
    resources = deployment.spec.template.spec.containers[0].resources

    assert resources is not None
    assert resources.requests == {"memory": "320Mi", "cpu": "50m"}
    assert resources.limits == {"memory": "1Gi", "cpu": "500m"}


def test_deployment_recreates_rather_than_rolling_update() -> None:
    deployment = build_hermes_deployment(_AGENT_ID, _ORG_ID, _NS, "hermes:test", resources=STANDARD)
    assert deployment.spec.strategy.type == "Recreate"


def test_deployment_carries_the_hermes_runtime_label() -> None:
    deployment = build_hermes_deployment(_AGENT_ID, _ORG_ID, _NS, "hermes:test", resources=STANDARD)
    assert deployment.metadata.labels["agentbarn.io/runtime"] == "hermes"


_AGENTBARN_TELEGRAM = AgentBarnTelegramRuntime(
    api_root="http://communications:8002/communications/v1/telegram/c0ffee",
    api_token="424242:stand-in",
    webhook_secret="derived-secret",
    webhook_url="http://agent-x.agent-farm.svc.cluster.local:8443/telegram",
)


def test_agentbarn_telegram_points_hermes_at_the_proxy_and_closes_groups() -> None:
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000", agentbarn_telegram=_AGENTBARN_TELEGRAM)

    assert config["plugins"]["enabled"] == [
        "telemetry-push",
        "agentbarn-tasks",
        "agentbarn-workflows",
        "agentbarn-notices",
        "agentbarn-observer",
    ]
    assert config["platforms"]["telegram"]["extra"] == {
        "base_url": "http://communications:8002/communications/v1/telegram/c0ffee/bot",
        "base_file_url": "http://communications:8002/communications/v1/telegram/c0ffee/file/bot",
    }
    # Linking already admitted the sender; groups are not part of Agent Barn Telegram.
    assert config["telegram"] == {"unauthorized_dm_behavior": "ignore", "group_allow_from": []}
    assert config["display"]["platforms"]["telegram"]["tool_progress"] == "off"


def test_agentbarn_telegram_keeps_other_hermes_platform_settings() -> None:
    config = build_hermes_gateway_config(
        "litellm/gpt-5", "http://litellm:4000", native_slack=True, agentbarn_telegram=_AGENTBARN_TELEGRAM
    )

    assert config["platforms"]["slack"] == {"extra": {"markdown_blocks": True}}
    assert "telegram" in config["platforms"]


def test_agentbarn_telegram_env_runs_hermes_in_webhook_mode_with_the_stand_in_token() -> None:
    assert agentbarn_telegram_env(_AGENTBARN_TELEGRAM) == {
        "TELEGRAM_BOT_TOKEN": "424242:stand-in",
        "TELEGRAM_ALLOW_ALL_USERS": "true",
        "TELEGRAM_REQUIRE_MENTION": "true",
        "TELEGRAM_WEBHOOK_URL": "http://agent-x.agent-farm.svc.cluster.local:8443/telegram",
        "TELEGRAM_WEBHOOK_PORT": "8443",
        "TELEGRAM_WEBHOOK_HOST": "0.0.0.0",
        "TELEGRAM_WEBHOOK_SECRET": "derived-secret",
        "TELEGRAM_HOME_CHANNEL": "__agentbarn_no_home_channel__",
        "AGENTBARN_SCHEDULED_DELIVERY": "0",
    }


def test_config_map_ships_the_file_sync_helper_and_the_hermes_rules() -> None:
    config_map = build_hermes_config_map(
        _AGENT_ID,
        _ORG_ID,
        _NS,
        "soul",
        "identity",
        "user",
        "tools",
        "agents",
        "boot",
        "heartbeat",
        build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000"),
    )

    helper = Path(__file__).parents[2] / "domains/agents/scripts/file-sync.py"
    assert config_map.data["file-sync.py"] == helper.read_text()
    assert json.loads(config_map.data["file-sync-rules.json"]) == rules_manifest("hermes")


def test_startup_syncs_files_once_after_template_files_and_skills_then_keeps_syncing() -> None:
    once = HERMES_START_SH.index("python3 /app/config/file-sync.py --once || true")
    loop = HERMES_START_SH.index("python3 /app/config/file-sync.py &")

    assert HERMES_START_SH.index("cp /app/config/$f /workspace/$f") < once
    assert HERMES_START_SH.index("Wrote {written} skill files") < once < loop
    assert loop < HERMES_START_SH.index('touch "$AGENT_RUNTIME_SETUP_READY_FILE"')


def test_artifact_command_and_instructions_are_available_without_memory() -> None:
    config_map = build_hermes_config_map(
        _AGENT_ID,
        _ORG_ID,
        _NS,
        "soul",
        "identity",
        "user",
        "tools",
        "agents",
        "boot",
        "heartbeat",
        {},
        artifacts_enabled=True,
    )
    assert "agentbarn_artifacts.py" in config_map.data
    assert "exec python3 /app/config/agentbarn_artifacts.py" in config_map.data["agentbarn-artifacts"]
    assert "/usr/local/bin/agentbarn-artifacts upload" in config_map.data["AGENTS.md"]
    assert "When someone asks for a file" in config_map.data["AGENTS.md"]
    assert "never a workspace path (people\ncan't open it)" in config_map.data["AGENTS.md"]
    assert "Reply with\n`[Download <name>](<url>)`, the returned URL unchanged" in config_map.data["AGENTS.md"]
    assert len(ARTIFACT_INSTRUCTIONS) < 1000


def test_with_chat_attachments_files_are_attached_and_links_are_the_fallback() -> None:
    config_map = build_hermes_config_map(
        _AGENT_ID,
        _ORG_ID,
        _NS,
        "soul",
        "identity",
        "user",
        "tools",
        "agents",
        "boot",
        "heartbeat",
        {},
        artifacts_enabled=True,
        chat_attachments=True,
    )
    agents_md = config_map.data["AGENTS.md"]
    assert 'attach it to your reply as "Sending Files" says' in agents_md
    assert "only when someone asks for a download link or\nattaching fails" in agents_md
    assert "in every workflow step (pass the step's `--attempt-id`)" in agents_md
    assert "publish it with `/usr/local/bin/agentbarn-artifacts upload <file>`." not in agents_md
    assert len(ARTIFACT_INSTRUCTIONS_WITH_CHAT_ATTACHMENTS) < 1000


def test_without_chat_attachments_files_are_published_as_links() -> None:
    config_map = build_hermes_config_map(
        _AGENT_ID,
        _ORG_ID,
        _NS,
        "soul",
        "identity",
        "user",
        "tools",
        "agents",
        "boot",
        "heartbeat",
        {},
        artifacts_enabled=True,
    )
    assert ARTIFACT_INSTRUCTIONS in config_map.data["AGENTS.md"]
    assert '"Sending Files"' not in config_map.data["AGENTS.md"]


def test_artifact_instructions_are_absent_when_storage_is_disabled() -> None:
    config_map = build_hermes_config_map(
        _AGENT_ID, _ORG_ID, _NS, "soul", "identity", "user", "tools", "agents", "boot", "heartbeat", {}
    )
    assert "Files and download links" not in config_map.data["AGENTS.md"]


_BOT_A = UUID("aaaaaaaa-0000-4000-8000-00000000000a")
_BOT_B = UUID("bbbbbbbb-0000-4000-8000-00000000000b")


def _deployment(**fields):
    return build_hermes_deployment(
        _AGENT_ID,
        _ORG_ID,
        _NS,
        "hermes:test",
        resources=client.V1ResourceRequirements(requests={"memory": "1Mi"}, limits={"memory": "1Mi"}),
        **fields,
    )


def _env(pod):
    return {env.name: env.value for env in pod.containers[0].env}


def test_a_parent_without_bots_gets_no_bot_wiring():
    pod = _deployment().spec.template.spec
    service = build_service(_AGENT_ID, _ORG_ID, _NS)
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000")

    assert "GATEWAY_MULTIPLEX_PROFILES" not in _env(pod)
    assert not [volume for volume in pod.volumes if volume.name.startswith("bot")]
    assert [port.name for port in service.spec.ports] == ["gateway", "healthz", "triggers"]
    assert "env_passthrough" not in config["terminal"]


def test_bots_turn_on_multiplex_and_an_in_memory_env_volume():
    pod = _deployment(bot_ids=[_BOT_A]).spec.template.spec

    assert _env(pod)["GATEWAY_MULTIPLEX_PROFILES"] == "1"
    volume = next(item for item in pod.volumes if item.name == "bot-env")
    assert volume.empty_dir.medium == "Memory"
    mount = next(item for item in pod.containers[0].volume_mounts if item.name == "bot-env")
    assert mount.mount_path == BOT_ENV_DIR


def test_each_bots_secret_and_config_map_are_mounted_and_optional():
    pod = _deployment(bot_ids=[_BOT_A, _BOT_B]).spec.template.spec
    volumes = {volume.name: volume for volume in pod.volumes}
    mounts = {mount.name: mount for mount in pod.containers[0].volume_mounts}

    for bot in (_BOT_A, _BOT_B):
        secret = volumes[f"bot-{bot}-secret"].secret
        config = volumes[f"bot-{bot}-config"].config_map
        assert (secret.secret_name, secret.optional) == (f"agent-{bot}", True)
        assert (config.name, config.optional) == (f"agent-{bot}", True)
        assert mounts[f"bot-{bot}-secret"].mount_path == f"{BOT_SECRET_ROOT}/{bot}"
        assert mounts[f"bot-{bot}-config"].mount_path == f"{BOT_CONFIG_ROOT}/{bot}"


def test_each_bot_slot_gets_a_trigger_port():
    ports = {port.name: port for port in build_service(_AGENT_ID, _ORG_ID, _NS, bot_slots=[1, 3]).spec.ports}

    assert (ports["trg-1"].port, ports["trg-1"].target_port) == (8101, 8101)
    assert (ports["trg-3"].port, ports["trg-3"].target_port) == (8103, 8103)


def test_passthrough_covers_every_tool_name_and_never_a_runtime_key():
    names = bot_passthrough_names(
        ["AF_GATEWAY_TOKEN_JIRA", "MEMORY_API_KEY", "ARTIFACT_URL", "GOG_HOME", "OPENAI_API_KEY", "SLACK_BOT_TOKEN"],
        ["AAI_CUSTOM_API_ABC_TOKEN", "FIRECRAWL_API_KEY", "JIRA_EMAIL"],
    )

    assert names == sorted(
        [
            "AAI_CONFIG",
            "AAI_CUSTOM_API_ABC_TOKEN",
            "AF_GATEWAY_TOKEN_JIRA",
            "AGENT_ID",
            "ARTIFACT_URL",
            "GOG_HOME",
            "INGEST_API_KEY",
            "INGEST_URL",
            "JIRA_EMAIL",
            "MEMORY_API_KEY",
        ]
    )


def test_code_runs_get_the_egress_proxy_settings():
    proxy = proxy_environment(Config.model_construct(), "aep_parent")

    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000", env_passthrough=proxy)

    assert config["terminal"]["env_passthrough"] == sorted(proxy)
    assert set(proxy) <= set(bot_passthrough_names([], proxy))


def test_placeholders_fill_only_missing_names():
    env = {"MEMORY_API_KEY": "parent-value"}

    with_passthrough_placeholders(env, ["AAI_CONFIG", "MEMORY_API_KEY"])

    assert env == {"AAI_CONFIG": "", "MEMORY_API_KEY": "parent-value"}


def test_a_bot_profile_turns_off_its_api_server_and_keeps_the_parents_config():
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000")

    profile = bot_gateway_config(config)

    assert profile["platforms"]["api_server"] == {"enabled": False}
    assert "platforms" not in config or "api_server" not in config["platforms"]


def test_a_bot_profile_carries_slack_settings_in_extra():
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000", native_slack=True)

    extra = bot_gateway_config(
        config,
        slack_settings={"dm_policy": "off", "thread_mention_policy": "start_only", "channel_ids": ["C1", "C2"]},
    )["platforms"]["slack"]["extra"]

    assert extra == {
        "markdown_blocks": True,
        "require_mention": True,
        "thread_require_mention": False,
        "disable_dms": True,
        "allowed_channels": ["C1", "C2"],
        "free_response_channels": [],
    }


def test_a_bot_profile_carries_discord_mention_settings_in_extra():
    extra = bot_gateway_config({}, discord_settings={"require_mention": False})["platforms"]["discord"]["extra"]

    assert extra == {"require_mention": False, "thread_require_mention": False, "free_response_channels": []}


def test_a_bot_profile_requires_a_discord_mention_by_default():
    extra = bot_gateway_config({}, discord_settings={})["platforms"]["discord"]["extra"]

    assert extra == {"require_mention": True, "thread_require_mention": True, "free_response_channels": []}


def test_an_open_slack_group_policy_sets_no_channel_allowlist():
    extra = bot_gateway_config({}, slack_settings={"dm_policy": "allowlist", "group_policy": "open"})["platforms"][
        "slack"
    ]["extra"]

    assert extra["disable_dms"] is False
    assert "allowed_channels" not in extra


def test_a_bot_profile_carries_telegram_settings_in_extra():
    allowlisted = bot_gateway_config({}, telegram_settings={"allowed_chat_ids": ["-100", "-200"]})
    open_groups = bot_gateway_config({}, telegram_settings={"group_policy": "open"})

    assert allowlisted["platforms"]["telegram"]["extra"] == {
        "require_mention": True,
        "allowed_chats": ["-100", "-200"],
        "group_allowed_chats": ["-100", "-200"],
        "free_response_chats": [],
    }
    assert open_groups["platforms"]["telegram"]["extra"] == {
        "require_mention": True,
        "group_allowed_chats": "*",
        "free_response_chats": [],
    }


def _config_map_with(**fields):
    return build_hermes_config_map(
        _AGENT_ID,
        _ORG_ID,
        _NS,
        "soul",
        "identity",
        "user",
        "tools",
        "agents",
        "boot",
        "heartbeat",
        build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000"),
        **fields,
    )


def test_an_agent_without_bots_ships_no_bot_scripts():
    data = _config_map_with().data

    assert not {"bots.json", "bot-setup.py", "bot-run.py"} & set(data)


def test_a_bot_manifest_ships_with_the_scripts():
    data = _config_map_with(bots_manifest='{"bots": []}').data

    assert data["bots.json"] == '{"bots": []}'
    assert "def setup_bot" in data["bot-setup.py"]
    assert "os.execve" in data["bot-run.py"]


def test_start_script_runs_the_bot_steps_in_order():
    script = HERMES_START_SH
    sync = script.index("bot-setup.py --sync-allowlists")
    merge = script.index("config-merge.py /app/config/hermes-config.yaml")
    workspace_files = script.index("cp /app/config/$f /workspace/$f")
    skills = script.index("rm -rf /workspace/skills")
    setup = script.index("python3 /app/config/bot-setup.py\n")
    file_sync = script.index("file-sync.py --once")
    launch = script.index("bot-setup.py --launch")
    gateway = script.index("exec hermes gateway run")

    assert sync < merge < workspace_files < skills < setup < file_sync < launch < gateway
    assert script.count("[ -f /app/config/bots.json ]") == 3


def test_boot_run_reads_a_bots_own_boot_file():
    assert 'os.environ.get("BOOT_FILE", "/workspace/BOOT.md")' in HERMES_BOOT_RUN_PY


def test_slack_listen_in_channels_enable_the_guard() -> None:
    config = build_hermes_gateway_config(
        "litellm/gpt-5", "http://litellm:4000", native_slack=True, slack_listen_in=["C1", "C2"]
    )

    assert config["slack"]["free_response_channels"] == ["C1", "C2"]
    _assert_guarded(config)


def test_listen_in_turns_may_use_every_tool_unless_the_agent_lists_them() -> None:
    every_tool = build_hermes_gateway_config(
        "litellm/gpt-5", "http://litellm:4000", native_slack=True, slack_listen_in=["C1"]
    )
    limited = build_hermes_gateway_config(
        "litellm/gpt-5",
        "http://litellm:4000",
        native_slack=True,
        slack_listen_in=["C1"],
        listen_in_allowed_tools=["web_search"],
    )

    assert "_agentbarn_listen_in" not in every_tool
    assert limited["_agentbarn_listen_in"] == {"allowed_tools": ["web_search"]}
    del limited["_agentbarn_listen_in"]
    assert limited == every_tool


def test_a_tool_list_without_listen_in_rooms_writes_nothing() -> None:
    config = build_hermes_gateway_config(
        "litellm/gpt-5", "http://litellm:4000", native_slack=True, listen_in_allowed_tools=["web_search"]
    )

    assert "_agentbarn_listen_in" not in config


def test_discord_listen_in_channels_enable_the_guard() -> None:
    config = build_hermes_gateway_config(
        "litellm/gpt-5", "http://litellm:4000", native_discord=True, discord_listen_in=["channel-1"]
    )

    assert config["discord"]["free_response_channels"] == ["channel-1"]
    assert config["discord"]["require_mention"] is True
    _assert_guarded(config)


def test_telegram_listen_in_groups_enable_the_guard() -> None:
    config = build_hermes_gateway_config(
        "litellm/gpt-5",
        "http://litellm:4000",
        telegram_settings={"allowed_chat_ids": ["-1001"], "listen_in_chat_ids": ["-1001"]},
    )

    assert config["telegram"]["free_response_chats"] == ["-1001"]
    _assert_guarded(config)


def _assert_guarded(config: dict) -> None:
    assert "agentbarn-listen-in" in config["plugins"]["enabled"]
    assert config["tools"] == {"tool_search": {"enabled": "off"}}
    assert config["display"]["busy_input_mode"] == "queue"
    assert config["display"]["busy_text_mode"] == "interrupt"
    assert config["display"]["busy_ack_enabled"] is False


def test_no_listen_in_rooms_leave_the_config_unchanged() -> None:
    plain = build_hermes_gateway_config(
        "litellm/gpt-5", "http://litellm:4000", native_slack=True, native_discord=True, telegram_settings={}
    )
    empty = build_hermes_gateway_config(
        "litellm/gpt-5",
        "http://litellm:4000",
        native_slack=True,
        native_discord=True,
        telegram_settings={"listen_in_chat_ids": []},
        slack_listen_in=[],
        discord_listen_in=[],
    )

    assert empty == plain
    assert "agentbarn-listen-in" not in plain["plugins"]["enabled"]
    assert "busy_input_mode" not in plain["display"]
    assert "free_response_channels" not in plain["slack"]
    assert "free_response_channels" not in plain["discord"]
    assert "free_response_chats" not in plain["telegram"]


def test_hermes_own_working_line_is_off_in_every_connected_chat_app() -> None:
    config = build_hermes_gateway_config(
        "litellm/gpt-5",
        "http://litellm:4000",
        native_slack=True,
        native_discord=True,
        runtime_teams=True,
        telegram_settings={},
        whatsapp_settings={},
    )

    platforms = config["display"]["platforms"]
    assert set(platforms) == {"slack", "discord", "teams", "telegram", "whatsapp"}
    assert all(display["long_running_notifications"] is False for display in platforms.values())


def test_verbose_mode_is_off_only_where_the_agent_listens() -> None:
    config = build_hermes_gateway_config(
        "litellm/gpt-5",
        "http://litellm:4000",
        native_slack=True,
        native_discord=True,
        verbose_mode=True,
        slack_listen_in=["C1"],
    )

    assert config["display"]["platforms"]["slack"]["tool_progress"] == "off"
    assert config["display"]["platforms"]["slack"]["interim_assistant_messages"] is False
    assert config["display"]["platforms"]["discord"]["tool_progress"] == "all"
    assert config["display"]["platforms"]["discord"]["interim_assistant_messages"] is True


def test_agentbarn_telegram_never_listens() -> None:
    config = build_hermes_gateway_config(
        "litellm/gpt-5",
        "http://litellm:4000",
        telegram_settings={"listen_in_chat_ids": ["-1001"]},
        agentbarn_telegram=_AGENTBARN_TELEGRAM,
    )

    assert "free_response_chats" not in config["telegram"]
    assert "agentbarn-listen-in" not in config["plugins"]["enabled"]


def test_listen_in_never_widens_an_allowlist() -> None:
    settings = {"group_policy": "allowlist", "channel_ids": ["C1"], "listen_in_channel_ids": ["C1", "C2"]}

    env = native_slack_env(settings, {"bot_token": "xoxb-1", "app_token": "xapp-1"})

    assert env["SLACK_ALLOWED_CHANNELS"] == "C1"


def test_the_listen_in_check_runs_before_the_gateway_starts() -> None:
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000", native_discord=True)
    config_map = build_hermes_config_map(
        _AGENT_ID, _ORG_ID, _NS, "soul", "identity", "user", "tools", "agents", "boot", "heartbeat", config
    )
    start = config_map.data["start.sh"]

    assert "listen-in-check.py" in config_map.data
    check = "python3 /app/config/listen-in-check.py /opt/data/config.yaml"
    assert start.index("cp /app/config/agentbarn-listen-in-init.py") < start.index(check) < start.index("exec hermes")


def _listen_in_check(tmp_path: Path, failure: str | None, config: dict) -> tuple[dict, Any]:
    spec = importlib.util.spec_from_file_location("test_listen_in_check", _LISTEN_IN_CHECK)
    assert spec is not None and spec.loader is not None
    module: Any = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._load_failure = MagicMock(return_value=failure)
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(config))
    module.check(config_path)
    return yaml.safe_load(config_path.read_text()), module._load_failure


def test_the_listen_in_check_keeps_rooms_when_the_guard_loads(tmp_path: Path) -> None:
    result, _ = _listen_in_check(tmp_path, None, _LISTENING_CONFIG)

    assert result == _LISTENING_CONFIG


def test_the_listen_in_check_falls_back_to_mentions_when_the_guard_fails(tmp_path: Path) -> None:
    result, _ = _listen_in_check(tmp_path, "cannot import name AIAgent", _LISTENING_CONFIG)

    assert result == {
        "plugins": {"enabled": ["telemetry-push"]},
        "slack": {"reply_in_thread": True},
        "discord": {"require_mention": True},
        "telegram": {},
    }


def test_the_listen_in_check_falls_back_to_mentions_when_it_cannot_ask_hermes(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location("test_listen_in_check", _LISTEN_IN_CHECK)
    assert spec is not None and spec.loader is not None
    module: Any = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._load_failure = MagicMock(side_effect=ImportError("no hermes"))
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(_LISTENING_CONFIG))

    module.check(config_path)

    assert "free_response_chats" not in yaml.safe_load(config_path.read_text())["telegram"]


def test_the_listen_in_check_ignores_an_agent_without_the_guard(tmp_path: Path) -> None:
    config = {"plugins": {"enabled": ["telemetry-push"]}, "discord": {"require_mention": True}}

    result, load_failure = _listen_in_check(tmp_path, None, config)

    assert result == config
    load_failure.assert_not_called()


def test_require_mention_off_and_listen_in_work_together() -> None:
    config = build_hermes_gateway_config(
        "litellm/gpt-5",
        "http://litellm:4000",
        native_discord=True,
        discord_require_mention=False,
        discord_listen_in=["channel-1"],
    )

    assert config["discord"]["require_mention"] is False
    assert config["discord"]["thread_require_mention"] is False
    assert config["discord"]["free_response_channels"] == ["channel-1"]
    assert "agentbarn-listen-in" in config["plugins"]["enabled"]


def test_a_failed_guard_empties_a_bots_own_rooms_rather_than_removing_them(tmp_path: Path) -> None:
    config = {
        **_LISTENING_CONFIG,
        "platforms": {
            "slack": {"extra": {"require_mention": True, "free_response_channels": ["C1"]}},
            "telegram": {"extra": {"free_response_chats": ["-1001"]}},
        },
    }

    result, _ = _listen_in_check(tmp_path, "cannot import name AIAgent", config)

    assert result["platforms"]["slack"]["extra"] == {"require_mention": True, "free_response_channels": []}
    assert result["platforms"]["telegram"]["extra"] == {"free_response_chats": []}
    assert "free_response_channels" not in result["slack"]


def test_a_bot_profile_holds_its_own_listen_in_rooms() -> None:
    config = build_hermes_gateway_config(
        "litellm/gpt-5",
        "http://litellm:4000",
        native_slack=True,
        native_discord=True,
        slack_listen_in=["C1"],
        telegram_settings={"allowed_chat_ids": ["-1001"], "listen_in_chat_ids": ["-1001"]},
    )

    platforms = bot_gateway_config(config, slack_settings={}, telegram_settings={}, discord_settings={})["platforms"]

    assert platforms["slack"]["extra"]["free_response_channels"] == ["C1"]
    assert platforms["telegram"]["extra"]["free_response_chats"] == ["-1001"]
    assert platforms["discord"]["extra"]["free_response_channels"] == []


def test_a_bot_without_listen_in_never_inherits_the_parents_rooms() -> None:
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000", native_slack=True, native_discord=True)

    platforms = bot_gateway_config(config, slack_settings={}, telegram_settings={}, discord_settings={})["platforms"]

    assert platforms["slack"]["extra"]["free_response_channels"] == []
    assert platforms["discord"]["extra"]["free_response_channels"] == []
    assert platforms["telegram"]["extra"]["free_response_chats"] == []


def test_custom_slack_server_enables_the_compat_plugin_with_its_tokens() -> None:
    settings = {"api_url": "https://chat.example.com/slack/api/"}
    credentials = {"bot_token": "xoxb-custom", "app_token": "xapp-custom"}

    env = native_slack_env(settings, credentials)
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000", native_slack=True, custom_slack=True)

    assert env["SLACK_BOT_TOKEN"] == "xoxb-custom"
    assert env["AGENTBARN_SLACK_COMPAT_API_URL"] == "https://chat.example.com/slack/api/"
    assert env["AGENTBARN_SLACK_COMPAT_BOT_TOKEN"] == "xoxb-custom"
    assert env["AGENTBARN_SLACK_COMPAT_APP_TOKEN"] == "xapp-custom"
    assert config["plugins"]["enabled"][-2:] == ["agentbarn-slack-access", "agentbarn-slack-compat"]


def test_slack_itself_gets_no_compat_plugin() -> None:
    env = native_slack_env({}, {"bot_token": "xoxb-real", "app_token": "xapp-real"})
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000", native_slack=True)

    assert not [name for name in env if name.startswith("AGENTBARN_SLACK_COMPAT_")]
    assert "agentbarn-slack-compat" not in config["plugins"]["enabled"]


def test_allowed_slack_bots_must_mention_the_agent() -> None:
    credentials = {"bot_token": "xoxb-1", "app_token": "xapp-1"}

    env = native_slack_env({"bot_policy": "allowlist", "allowed_bot_ids": ["U0BOT1", "U0BOT2"]}, credentials)
    config = build_hermes_gateway_config(
        "litellm/gpt-5", "http://litellm:4000", native_slack=True, slack_allowed_bots=True
    )

    assert env["AGENTBARN_SLACK_BOT_POLICY"] == "allowlist"
    assert env["AGENTBARN_SLACK_ALLOWED_BOTS"] == "U0BOT1,U0BOT2"
    assert "SLACK_ALLOW_BOTS" not in env
    assert config["platforms"]["slack"]["extra"]["allow_bots"] == "mentions"


@pytest.mark.parametrize(
    ("settings", "policy"),
    [
        ({"bot_policy": "open", "allowed_bot_ids": ["U0BOT1"]}, "open"),
        ({"bot_policy": "off", "allowed_bot_ids": ["U0BOT1"]}, "off"),
        ({"allowed_bot_ids": ["U0BOT1"]}, "off"),
        ({"bot_policy": "allowlist", "allowed_bot_ids": []}, "off"),
    ],
)
def test_the_bot_list_reaches_hermes_only_under_allowlist(settings: dict, policy: str) -> None:
    env = native_slack_env(settings, {"bot_token": "xoxb-1", "app_token": "xapp-1"})

    assert slack_bot_policy(settings) == policy
    assert env["AGENTBARN_SLACK_BOT_POLICY"] == policy
    assert "AGENTBARN_SLACK_ALLOWED_BOTS" not in env


def test_without_bot_access_hermes_ignores_every_bot() -> None:
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000", native_slack=True)

    assert "allow_bots" not in config["platforms"]["slack"]["extra"]


def test_config_map_installs_the_slack_compat_plugin() -> None:
    config = build_hermes_gateway_config("litellm/gpt-5", "http://litellm:4000", native_slack=True, custom_slack=True)
    config_map = build_hermes_config_map(
        _AGENT_ID, _ORG_ID, _NS, "soul", "identity", "user", "tools", "agents", "boot", "heartbeat", config
    )

    for key, target in (("slack-compat-plugin.yaml", "plugin.yaml"), ("slack-compat-init.py", "__init__.py")):
        assert key in config_map.data
        assert f"cp /app/config/{key} /opt/data/plugins/agentbarn-slack-compat/{target}" in config_map.data["start.sh"]
