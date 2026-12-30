import copy
import json
from collections.abc import Iterable, Sequence
from pathlib import Path
from uuid import UUID

import yaml
from kubernetes import client

from api.domains.agents.restore_point_job import RUNTIME_HERMES
from api.domains.agents.runtime_policy import build_precedence_policy_md, build_scheduled_runs_policy_md
from api.domains.communications.models import ConversationLocation
from api.domains.communications.plugins.agentbarn_telegram import (
    RUNTIME_WEBHOOK_PORT,
    AgentBarnTelegramRuntime,
)
from api.domains.file_sync.rules import rules_manifest

from .artifacts import (
    ARTIFACT_COMMAND,
    ARTIFACT_TOOL,
    artifact_command_mount,
    artifact_command_volume,
    artifact_instructions,
)
from .common import (
    INIT_CONTAINER_RESOURCES,
    _labels,
    _resource_name,
    _setting_ids,
    bot_mounts,
    bot_volumes,
    slack_bot_policy,
)
from .memory import (
    MEMORY_COMMAND,
    MEMORY_TOOL_INSTRUCTIONS,
    MEMORY_WRITE_TOOL,
    hermes_memory_settings,
    memory_command_mount,
    memory_command_volume,
)
from .tasks import TASK_COMMAND, TASK_TOOL, TASK_TOOL_INSTRUCTIONS, task_command_mount, task_command_volume
from .workflows import (
    WORKFLOW_COMMAND,
    WORKFLOW_TOOL,
    WORKFLOW_TOOL_INSTRUCTIONS,
    workflow_command_mount,
    workflow_command_volume,
)

_SCRIPTS = Path(__file__).parent.parent / "scripts" / "hermes"
_COMMON_SCRIPTS = _SCRIPTS.parent
_TELEMETRY_PUSH = _SCRIPTS / "plugins" / "telemetry-push"
_OBSERVER = _SCRIPTS / "plugins" / "agentbarn-observer"
_TASKS_PLUGIN = _SCRIPTS / "plugins" / "agentbarn-tasks"
_WORKFLOWS_PLUGIN = _SCRIPTS / "plugins" / "agentbarn-workflows"
_NOTICES_PLUGIN = _SCRIPTS / "plugins" / "agentbarn-notices"
_LISTEN_IN = _SCRIPTS / "plugins" / "agentbarn-listen-in"
_SLACK_ACCESS = _SCRIPTS / "plugins" / "agentbarn-slack-access"
_SLACK_COMPAT = _SCRIPTS / "plugins" / "agentbarn-slack-compat"

HERMES_BOOTLOADER_FOOTER: str = (_SCRIPTS / "bootloader-footer.md").read_text()
HERMES_CONFIG_MERGE_PY: str = (_SCRIPTS / "config-merge.py").read_text()
HERMES_MEMORY_SETUP_PY: str = (_SCRIPTS / "memory-setup.py").read_text()
MEMORY_GATEWAY_READY_PY: str = (_COMMON_SCRIPTS / "memory-gateway-ready.py").read_text()
UNFINISHED_TASKS_PY: str = (_COMMON_SCRIPTS / "unfinished-tasks.py").read_text()
HERMES_HEALTHZ_PY: str = (_SCRIPTS / "healthz-server.py").read_text()
HERMES_START_SH: str = (_SCRIPTS / "start.sh").read_text()
HERMES_SESSION_PRUNE_PY: str = (_SCRIPTS / "session-prune.py").read_text()
BOT_SETUP_PY: str = (_SCRIPTS / "bot-setup.py").read_text()
BOT_RUN_PY: str = (_SCRIPTS / "bot-run.py").read_text()
TELEMETRY_PUSH_PLUGIN_YAML: str = (_TELEMETRY_PUSH / "plugin.yaml").read_text()
TELEMETRY_PUSH_PLUGIN_INIT: str = (_TELEMETRY_PUSH / "__init__.py").read_text()
OBSERVER_PLUGIN_YAML: str = (_OBSERVER / "plugin.yaml").read_text()
OBSERVER_PLUGIN_INIT: str = (_OBSERVER / "__init__.py").read_text()
TASKS_PLUGIN_YAML: str = (_TASKS_PLUGIN / "plugin.yaml").read_text()
TASKS_PLUGIN_INIT: str = (_TASKS_PLUGIN / "__init__.py").read_text()
WORKFLOWS_PLUGIN_YAML: str = (_WORKFLOWS_PLUGIN / "plugin.yaml").read_text()
WORKFLOWS_PLUGIN_INIT: str = (_WORKFLOWS_PLUGIN / "__init__.py").read_text()
NOTICES_PLUGIN_YAML: str = (_NOTICES_PLUGIN / "plugin.yaml").read_text()
NOTICES_PLUGIN_INIT: str = (_NOTICES_PLUGIN / "__init__.py").read_text()
LISTEN_IN_PLUGIN_YAML: str = (_LISTEN_IN / "plugin.yaml").read_text()
LISTEN_IN_PLUGIN_INIT: str = (_LISTEN_IN / "__init__.py").read_text()
LISTEN_IN_CHECK_PY: str = (_SCRIPTS / "listen-in-check.py").read_text()
SLACK_ACCESS_PLUGIN_YAML: str = (_SLACK_ACCESS / "plugin.yaml").read_text()
SLACK_ACCESS_PLUGIN_INIT: str = (_SLACK_ACCESS / "__init__.py").read_text()
SLACK_COMPAT_PLUGIN_YAML: str = (_SLACK_COMPAT / "plugin.yaml").read_text()
SLACK_COMPAT_PLUGIN_INIT: str = (_SLACK_COMPAT / "__init__.py").read_text()
COMMUNICATIONS_RUNTIME_ADAPTER_PY: str = (_COMMON_SCRIPTS / "communications-runtime-adapter.py").read_text()
RETIRE_MESSAGING_PY: str = (_COMMON_SCRIPTS / "retire-messaging.py").read_text()
AGENT_TRIGGER_SERVER_PY: str = (_COMMON_SCRIPTS / "agent-trigger-server.py").read_text()
FILE_SYNC_PY: str = (_COMMON_SCRIPTS / "file-sync.py").read_text()


_HERMES_APPROVAL_MODE = {"manual": "manual", "auto": "smart", "off": "off"}
# Turns one Hermes run may take before the runtime stops it. An Agent's own
# `max_turns` replaces it; a review of a large pull request needs more than this.
HERMES_DEFAULT_MAX_TURNS = 50
# Hermes caps MEMORY.md at 2,200 and USER.md at 1,375 characters by default, and
# once a file is full it drops older entries to make room. Both files go into the
# prompt on every turn, so raise the caps without removing them.
HERMES_MEMORY_CHAR_LIMIT = 5000
HERMES_USER_CHAR_LIMIT = 3000
HERMES_SESSION_RETENTION_DAYS = 30
_HERMES_APPROVAL_TIMEOUT_SECONDS = 300
_HERMES_HEADLESS_APPROVAL_MODE = "deny"
# Hermes shows a first-message onboarding notice whenever this variable is
# absent. This deliberately cannot be a real channel or chat ID: it suppresses
# that notice without accidentally making an arbitrary real channel the
# destination for proactive messages.
_NO_HOME_CHANNEL = "__agentbarn_no_home_channel__"
# Every auxiliary.<task> block v2026.8.19 reads, minus the moa_* slots (MoA only).
_HERMES_AUXILIARY_TASKS = (
    "vision",
    "web_extract",
    "compression",
    "skills_hub",
    "approval",
    "mcp",
    "title_generation",
    "memory_query_rewrite",
    "tts_audio_tags",
    "triage_specifier",
    "kanban_decomposer",
    "profile_describer",
    "goal_judge",
    "monitor",
)

# Left unpinned on purpose. These fork the agent and resolve their key through Hermes's
# runtime provider, which sends OPENAI_API_KEY only to OpenAI hosts, so pinned to
# "custom" against the in-pod proxy they send a placeholder key and get a 401. Unpinned,
# both use the main model's provider, which carries the key.
_HERMES_RUNTIME_INHERITING_TASKS = ("curator", "background_review")

HERMES_BOOT_RUN_PY: str = (_SCRIPTS / "boot-run.py").read_text()


_LISTEN_IN_ROOM_SETTINGS = {
    "slack": "free_response_channels",
    "discord": "free_response_channels",
    "telegram": "free_response_chats",
}


# Hermes's own browser_* tools on a Chrome in the pod: "off" turns off the Browser Use mode Hermes
# otherwise defaults to, and "local" means no cloud browser. Written for every Agent, because the
# tools appear only when Hermes finds a Chrome, and the image hides the one it carries
# (hermes-base/Dockerfile) until HERMES_BROWSER_ENV points at it.
HERMES_BROWSER_CONFIG = {"backend": "off", "cloud_provider": "local"}
HERMES_BROWSER_ENV = {
    "AGENT_BROWSER_EXECUTABLE_PATH": "/opt/agentbarn/chrome-headless-shell",
    # Without a value of ours, Hermes adds --no-sandbox on nodes whose AppArmor restricts user
    # namespaces, although Chrome's sandbox works in our pods.
    "AGENT_BROWSER_ARGS": "--disable-dev-shm-usage",
}

# Persistent working directory for the agent's terminal and messaging layer.
HERMES_WORKSPACE_DIR = "/workspace"
BOT_ENV_DIR = "/run/agentbarn/env"
_BOT_ENV_VOLUME = "bot-env"
_BOT_ENV_VOLUME_SIZE = "1Mi"
_BOT_PASSTHROUGH_PREFIXES = ("AF_GATEWAY_", "MEMORY_", "ARTIFACT_", "GOG_")
_BOT_PASSTHROUGH_ALWAYS = ("AAI_CONFIG", "AGENT_ID", "INGEST_URL", "INGEST_API_KEY")
_NEVER_PASSTHROUGH_PREFIXES = ("OPENAI_", "OPENROUTER_", "API_SERVER_", "FIRECRAWL_")


def _hermes_config_core(
    model: str,
    litellm_base_url: str,
    enabled_plugins: list[str],
    approval_mode: str = "auto",
    max_turns: int | None = None,
) -> dict:
    _, sep, model_name = model.partition("/")
    if not sep:
        model_name = model
    return {
        "toolsets": ["all"],
        # Tool search hides plugin and MCP tools behind a search bridge, so the model must look
        # agentbarn_task up before every use and, in practice, skips it. Our Agents have no other
        # deferrable tools, so serving them all directly costs one schema; revisit if MCP lands.
        "tools": {"tool_search": {"enabled": "off"}},
        "model": {
            "provider": "openrouter",
            "default": model_name,
            "model": model_name,
            "base_url": litellm_base_url,
            "api_mode": "chat_completions",
        },
        "terminal": {
            "backend": "local",
            "cwd": HERMES_WORKSPACE_DIR,
            "timeout": 120,
            # Hermes snapshots a login shell, which resets the inherited PATH.
            # Keep its usual user init files, then restore our runtime tools.
            "shell_init_files": [
                "~/.profile",
                "~/.bash_profile",
                "~/.bashrc",
                "/app/config/terminal-env.sh",
            ],
        },
        "memory": {
            "memory_enabled": True,
            "user_profile_enabled": True,
            "memory_char_limit": HERMES_MEMORY_CHAR_LIMIT,
            "user_char_limit": HERMES_USER_CHAR_LIMIT,
        },
        "compression": {
            "enabled": True,
        },
        "browser": dict(HERMES_BROWSER_CONFIG),
        "agent": {
            "max_turns": max_turns if max_turns is not None else HERMES_DEFAULT_MAX_TURNS,
        },
        "display": {
            "tool_progress": "all",
            "platforms": {},
        },
        # Deliver scheduled results as the agent wrote them, without Hermes'
        # "Cronjob Response" header and "stop reminder" footer.
        "cron": {"wrap_response": False},
        # Hermes keeps every session in state.db unless pruned; frequent crons grew one
        # Agent's past 1 GB, where checkpoints lag and corruption costs the most. Pruning
        # runs at gateway start, at most daily, and only touches ended sessions. Cron
        # sessions get 7 days instead, pruned daily by session-prune.py from start.sh.
        "sessions": {"auto_prune": True, "retention_days": HERMES_SESSION_RETENTION_DAYS},
        "group_sessions_per_user": False,
        "plugins": {
            "enabled": enabled_plugins,
        },
        # Agent Barn materializes pinned Skills in the persistent workspace,
        # while Hermes otherwise scans only $HERMES_HOME/skills.
        "skills": {
            "external_dirs": [f"{HERMES_WORKSPACE_DIR}/skills"],
        },
        "approvals": {
            "mode": _HERMES_APPROVAL_MODE.get(approval_mode, "smart"),
            "timeout": _HERMES_APPROVAL_TIMEOUT_SECONDS,
            "cron_mode": _HERMES_HEADLESS_APPROVAL_MODE,
            "single_query_mode": _HERMES_HEADLESS_APPROVAL_MODE,
        },
        # Left on "auto", auxiliary tasks resolve via provider=openrouter, find no
        # OPENROUTER_API_KEY, and fall back to a keyless client the LiteLLM proxy
        # rejects: smart approval escalated every flagged command, and title
        # generation and vision failed. "custom" reuses OPENAI_API_KEY from the
        # runtime secret against the same proxy. The main model stays on
        # "openrouter" because "custom" there drops that key. Two tasks resolve their
        # key differently and stay unpinned: see _HERMES_RUNTIME_INHERITING_TASKS.
        "auxiliary": {
            task: {"provider": "custom", "base_url": litellm_base_url, "model": model_name}
            for task in _HERMES_AUXILIARY_TASKS
        },
    }


# Where the listen-in guard reads the tools a listening turn may use. Hermes leaves top-level
# keys that start with "_" alone.
LISTEN_IN_GUARD_KEY = "_agentbarn_listen_in"


def _enable_listen_in(
    config: dict, rooms_by_platform: dict[str, list[str]], allowed_tools: list[str] | None = None
) -> None:
    for platform, rooms in rooms_by_platform.items():
        config[platform][_LISTEN_IN_ROOM_SETTINGS[platform]] = rooms
        # Verbose output would post a listening turn's progress into the room.
        config["display"]["platforms"][platform].update(tool_progress="off", interim_assistant_messages=False)
    config["plugins"]["enabled"].append("agentbarn-listen-in")
    if allowed_tools is not None:
        config[LISTEN_IN_GUARD_KEY] = {"allowed_tools": list(allowed_tools)}
    # Each queued message must stay its own turn with its own classification, and
    # an unaddressed message must neither interrupt a turn nor be acknowledged.
    config["display"].update(busy_input_mode="queue", busy_text_mode="interrupt", busy_ack_enabled=False)
    # Hermes otherwise hides plugin tools, post_to_room included, behind its tool search.
    config["tools"] = {"tool_search": {"enabled": "off"}}


def build_hermes_gateway_config(
    model: str,
    litellm_base_url: str,
    approval_mode: str = "auto",
    native_slack: bool = False,
    native_discord: bool = False,
    discord_require_mention: bool = True,
    telegram_settings: dict | None = None,
    runtime_teams: bool = False,
    verbose_mode: bool = False,
    agentbarn_telegram: AgentBarnTelegramRuntime | None = None,
    memory_enabled: bool = False,
    max_turns: int | None = None,
    slack_listen_in: list[str] | None = None,
    discord_listen_in: list[str] | None = None,
    custom_slack: bool = False,
    slack_allowed_bots: bool = False,
    whatsapp_settings: dict | None = None,
    listen_in_allowed_tools: list[str] | None = None,
    env_passthrough: Iterable[str] = (),
) -> dict:
    """``listen_in_allowed_tools`` limits the tools a listen-in turn may use; None allows them all.

    ``env_passthrough`` names the pod's variables that Hermes hands to the code it runs, which it
    otherwise starts without them.
    """
    plugins = ["telemetry-push", "agentbarn-tasks", "agentbarn-workflows", "agentbarn-notices"]
    if (
        native_slack
        or native_discord
        or telegram_settings is not None
        or runtime_teams
        or agentbarn_telegram
        or whatsapp_settings is not None
    ):
        plugins.append("agentbarn-observer")
    if native_slack:
        plugins.append("agentbarn-slack-access")
        if custom_slack:
            # Sends this Connection's Slack calls to its Custom Slack server.
            plugins.append("agentbarn-slack-compat")
    config = _hermes_config_core(
        model, litellm_base_url, enabled_plugins=plugins, approval_mode=approval_mode, max_turns=max_turns
    )
    if names := sorted(env_passthrough):
        config["terminal"]["env_passthrough"] = names
    config["memory"]["provider"] = "hindsight" if memory_enabled else ""
    if memory_enabled:
        config["memory"]["hindsight"] = hermes_memory_settings()
    if native_slack:
        config["slack"] = {
            "reply_in_thread": True,
            "reply_broadcast": False,
            # Unknown DM senders would otherwise receive a pairing code.
            "unauthorized_dm_behavior": "ignore",
        }
        # Slack's markdown block renders standard markdown, tables included, where
        # mrkdwn would fence them as code. Hermes resends plain mrkdwn if rejected.
        slack_extra: dict = {"markdown_blocks": True}
        if slack_allowed_bots:
            slack_extra["allow_bots"] = "mentions"
        config["platforms"] = {"slack": {"extra": slack_extra}}
        # The Agent's Verbose mode. Progress accumulates in one edited message
        # rather than a permanent Slack line per tool call.
        config["display"]["platforms"]["slack"] = {
            "tool_progress": "all" if verbose_mode else "off",
            "tool_progress_grouping": "accumulate",
            "interim_assistant_messages": verbose_mode,
        }
    if native_discord:
        config["discord"] = {
            # Agent Barn's Discord contract requires the same mention policy in
            # parent channels and threads. Hermes otherwise keeps responding in
            # a thread after its first turn without another mention.
            "require_mention": discord_require_mention,
            "thread_require_mention": discord_require_mention,
        }
        config["display"]["platforms"]["discord"] = {
            "tool_progress": "all" if verbose_mode else "off",
            "tool_progress_grouping": "accumulate",
            "interim_assistant_messages": verbose_mode,
        }
    if telegram_settings is not None:
        # Unknown DM senders would otherwise receive a pairing code.
        telegram: dict = {"unauthorized_dm_behavior": "ignore"}
        if telegram_settings.get("group_policy", "allowlist") != "open" and not _setting_ids(
            telegram_settings, "allowed_chat_ids"
        ):
            # An empty chat allowlist means "any group" to Hermes; an empty group
            # sender allowlist is the only gate that turns groups off entirely.
            telegram["group_allow_from"] = []
        config["telegram"] = telegram
        config["display"]["platforms"]["telegram"] = {
            "tool_progress": "all" if verbose_mode else "off",
            "tool_progress_grouping": "accumulate",
            "interim_assistant_messages": verbose_mode,
        }
    if agentbarn_telegram is not None:
        # Linking already admitted every sender, and groups are not part of Agent
        # Barn Telegram; an empty group sender allowlist is Hermes' only group off switch.
        config["telegram"] = {"unauthorized_dm_behavior": "ignore", "group_allow_from": []}
        config.setdefault("platforms", {})["telegram"] = {
            "extra": {
                "base_url": f"{agentbarn_telegram.api_root}/bot",
                "base_file_url": f"{agentbarn_telegram.api_root}/file/bot",
            }
        }
        config["display"]["platforms"]["telegram"] = {
            "tool_progress": "all" if verbose_mode else "off",
            "tool_progress_grouping": "accumulate",
            "interim_assistant_messages": verbose_mode,
        }
    if whatsapp_settings is not None:
        config.setdefault("platforms", {})["whatsapp"] = {"extra": native_whatsapp_extra(whatsapp_settings)}
        config["display"]["platforms"]["whatsapp"] = {
            "tool_progress": "all" if verbose_mode else "off",
            "tool_progress_grouping": "accumulate",
            "interim_assistant_messages": verbose_mode,
        }
    if runtime_teams:
        config["display"]["platforms"]["teams"] = {
            "tool_progress": "all" if verbose_mode else "off",
            "tool_progress_grouping": "accumulate",
            "interim_assistant_messages": verbose_mode,
        }
    for display in config["display"]["platforms"].values():
        display["long_running_notifications"] = False
    listen_in = {
        "slack": slack_listen_in if native_slack else None,
        "discord": discord_listen_in if native_discord else None,
        "telegram": _setting_ids(telegram_settings or {}, "listen_in_chat_ids") if not agentbarn_telegram else None,
    }
    if rooms_by_platform := {platform: rooms for platform, rooms in listen_in.items() if rooms}:
        _enable_listen_in(config, rooms_by_platform, listen_in_allowed_tools)
    return config


def bot_passthrough_names(bot_env_names: Iterable[str], tool_env_names: Iterable[str]) -> list[str]:
    matched = {name for name in bot_env_names if name.startswith(_BOT_PASSTHROUGH_PREFIXES)}
    tools = {name for name in tool_env_names if not name.startswith(_NEVER_PASSTHROUGH_PREFIXES)}
    return sorted({*_BOT_PASSTHROUGH_ALWAYS, *matched, *tools})


def with_passthrough_placeholders(env: dict[str, str], names: Iterable[str]) -> None:
    for name in names:
        env.setdefault(name, "")


def bot_gateway_config(
    config: dict,
    *,
    slack_settings: dict | None = None,
    telegram_settings: dict | None = None,
    discord_settings: dict | None = None,
) -> dict:
    profile = copy.deepcopy(config)
    platforms = profile.setdefault("platforms", {})
    platforms["api_server"] = {"enabled": False}
    if slack_settings is not None:
        extra = platforms.setdefault("slack", {}).setdefault("extra", {})
        extra["require_mention"] = True
        extra["thread_require_mention"] = slack_settings.get("thread_mention_policy") != "start_only"
        extra["disable_dms"] = slack_settings.get("dm_policy", "off") == "off"
        if slack_settings.get("group_policy", "allowlist") == "allowlist":
            extra["allowed_channels"] = list(slack_settings.get("channel_ids") or [])
    if telegram_settings is not None:
        extra = platforms.setdefault("telegram", {}).setdefault("extra", {})
        extra["require_mention"] = True
        if telegram_settings.get("group_policy", "allowlist") == "open":
            extra["group_allowed_chats"] = "*"
        elif chat_ids := _setting_ids(telegram_settings, "allowed_chat_ids"):
            extra["allowed_chats"] = extra["group_allowed_chats"] = chat_ids
    if discord_settings is not None:
        extra = platforms.setdefault("discord", {}).setdefault("extra", {})
        extra["require_mention"] = extra["thread_require_mention"] = discord_settings.get("require_mention", True)
    for platform, settings in (
        ("slack", slack_settings),
        ("telegram", telegram_settings),
        ("discord", discord_settings),
    ):
        if settings is not None:
            setting = _LISTEN_IN_ROOM_SETTINGS[platform]
            platforms[platform]["extra"][setting] = list((profile.get(platform) or {}).get(setting) or [])
    return profile


def native_slack_env(
    settings: dict,
    credentials: dict,
    home_channel: ConversationLocation | None = None,
) -> dict[str, str]:
    """Map a Slack Connection onto the native Hermes Slack adapter's environment.

    ``home_channel`` is the Connection's resolved default delivery target, which
    native cron jobs without an origin deliver to.

    The Slack access plugin enforces the DM sender and channel allowlists
    independently, before the adapter fetches attachments.
    """
    env = {
        "SLACK_BOT_TOKEN": credentials["bot_token"],
        "SLACK_APP_TOKEN": credentials["app_token"],
        "SLACK_REQUIRE_MENTION": "true",
        "SLACK_THREAD_REQUIRE_MENTION": "true" if settings.get("thread_mention_policy") != "start_only" else "false",
        "SLACK_DISABLE_DMS": "true" if settings.get("dm_policy", "off") == "off" else "false",
        # Delegate Slack admission to the mandatory Connection-policy plugin.
        # Also prevents Hermes' startup warning from claiming all senders are denied.
        "SLACK_ALLOW_ALL_USERS": "true",
        "AGENTBARN_SLACK_DM_POLICY": settings.get("dm_policy", "off"),
        "AGENTBARN_SLACK_GROUP_POLICY": settings.get("group_policy", "allowlist"),
        "AGENTBARN_SLACK_DM_ALLOWED_USERS": ",".join(settings.get("dm_user_ids") or []),
    }
    if settings.get("group_policy", "allowlist") == "allowlist":
        env["SLACK_ALLOWED_CHANNELS"] = ",".join(settings.get("channel_ids") or [])
    env["AGENTBARN_SLACK_BOT_POLICY"] = slack_bot_policy(settings)
    if env["AGENTBARN_SLACK_BOT_POLICY"] == "allowlist":
        env["AGENTBARN_SLACK_ALLOWED_BOTS"] = ",".join(settings["allowed_bot_ids"])
    if api_url := settings.get("api_url"):
        # Read by agentbarn-slack-compat, which routes only calls carrying these tokens.
        env["AGENTBARN_SLACK_COMPAT_API_URL"] = api_url
        env["AGENTBARN_SLACK_COMPAT_BOT_TOKEN"] = credentials["bot_token"]
        env["AGENTBARN_SLACK_COMPAT_APP_TOKEN"] = credentials["app_token"]
    if home_channel is not None:
        env["SLACK_HOME_CHANNEL"] = home_channel.id
        env["SLACK_HOME_CHANNEL_NAME"] = home_channel.display_name or ""
        if home_channel.thread_id:
            env["SLACK_HOME_CHANNEL_THREAD_ID"] = home_channel.thread_id
    else:
        # Hermes uses only the presence of this variable to decide whether to
        # show its home-channel onboarding message. A sentinel keeps an
        # intentionally-unconfigured Connection quiet; an originless native
        # cron delivery still fails safely rather than landing in a real channel.
        env["SLACK_HOME_CHANNEL"] = _NO_HOME_CHANNEL
    return env


def native_discord_env(settings: dict, credentials: dict) -> dict[str, str]:
    """Map the Discord Connection's native Hermes authorization gates."""
    env = {
        "DISCORD_BOT_TOKEN": credentials["bot_token"],
        "DISCORD_ALLOW_ALL_USERS": "true" if settings.get("allow_all_users") else "false",
    }
    for settings_key, env_key in (
        ("allowed_channel_ids", "DISCORD_ALLOWED_CHANNELS"),
        ("allowed_user_ids", "DISCORD_ALLOWED_USERS"),
        ("allowed_role_ids", "DISCORD_ALLOWED_ROLES"),
    ):
        if values := _setting_ids(settings, settings_key):
            env[env_key] = ",".join(values)
    if home_channel_id := settings.get("home_channel_id"):
        env["DISCORD_HOME_CHANNEL"] = str(home_channel_id)
    else:
        env["DISCORD_HOME_CHANNEL"] = _NO_HOME_CHANNEL
    return env


_WHATSAPP_POLICIES = {"off": "disabled", "allowlist": "allowlist", "open": "open"}


def native_whatsapp_extra(settings: dict) -> dict:
    """The WhatsApp Connection's access policy, which the Hermes adapter enforces at intake.

    Config keys win over Hermes' WHATSAPP_* variables, and an explicit empty list stays
    an empty allowlist. Agent Barn never uses ``pairing``: unknown senders get no reply.
    """
    if settings.get("mode") == "self_chat":
        # The bridge passes on only the owner's own Message yourself chat, so nothing
        # else reaches the adapter. The prefix tells the Agent's replies from the owner's.
        return {
            "dm_policy": "open",
            "allow_from": [],
            "group_policy": "disabled",
            "group_allow_from": [],
            "require_mention": True,
            "reply_prefix": "🤖 ",
        }
    return {
        "dm_policy": _WHATSAPP_POLICIES[settings.get("dm_policy", "allowlist")],
        "allow_from": list(settings.get("allowed_numbers") or []),
        "group_policy": _WHATSAPP_POLICIES[settings.get("group_policy", "off")],
        "group_allow_from": list(settings.get("allowed_group_ids") or []),
        "require_mention": bool(settings.get("require_mention", True)),
    }


def native_whatsapp_env(settings: dict) -> dict[str, str]:
    """Enable the native Hermes WhatsApp bridge in bot mode for a WhatsApp Connection.

    The bridge drops every non-owner message whose sender is not in
    WHATSAPP_ALLOWED_USERS, groups included, before the adapter sees it. It gets the
    number list only when Agent Barn allows nothing but those numbers' DMs; otherwise
    ``*``, and the adapter applies the Connection's DM and group policy. The adapter has
    already admitted a message by the time the gateway authorizes it, so the gateway
    admits all, as for Slack. In self-chat mode the bridge itself passes on only the
    owner's Message yourself chat.
    """
    self_chat = settings.get("mode") == "self_chat"
    dm_policy = settings.get("dm_policy", "allowlist")
    numbers_only = not self_chat and dm_policy != "open" and settings.get("group_policy", "off") == "off"
    return {
        "WHATSAPP_ENABLED": "true",
        "WHATSAPP_MODE": "self-chat" if self_chat else "bot",
        "WHATSAPP_ALLOWED_USERS": ",".join(settings.get("allowed_numbers") or []) if numbers_only else "*",
        "WHATSAPP_ALLOW_ALL_USERS": "true",
        "WHATSAPP_HOME_CHANNEL": _NO_HOME_CHANNEL,
    }


def agentbarn_telegram_env(runtime: AgentBarnTelegramRuntime) -> dict[str, str]:
    """Run the native Hermes Telegram adapter behind Agent Barn's shared bot.

    Webhook mode receives the updates Agent Barn forwards; ``base_url`` in the
    gateway config sends every Bot API call to Agent Barn's proxy with a
    stand-in token. Groups are closed in the gateway config.
    """
    return {
        "TELEGRAM_BOT_TOKEN": runtime.api_token,
        "TELEGRAM_ALLOW_ALL_USERS": "true",
        "TELEGRAM_REQUIRE_MENTION": "true",
        "TELEGRAM_WEBHOOK_URL": runtime.webhook_url,
        "TELEGRAM_WEBHOOK_PORT": str(RUNTIME_WEBHOOK_PORT),
        "TELEGRAM_WEBHOOK_HOST": "0.0.0.0",
        "TELEGRAM_WEBHOOK_SECRET": runtime.webhook_secret,
        "TELEGRAM_HOME_CHANNEL": _NO_HOME_CHANNEL,
        # Native Hermes delivers scheduled results to their origin.
        "AGENTBARN_SCHEDULED_DELIVERY": "0",
    }


def native_telegram_env(settings: dict, credentials: dict) -> dict[str, str]:
    """Map a Telegram Connection onto the native Hermes Telegram adapter.

    Groups always require a mention (or a reply to the bot); DMs never do. Hermes
    authorizes a sender if any gate admits them, so a DM allowlist also admits
    those users in groups; the adapter's chat allowlist still confines groups.
    ``build_hermes_gateway_config(telegram_settings=...)`` closes groups when the
    allowlist is empty.
    """
    env = {
        "TELEGRAM_BOT_TOKEN": credentials["bot_token"],
        "TELEGRAM_REQUIRE_MENTION": "true",
    }
    if settings.get("group_policy", "allowlist") == "open":
        env["TELEGRAM_GROUP_ALLOWED_CHATS"] = "*"
    elif chat_ids := _setting_ids(settings, "allowed_chat_ids"):
        # The adapter drops other groups; the gateway admits any member of these.
        env["TELEGRAM_ALLOWED_CHATS"] = env["TELEGRAM_GROUP_ALLOWED_CHATS"] = ",".join(chat_ids)
    dm_policy = settings.get("dm_policy", "off")
    if dm_policy == "open":
        env["TELEGRAM_ALLOW_ALL_USERS"] = "true"
    elif dm_policy == "allowlist" and (user_ids := _setting_ids(settings, "allowed_user_ids")):
        env["TELEGRAM_ALLOWED_USERS"] = ",".join(user_ids)
    if home_channel_id := settings.get("home_channel_id"):
        env["TELEGRAM_HOME_CHANNEL"] = str(home_channel_id)
    else:
        env["TELEGRAM_HOME_CHANNEL"] = _NO_HOME_CHANNEL
    return env


def runtime_teams_env(settings: dict, credentials: dict) -> dict[str, str]:
    """Map a Teams Connection onto Hermes' runtime-owned Bot Framework adapter.

    The public Agent Barn webhook verifies Bot Framework authentication and
    applies the Connection's DM/channel policy before forwarding an activity.
    The private runtime listener therefore admits the already-authorized event.
    """
    env = {
        "TEAMS_CLIENT_ID": credentials["app_id"],
        "TEAMS_CLIENT_SECRET": credentials["app_password"],
        "TEAMS_TENANT_ID": credentials["tenant_id"],
        "TEAMS_ALLOW_ALL_USERS": "true",
        "TEAMS_PORT": "3978",
    }
    if home_channel_id := settings.get("home_channel_id"):
        env["TEAMS_HOME_CHANNEL"] = str(home_channel_id)
    else:
        env["TEAMS_HOME_CHANNEL"] = _NO_HOME_CHANNEL
    return env


def build_hermes_config_map(
    agent_id: UUID,
    org_id: UUID,
    namespace: str,
    soul_md: str,
    identity_md: str,
    user_md: str,
    tools_md: str,
    agents_md: str,
    boot_md: str,
    heartbeat_md: str,
    hermes_config: dict,
    aai_cli_config_toml: str | None = None,
    aai_cli_setup_sh: str | None = None,
    gog_setup_sh: str | None = None,
    gog_shim_sh: str | None = None,
    skills_json: str | None = None,
    memory_enabled: bool = False,
    artifacts_enabled: bool = False,
    chat_attachments: bool = False,
    bots_manifest: str | None = None,
) -> client.V1ConfigMap:
    data: dict[str, str] = {
        # A cron run without a workdir loads SOUL.md but skips /workspace/AGENTS.md, so the
        # precedence and scheduled-runs policies appended there never reach that run.
        "SOUL.md": soul_md + HERMES_BOOTLOADER_FOOTER + build_precedence_policy_md() + build_scheduled_runs_policy_md(),
        "IDENTITY.md": identity_md,
        "USER.md": user_md,
        "agentbarn_memory.py": MEMORY_WRITE_TOOL,
        "agentbarn_artifacts.py": ARTIFACT_TOOL,
        "agentbarn-artifacts": ARTIFACT_COMMAND,
        "agentbarn-memory": MEMORY_COMMAND,
        "agentbarn_task.py": TASK_TOOL,
        "agentbarn-task": TASK_COMMAND,
        "agentbarn_workflow.py": WORKFLOW_TOOL,
        "agentbarn-workflow": WORKFLOW_COMMAND,
        "TOOLS.md": tools_md,
        "AGENTS.md": agents_md
        + TASK_TOOL_INSTRUCTIONS
        + WORKFLOW_TOOL_INSTRUCTIONS
        + (artifact_instructions(chat_attachments) if artifacts_enabled else "")
        + (MEMORY_TOOL_INSTRUCTIONS if memory_enabled else ""),
        "BOOT.md": boot_md,
        "HEARTBEAT.md": heartbeat_md,
        "hermes-config.yaml": yaml.dump(hermes_config, default_flow_style=False, sort_keys=False),
        "telemetry-push-plugin.yaml": TELEMETRY_PUSH_PLUGIN_YAML,
        "telemetry-push-init.py": TELEMETRY_PUSH_PLUGIN_INIT,
        "agentbarn-observer-plugin.yaml": OBSERVER_PLUGIN_YAML,
        "agentbarn-tasks-plugin.yaml": TASKS_PLUGIN_YAML,
        "agentbarn-tasks-init.py": TASKS_PLUGIN_INIT,
        "agentbarn-workflows-plugin.yaml": WORKFLOWS_PLUGIN_YAML,
        "agentbarn-workflows-init.py": WORKFLOWS_PLUGIN_INIT,
        "agentbarn-notices-plugin.yaml": NOTICES_PLUGIN_YAML,
        "agentbarn-notices-init.py": NOTICES_PLUGIN_INIT,
        "agentbarn-observer-init.py": OBSERVER_PLUGIN_INIT,
        "agentbarn-listen-in-plugin.yaml": LISTEN_IN_PLUGIN_YAML,
        "agentbarn-listen-in-init.py": LISTEN_IN_PLUGIN_INIT,
        "listen-in-check.py": LISTEN_IN_CHECK_PY,
        "slack-access-plugin.yaml": SLACK_ACCESS_PLUGIN_YAML,
        "slack-access-init.py": SLACK_ACCESS_PLUGIN_INIT,
        "slack-compat-plugin.yaml": SLACK_COMPAT_PLUGIN_YAML,
        "slack-compat-init.py": SLACK_COMPAT_PLUGIN_INIT,
        "healthz-server.py": HERMES_HEALTHZ_PY,
        "config-merge.py": HERMES_CONFIG_MERGE_PY,
        "memory-setup.py": HERMES_MEMORY_SETUP_PY,
        "memory-gateway-ready.py": MEMORY_GATEWAY_READY_PY,
        "unfinished-tasks.py": UNFINISHED_TASKS_PY,
        "start.sh": HERMES_START_SH,
        "session-prune.py": HERMES_SESSION_PRUNE_PY,
        "terminal-env.sh": 'export PATH="/home/hermes/.local/bin:$PATH"\n',
        "communications-runtime-adapter.py": COMMUNICATIONS_RUNTIME_ADAPTER_PY,
        "agent-trigger-server.py": AGENT_TRIGGER_SERVER_PY,
        "retire-messaging.py": RETIRE_MESSAGING_PY,
        "boot-run.py": HERMES_BOOT_RUN_PY,
        "file-sync.py": FILE_SYNC_PY,
        "file-sync-rules.json": json.dumps(rules_manifest(RUNTIME_HERMES)),
    }
    if aai_cli_config_toml is not None:
        data["aai-cli-config.toml"] = aai_cli_config_toml
    if aai_cli_setup_sh is not None:
        data["aai-cli-setup.sh"] = aai_cli_setup_sh
    if gog_setup_sh is not None:
        data["gog-setup.sh"] = gog_setup_sh
    if gog_shim_sh is not None:
        # Installed onto PATH by gog-setup.sh; start.sh puts that directory ahead of
        # /usr/local/bin so every agent command resolves the wrapper first.
        data["gog-shim.sh"] = gog_shim_sh
    if skills_json is not None:
        data["skills.json"] = skills_json
    if bots_manifest is not None:
        data["bots.json"] = bots_manifest
        data["bot-setup.py"] = BOT_SETUP_PY
        data["bot-run.py"] = BOT_RUN_PY
    return client.V1ConfigMap(
        metadata=client.V1ObjectMeta(
            name=_resource_name(agent_id),
            namespace=namespace,
            labels=_labels(agent_id, org_id),
        ),
        data=data,
    )


def build_secret_hermes_runtime(
    agent_id: UUID,
    org_id: UUID,
    namespace: str,
    agent_name: str,
    *,
    runtime_api_key: str,
    litellm_api_key: str,
    litellm_base_url: str,
    verbose_mode: bool = False,
    approval_mode: str = "auto",
) -> client.V1Secret:
    return client.V1Secret(
        metadata=client.V1ObjectMeta(
            name=_resource_name(agent_id),
            namespace=namespace,
            labels=_labels(agent_id, org_id),
        ),
        string_data={
            "OPENAI_API_KEY": litellm_api_key,
            "OPENAI_BASE_URL": litellm_base_url,
            "OPENROUTER_BASE_URL": litellm_base_url,
            "API_SERVER_ENABLED": "true",
            # Only in-pod callers (adapter, boot-run, healthz) reach the API server,
            # and the Service does not expose it; loopback keeps the unsandboxed
            # terminal off the pod network.
            "API_SERVER_HOST": "127.0.0.1",
            "API_SERVER_PORT": "8642",
            "API_SERVER_KEY": runtime_api_key,
            "API_SERVER_MODEL_NAME": agent_name,
            "RUNTIME_API_KEY": runtime_api_key,
            "RUNTIME_API_URL": "http://127.0.0.1:8642",
            "RUNTIME_MODEL": agent_name,
            "RUNTIME_KIND": "hermes",
            "AGENT_TRIGGER_RECEIPT_PATH": "/opt/data/agent-trigger-receipts.sqlite3",
            "VERBOSE_MODE": "true" if verbose_mode else "false",
            "APPROVAL_MODE": approval_mode,
        },
    )


def _bot_env(bot_ids: Sequence[UUID]) -> list[client.V1EnvVar]:
    return [client.V1EnvVar(name="GATEWAY_MULTIPLEX_PROFILES", value="1")] if bot_ids else []


def _bot_mounts(bot_ids: Sequence[UUID]) -> list[client.V1VolumeMount]:
    if not bot_ids:
        return []
    return [client.V1VolumeMount(name=_BOT_ENV_VOLUME, mount_path=BOT_ENV_DIR), *bot_mounts(bot_ids)]


def _bot_volumes(bot_ids: Sequence[UUID]) -> list[client.V1Volume]:
    if not bot_ids:
        return []
    env_volume = client.V1Volume(
        name=_BOT_ENV_VOLUME,
        empty_dir=client.V1EmptyDirVolumeSource(medium="Memory", size_limit=_BOT_ENV_VOLUME_SIZE),
    )
    return [env_volume, *bot_volumes(bot_ids)]


def build_hermes_deployment(
    agent_id: UUID,
    org_id: UUID,
    namespace: str,
    image: str,
    image_pull_secret: str = "",
    *,
    resources: client.V1ResourceRequirements,
    bot_ids: Sequence[UUID] = (),
) -> client.V1Deployment:
    """The Agent's Deployment. `resources` is the agent container's, from its Agent Size.

    Unlike OpenClaw's V8 heap, CPython never reads the cgroup limit: here the limit is a
    hard cap on the real working set, so a Hermes Agent that outgrows its size is OOMKilled
    rather than collecting sooner.
    """
    name = _resource_name(agent_id)
    labels = _labels(agent_id, org_id, runtime="hermes")

    return client.V1Deployment(
        metadata=client.V1ObjectMeta(
            name=name,
            namespace=namespace,
            labels=labels,
        ),
        spec=client.V1DeploymentSpec(
            replicas=1,
            # See the OpenClaw builder: RWO PVC + surge = doubled memory and a
            # volume deadlock on every config change.
            strategy=client.V1DeploymentStrategy(type="Recreate"),
            selector=client.V1LabelSelector(match_labels={"app": name}),
            template=client.V1PodTemplateSpec(
                metadata=client.V1ObjectMeta(labels=labels),
                spec=client.V1PodSpec(
                    automount_service_account_token=False,
                    image_pull_secrets=(
                        [client.V1LocalObjectReference(name=image_pull_secret)] if image_pull_secret else None
                    ),
                    init_containers=[
                        client.V1Container(
                            name="fix-pvc-owner",
                            image=image,
                            command=[
                                "sh",
                                "-c",
                                "mkdir -p /opt/data/workspace && chown -R hermes:hermes /opt/data",
                            ],
                            security_context=client.V1SecurityContext(run_as_user=0),
                            # Fixed, not the size: see INIT_CONTAINER_RESOURCES.
                            resources=INIT_CONTAINER_RESOURCES,
                            volume_mounts=[
                                client.V1VolumeMount(name="data", mount_path="/opt/data"),
                            ],
                        )
                    ],
                    containers=[
                        client.V1Container(
                            name="agent",
                            image=image,
                            command=["/usr/bin/tini", "--", "sh", "/app/config/start.sh"],
                            resources=resources,
                            readiness_probe=client.V1Probe(
                                http_get=client.V1HTTPGetAction(
                                    path="/ready",
                                    port=8081,
                                ),
                                initial_delay_seconds=30,
                                period_seconds=15,
                                failure_threshold=6,
                            ),
                            liveness_probe=client.V1Probe(
                                http_get=client.V1HTTPGetAction(
                                    path="/live",
                                    port=8081,
                                ),
                                initial_delay_seconds=60,
                                period_seconds=60,
                                failure_threshold=5,
                                timeout_seconds=5,
                            ),
                            env=[
                                # The hermes process starts in its install dir
                                # (/opt/hermes) and the runtime user's HOME is
                                # /opt/data (the state dir), so without these the
                                # agent's shell is anchored in the wrong place and
                                # relative writes miss the persistent /workspace.
                                # ocbw sets both alongside terminal.cwd — mirror it.
                                client.V1EnvVar(name="TERMINAL_CWD", value=HERMES_WORKSPACE_DIR),
                                client.V1EnvVar(name="MESSAGING_CWD", value=HERMES_WORKSPACE_DIR),
                                *_bot_env(bot_ids),
                            ],
                            env_from=[client.V1EnvFromSource(secret_ref=client.V1SecretEnvSource(name=name))],
                            volume_mounts=[
                                memory_command_mount(),
                                task_command_mount(),
                                workflow_command_mount(),
                                artifact_command_mount(),
                                client.V1VolumeMount(
                                    name="config",
                                    mount_path="/app/config",
                                ),
                                client.V1VolumeMount(
                                    name="data",
                                    mount_path="/opt/data",
                                ),
                                # /workspace is the agent's cwd; back it with the
                                # per-agent PVC so agent-written files survive
                                # restarts (AF-215) — like ocbw's persistent
                                # ./agents/<name>/workspace and OpenClaw's
                                # PVC-nested workspace. subPath keeps it a
                                # sibling of the /opt/data content on one PVC.
                                client.V1VolumeMount(
                                    name="data",
                                    mount_path=HERMES_WORKSPACE_DIR,
                                    sub_path="workspace",
                                ),
                                *_bot_mounts(bot_ids),
                            ],
                        )
                    ],
                    volumes=[
                        *_bot_volumes(bot_ids),
                        memory_command_volume(name),
                        task_command_volume(name),
                        workflow_command_volume(name),
                        artifact_command_volume(name),
                        client.V1Volume(
                            name="config",
                            config_map=client.V1ConfigMapVolumeSource(name=name),
                        ),
                        client.V1Volume(
                            name="data",
                            persistent_volume_claim=client.V1PersistentVolumeClaimVolumeSource(claim_name=name),
                        ),
                    ],
                ),
            ),
        ),
    )
