import copy
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from kubernetes import client

from api.domains.agents.models import BOT_LIVE_BASE_PORT, BOT_TRIGGER_BASE_PORT
from api.domains.agents.restore_point_job import RUNTIME_OPENCLAW
from api.domains.communications.models import ConversationLocation
from api.domains.communications.plugins.agentbarn_telegram import (
    RUNTIME_WEBHOOK_PATH,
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
from .browser import AGENT_BROWSER_VERSION, BROWSER_INSTRUCTIONS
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
    MEMORY_PLUGIN_PATH,
    MEMORY_TOOL_INSTRUCTIONS,
    MEMORY_WRITE_TOOL,
    memory_command_mount,
    memory_command_volume,
    openclaw_memory_settings,
)
from .tasks import TASK_COMMAND, TASK_TOOL, TASK_TOOL_INSTRUCTIONS, task_command_mount, task_command_volume
from .workflows import (
    WORKFLOW_COMMAND,
    WORKFLOW_TOOL,
    WORKFLOW_TOOL_INSTRUCTIONS,
    workflow_command_mount,
    workflow_command_volume,
)

_SCRIPTS = Path(__file__).parent.parent / "scripts" / "openclaw"
_COMMON_SCRIPTS = _SCRIPTS.parent
_TELEMETRY_PUSH = _SCRIPTS / "plugins" / "telemetry-push"
_OBSERVER = _SCRIPTS / "plugins" / "agentbarn-observer"
_BOT_ENV = _SCRIPTS / "plugins" / "agentbarn-bot-env"
_TASKS_PLUGIN = _SCRIPTS / "plugins" / "agentbarn-tasks"
_LIVE_PLUGIN = _SCRIPTS / "plugins" / "agentbarn-live"
_WORKFLOWS_PLUGIN = _SCRIPTS / "plugins" / "agentbarn-workflows"
_NOTICES_PLUGIN = _SCRIPTS / "plugins" / "agentbarn-notices"
_APPROVALS_PLUGIN = _SCRIPTS / "plugins" / "agentbarn-approvals"
_LISTEN_IN = _SCRIPTS / "plugins" / "agentbarn-listen-in"
_SLACK_ACCESS = _SCRIPTS / "plugins" / "agentbarn-slack-access"

# OpenClaw's gateway binds this port and its own `openclaw health` CLI resolves
# the same value with no way to override it, so the runtime must not be moved
# off it. The in-pod communications adapter is pointed here to match.
OPENCLAW_GATEWAY_PORT = 18789
OPENCLAW_LIVE_PORT = 8083

# The agent workspace on the persistent volume; OpenClaw attaches local files from here.
# The OpenClaw config, the legacy-migration script, and the file-delivery policy all use it.
OPENCLAW_WORKSPACE_DIR = "/home/node/.openclaw/workspace"
OPENCLAW_STATE_DIR = "/home/node/.openclaw"
MAIN_AGENT_ID = "main"
# OpenClaw injects each bootstrap file (AGENTS.md, SOUL.md, MEMORY.md...) into the
# prompt up to a per-file limit and silently keeps only the head, the tail and a digest
# of the middle of a longer one. Its 20,000 default is too tight: the sections Agent
# Barn appends to AGENTS.md alone take ~20,100, so a modest Template already lost
# rules from its middle. The total cap rises with it so a full AGENTS.md does not crowd
# SOUL.md and MEMORY.md out of their share.
OPENCLAW_BOOTSTRAP_MAX_CHARS = 40_000
OPENCLAW_BOOTSTRAP_TOTAL_MAX_CHARS = 80_000
MULTI_AGENT_RUNTIME_MODEL = "openclaw/main"
BOT_KEY_DIR = "/tmp/agentbarn-keys"
DEFAULT_ACCOUNT_ID = "default"
_BOT_TOKEN_NAMES = {
    "slack": {"botToken": "SLACK_BOT_TOKEN", "appToken": "SLACK_APP_TOKEN"},
    "telegram": {"botToken": "TELEGRAM_BOT_TOKEN"},
    "discord": {"token": "DISCORD_BOT_TOKEN"},
}

LISTEN_IN_SYSTEM_PROMPT = (
    "You are listening in on this room. Most messages here are not meant for you. "
    "Stay silent (do not call the message tool) for greetings, small talk, thanks, jokes, "
    "messages aimed at someone else, and anything you would only acknowledge or agree with. "
    "Speak (message action=send) only when you can add something concrete the people here are missing: "
    "a factual error or outdated claim worth correcting, missing context or a relevant fact you know, "
    "a risk or blocker, or an open question nobody has answered that you can answer. "
    "When you speak, send one short message with no greeting and get straight to the point. "
    "Before you speak, check facts with the tools you have. Never change anything on a message "
    "not addressed to you: no commits, pushes, file or ticket edits, or messages elsewhere. "
    "Messages that @mention you are normal requests; answer those as usual. "
    "Never answer an @mention with silence: if it asks for something you cannot do here, say so briefly."
)
_LISTEN_IN_ROOM = {"requireMention": False, "systemPrompt": LISTEN_IN_SYSTEM_PROMPT}

INIT_OPENCLAW_JS: str = (_SCRIPTS / "init-openclaw.js").read_text()
HEALTHZ_SERVER_JS: str = (_SCRIPTS / "healthz-server.js").read_text()
START_SH: str = (_SCRIPTS / "start.sh").read_text()
BROWSER_SETUP_SH: str = (
    (_SCRIPTS / "browser-setup.sh").read_text().replace("@AGENT_BROWSER_VERSION@", AGENT_BROWSER_VERSION)
)
OPENCLAW_PLUGINS_SH: str = (_SCRIPTS / "plugins.sh").read_text()
MEMORY_GATEWAY_READY_PY: str = (_COMMON_SCRIPTS / "memory-gateway-ready.py").read_text()
UNFINISHED_TASKS_PY: str = (_COMMON_SCRIPTS / "unfinished-tasks.py").read_text()
LEGACY_WORKSPACE_MIGRATION_SH: str = (
    (_SCRIPTS / "legacy-workspace-migration.sh").read_text().replace("@OPENCLAW_WORKSPACE_DIR@", OPENCLAW_WORKSPACE_DIR)
)
TELEMETRY_PUSH_INDEX_JS: str = (_TELEMETRY_PUSH / "index.js").read_text()
TELEMETRY_PUSH_PACKAGE_JSON: str = (_TELEMETRY_PUSH / "package.json").read_text()
TELEMETRY_PUSH_PLUGIN_JSON: str = (_TELEMETRY_PUSH / "openclaw.plugin.json").read_text()
OBSERVER_INDEX_JS: str = (_OBSERVER / "index.js").read_text()
OBSERVER_PACKAGE_JSON: str = (_OBSERVER / "package.json").read_text()
OBSERVER_PLUGIN_JSON: str = (_OBSERVER / "openclaw.plugin.json").read_text()
TASKS_PLUGIN_INDEX_JS: str = (_TASKS_PLUGIN / "index.js").read_text()
TASKS_PLUGIN_PACKAGE_JSON: str = (_TASKS_PLUGIN / "package.json").read_text()
TASKS_PLUGIN_JSON: str = (_TASKS_PLUGIN / "openclaw.plugin.json").read_text()
LIVE_PLUGIN_INDEX_JS: str = (_LIVE_PLUGIN / "index.js").read_text()
LIVE_PLUGIN_PACKAGE_JSON: str = (_LIVE_PLUGIN / "package.json").read_text()
LIVE_PLUGIN_JSON: str = (_LIVE_PLUGIN / "openclaw.plugin.json").read_text()
WORKFLOWS_PLUGIN_INDEX_JS: str = (_WORKFLOWS_PLUGIN / "index.js").read_text()
WORKFLOWS_PLUGIN_PACKAGE_JSON: str = (_WORKFLOWS_PLUGIN / "package.json").read_text()
WORKFLOWS_PLUGIN_JSON: str = (_WORKFLOWS_PLUGIN / "openclaw.plugin.json").read_text()
NOTICES_PLUGIN_INDEX_JS: str = (_NOTICES_PLUGIN / "index.js").read_text()
NOTICES_PLUGIN_PACKAGE_JSON: str = (_NOTICES_PLUGIN / "package.json").read_text()
NOTICES_PLUGIN_JSON: str = (_NOTICES_PLUGIN / "openclaw.plugin.json").read_text()
APPROVALS_PLUGIN_INDEX_JS: str = (_APPROVALS_PLUGIN / "index.js").read_text()
APPROVALS_PLUGIN_PACKAGE_JSON: str = (_APPROVALS_PLUGIN / "package.json").read_text()
APPROVALS_PLUGIN_JSON: str = (_APPROVALS_PLUGIN / "openclaw.plugin.json").read_text()
LISTEN_IN_INDEX_JS: str = (_LISTEN_IN / "index.js").read_text()
LISTEN_IN_PACKAGE_JSON: str = (_LISTEN_IN / "package.json").read_text()
LISTEN_IN_PLUGIN_JSON: str = (_LISTEN_IN / "openclaw.plugin.json").read_text()
SLACK_ACCESS_INDEX_JS: str = (_SLACK_ACCESS / "index.js").read_text()
SLACK_ACCESS_PACKAGE_JSON: str = (_SLACK_ACCESS / "package.json").read_text()
SLACK_ACCESS_PLUGIN_JSON: str = (_SLACK_ACCESS / "openclaw.plugin.json").read_text()
COMMUNICATIONS_RUNTIME_ADAPTER_PY: str = (_COMMON_SCRIPTS / "communications-runtime-adapter.py").read_text()
COMMUNICATIONS_LIVE_EVENTS_PY: str = (_COMMON_SCRIPTS / "communications_live_events.py").read_text()
RETIRE_MESSAGING_PY: str = (_COMMON_SCRIPTS / "retire-messaging.py").read_text()
AGENT_TRIGGER_SERVER_PY: str = (_COMMON_SCRIPTS / "agent-trigger-server.py").read_text()
FILE_SYNC_PY: str = (_COMMON_SCRIPTS / "file-sync.py").read_text()
BOT_SETUP_PY: str = (_SCRIPTS / "bot-setup.py").read_text()
BOT_RUN_PY: str = (_SCRIPTS / "bot-run.py").read_text()
BOT_ENV_INDEX_JS: str = (_BOT_ENV / "index.js").read_text()
BOT_ENV_PACKAGE_JSON: str = (_BOT_ENV / "package.json").read_text()
BOT_ENV_PLUGIN_JSON: str = (_BOT_ENV / "openclaw.plugin.json").read_text()


def _openclaw_config_core(
    model: str,
    litellm_base_url: str,
    binding_channel: str | None,
    channels: dict,
) -> dict:
    provider, _, model_name = model.partition("/")
    return {
        "models": {
            "providers": {
                provider: {
                    "baseUrl": litellm_base_url,
                    "models": [{"id": model_name, "name": model_name, "input": ["text"]}],
                }
            }
        },
        "agents": {
            "defaults": {
                "workspace": OPENCLAW_WORKSPACE_DIR,
                "model": {
                    "primary": model,
                },
                "heartbeat": {"every": "0m", "target": "none"},
                "bootstrapMaxChars": OPENCLAW_BOOTSTRAP_MAX_CHARS,
                "bootstrapTotalMaxChars": OPENCLAW_BOOTSTRAP_TOTAL_MAX_CHARS,
            }
        },
        "channels": channels,
        "bindings": (
            [{"type": "route", "agentId": "main", "match": {"channel": binding_channel}}] if binding_channel else []
        ),
        "tools": {
            "profile": "full",
            "exec": {"mode": "full"},
        },
        "memory": {"search": {"provider": "none"}},
        # OpenClaw's default ("main") shares one session across every sender's DMs, so a
        # multi-user Agent would carry one person's private conversation into the next.
        "session": {"dmScope": "per-channel-peer"},
        "plugins": {
            "allow": [
                "memory-core",
                "active-memory",
                "telemetry-push",
                "agentbarn-tasks",
                "agentbarn-workflows",
                "agentbarn-live",
                "agentbarn-notices",
                "agentbarn-approvals",
            ],
            "load": {
                "paths": [
                    "/home/node/.openclaw/local-plugins/telemetry-push",
                    "/home/node/.openclaw/local-plugins/agentbarn-tasks",
                    "/home/node/.openclaw/local-plugins/agentbarn-workflows",
                    "/home/node/.openclaw/local-plugins/agentbarn-live",
                    "/home/node/.openclaw/local-plugins/agentbarn-notices",
                    "/home/node/.openclaw/local-plugins/agentbarn-approvals",
                ]
            },
            "slots": {"memory": "memory-core"},
            "entries": {
                "memory-core": {"enabled": True},
                "active-memory": {
                    "enabled": True,
                    "config": {
                        "agents": ["main"],
                        "allowedChatTypes": ["direct", "group", "channel"],
                        "modelFallbackPolicy": "default-remote",
                        "queryMode": "recent",
                        "promptStyle": "balanced",
                        "timeoutMs": 15000,
                        "maxSummaryChars": 220,
                        "persistTranscripts": False,
                        "logging": True,
                    },
                },
                "telemetry-push": {
                    "enabled": True,
                    "hooks": {"allowConversationAccess": True},
                },
                # Its turn hooks read the run and add context, so they need conversation access.
                "agentbarn-tasks": {
                    "enabled": True,
                    "hooks": {"allowConversationAccess": True},
                },
                # Only a tool, built per run with the session key; no hooks.
                "agentbarn-workflows": {"enabled": True},
                "agentbarn-live": {"enabled": True},
                "agentbarn-notices": {
                    "enabled": True,
                    "hooks": {"allowConversationAccess": True},
                },
            },
        },
        "gateway": {
            "auth": {"mode": "token"},
            "http": {"endpoints": {"chatCompletions": {"enabled": True}}},
        },
        # The gateway loads internal hooks only when `hooks.internal` is configured, so without this the
        # bundled boot-md hook never runs BOOT.md. A named entry is an allowlist: no other hook is discovered.
        "hooks": {"internal": {"entries": {"boot-md": {"enabled": True}}}},
    }


_OBSERVER_PLUGIN_PATH = "/home/node/.openclaw/local-plugins/agentbarn-observer"
_BOT_ENV_PLUGIN_PATH = "/home/node/.openclaw/local-plugins/agentbarn-bot-env"
_LISTEN_IN_PLUGIN_PATH = "/home/node/.openclaw/local-plugins/agentbarn-listen-in"
_SLACK_ACCESS_PLUGIN_PATH = "/home/node/.openclaw/local-plugins/agentbarn-slack-access"
_NO_HOME_CHANNEL_TARGET = "channel:__agentbarn_no_home_channel__"


def _listen_in_rooms(channels: dict[str, dict]) -> dict[str, list[str]]:
    rooms_by_platform = {
        "slack": (channels.get("slack") or {}).get("channels") or {},
        "discord": {
            channel_id: room
            for guild in ((channels.get("discord") or {}).get("guilds") or {}).values()
            for channel_id, room in (guild.get("channels") or {}).items()
        },
        "telegram": (channels.get("telegram") or {}).get("groups") or {},
    }
    return {
        platform: [room_id for room_id, room in rooms.items() if room.get("systemPrompt") == LISTEN_IN_SYSTEM_PROMPT]
        for platform, rooms in rooms_by_platform.items()
    }


def _no_memory_saving_patterns(rooms: dict[str, list[str]]) -> list[str]:
    sessions = {"slack": "slack:channel", "discord": "discord:channel", "telegram": "telegram:group"}
    return [
        pattern
        for platform, room_ids in rooms.items()
        for room_id in room_ids
        for pattern in (
            f"agent:*:{sessions[platform]}:{room_id.lower()}",
            f"agent:*:{sessions[platform]}:{room_id.lower()}:**",
        )
    ]


def _stop_auto_threads_outside_listen_in(discord: dict) -> None:
    # OpenClaw skips requireMention in threads it auto-created, so with room events on
    # an untagged follow-up there would become a room event outside any listen-in room.
    for guild in (discord.get("guilds") or {}).values():
        for room in (guild.get("channels") or {}).values():
            if room.get("systemPrompt") != LISTEN_IN_SYSTEM_PROMPT:
                room["autoThread"] = False


def declare_image_input(config: dict) -> None:
    """Say the model reads images; OpenClaw drops every image sent to one that doesn't declare it."""
    for provider in config["models"]["providers"].values():
        for model in provider["models"]:
            model["input"] = ["text", "image"]


def build_openclaw_gateway_config(
    model: str,
    litellm_base_url: str,
    native_channels: dict[str, dict] | None = None,
    memory_enabled: bool = False,
    listen_in_allowed_tools: list[str] | None = None,
    slack_bot_access: dict | None = None,
    approval_mode: str = "auto",
) -> dict:
    """``native_channels`` maps a Platform key to its OpenClaw ``channels.<key>`` block.

    ``listen_in_allowed_tools`` limits the tools a listen-in turn may use; None allows them all.
    ``slack_bot_access`` is ``native_slack_bot_access`` for the Slack Connection; None answers no bots.
    """
    channels = native_channels or {}
    config = _openclaw_config_core(model, litellm_base_url, binding_channel=None, channels=channels)
    unmentioned = "room_event" if any(_listen_in_rooms(channels).values()) else "user_request"
    if unmentioned == "room_event":
        _stop_auto_threads_outside_listen_in(channels.get("discord") or {})
    config["messages"] = {"groupChat": {"unmentionedInbound": unmentioned}}
    config["plugins"]["entries"]["agentbarn-approvals"] = {
        "enabled": True,
        "hooks": {"allowConversationAccess": True},
        "config": {"modes": {MAIN_AGENT_ID: approval_mode}},
    }
    config["plugins"]["entries"]["hindsight-openclaw"] = {"enabled": memory_enabled}
    if memory_enabled:
        config["plugins"]["allow"].append("hindsight-openclaw")
        config["plugins"]["load"]["paths"].append(MEMORY_PLUGIN_PATH)
        config["plugins"]["entries"]["hindsight-openclaw"].update(
            {"config": openclaw_memory_settings(), "hooks": {"allowConversationAccess": True}}
        )
        # Hindsight would save every unmentioned message. It decides per session, so
        # mentions in these rooms aren't auto-saved either; recall stays on.
        if patterns := _no_memory_saving_patterns(_listen_in_rooms(channels)):
            config["plugins"]["entries"]["hindsight-openclaw"]["config"].update(
                statelessSessionPatterns=patterns, skipStatelessSessions=False
            )
    if channels:
        plugins = config["plugins"]
        plugins["allow"] += [*channels, "agentbarn-observer"]
        # start.sh installs non-bundled channel plugins from npm; OpenClaw only grants plugin
        # state to official installs, so they must not be loaded by path.
        plugins["load"]["paths"].append(_OBSERVER_PLUGIN_PATH)
        for key in channels:
            plugins["entries"][key] = {"enabled": True}
        plugins["entries"]["agentbarn-observer"] = {"enabled": True, "hooks": {"allowConversationAccess": True}}
    if "slack" in channels:
        _load_slack_access(config["plugins"], {MAIN_AGENT_ID: slack_bot_access or {"policy": "off", "allowed": []}})
    if unmentioned == "room_event":
        guard_config: dict = {"slackRooms": _listen_in_rooms(channels)["slack"]}
        if listen_in_allowed_tools is not None:
            guard_config["allowedTools"] = {MAIN_AGENT_ID: list(listen_in_allowed_tools)}
        _load_listen_in(config["plugins"], guard_config)
    return config


def _load_slack_access(plugins: dict, access: dict[str, dict]) -> None:
    if "agentbarn-slack-access" not in plugins["allow"]:
        plugins["allow"].append("agentbarn-slack-access")
    if _SLACK_ACCESS_PLUGIN_PATH not in plugins["load"]["paths"]:
        plugins["load"]["paths"].append(_SLACK_ACCESS_PLUGIN_PATH)
    plugins["entries"]["agentbarn-slack-access"] = {
        "enabled": True,
        "hooks": {"allowConversationAccess": True},
        "config": {"agents": access},
    }


def _slack_access_of(overlay: dict) -> dict | None:
    entry = overlay["plugins"]["entries"].get("agentbarn-slack-access")
    return copy.deepcopy(entry["config"]["agents"][MAIN_AGENT_ID]) if entry else None


def _load_listen_in(plugins: dict, guard_config: dict) -> None:
    if "agentbarn-listen-in" not in plugins["allow"]:
        plugins["allow"].append("agentbarn-listen-in")
    if _LISTEN_IN_PLUGIN_PATH not in plugins["load"]["paths"]:
        plugins["load"]["paths"].append(_LISTEN_IN_PLUGIN_PATH)
    plugins["entries"]["agentbarn-listen-in"] = {
        "enabled": True,
        "hooks": {"allowConversationAccess": True},
        "config": guard_config,
    }


@dataclass(frozen=True)
class OpenClawBot:
    id: UUID
    slot: int
    overlay: dict


def bot_workspace_dir(bot_id: UUID) -> str:
    return f"{OPENCLAW_STATE_DIR}/workspace-{bot_id}"


def _bot_provider(slot: int) -> str:
    return f"litellm-bot-{slot}"


def _bot_secret_ref(slot: int, name: str) -> dict:
    return {"source": "file", "provider": f"bot{slot}", "id": f"/{name}"}


def _without_enabled(channel: dict) -> dict:
    return {key: copy.deepcopy(value) for key, value in channel.items() if key != "enabled"}


def _bot_account(bot: OpenClawBot, platform: str) -> dict:
    account = _without_enabled(bot.overlay["channels"][platform])
    for key, name in _BOT_TOKEN_NAMES.get(platform, {}).items():
        account[key] = _bot_secret_ref(bot.slot, name)
    return account


def _bot_agent_entry(bot: OpenClawBot) -> dict:
    model_name = bot.overlay["agents"]["defaults"]["model"]["primary"].partition("/")[2]
    return {
        "workspace": bot_workspace_dir(bot.id),
        "agentDir": f"{OPENCLAW_STATE_DIR}/agents/{bot.id}/agent",
        "model": {"primary": f"{_bot_provider(bot.slot)}/{model_name}"},
    }


def _bot_model_provider(bot: OpenClawBot) -> dict:
    provider = bot.overlay["agents"]["defaults"]["model"]["primary"].partition("/")[0]
    own = bot.overlay["models"]["providers"][provider]
    return {
        "baseUrl": own["baseUrl"],
        "api": "openai-completions",
        "auth": "api-key",
        "apiKey": _bot_secret_ref(bot.slot, "LITELLM_API_KEY"),
        "models": copy.deepcopy(own["models"]),
    }


def _route(agent_id: str, platform: str, account_id: str | None = None) -> dict:
    match = {"channel": platform} if account_id is None else {"channel": platform, "accountId": account_id}
    return {"type": "route", "agentId": agent_id, "match": match}


def _platforms(first: Sequence[str], bots: Sequence[OpenClawBot]) -> list[str]:
    platforms = list(first)
    for bot in bots:
        platforms += [platform for platform in bot.overlay["channels"] if platform not in platforms]
    return platforms


def _multi_agent_channels(parent_channels: dict, bots: Sequence[OpenClawBot]) -> tuple[dict, list[dict]]:
    channels: dict = {}
    bindings: list[dict] = []
    for platform in _platforms(list(parent_channels), bots):
        bot_accounts = {str(bot.id): _bot_account(bot, platform) for bot in bots if platform in bot.overlay["channels"]}
        if not bot_accounts:
            channels[platform] = copy.deepcopy(parent_channels[platform])
            bindings.append(_route(MAIN_AGENT_ID, platform))
            continue
        channel: dict = {"enabled": True}
        accounts: dict = {}
        if platform in parent_channels:
            channel["defaultAccount"] = DEFAULT_ACCOUNT_ID
            accounts[DEFAULT_ACCOUNT_ID] = _without_enabled(parent_channels[platform])
            bindings.append(_route(MAIN_AGENT_ID, platform, DEFAULT_ACCOUNT_ID))
        channel["accounts"] = {**accounts, **bot_accounts}
        channels[platform] = channel
    for bot in bots:
        bindings += [_route(str(bot.id), platform, str(bot.id)) for platform in bot.overlay["channels"]]
    return channels, bindings


def multi_agent_gateway_config(parent: dict, bots: Sequence[OpenClawBot], parent_env_names: Sequence[str] = ()) -> dict:
    if not bots:
        return parent
    config = copy.deepcopy(parent)
    agents = config["agents"]
    agents["ownership"] = "explicit"
    agents["defaults"]["systemAgent"] = {"agentId": MAIN_AGENT_ID}
    agents["entries"] = {MAIN_AGENT_ID: {"workspace": OPENCLAW_WORKSPACE_DIR}}
    secret_providers: dict = {}
    for bot in bots:
        agents["entries"][str(bot.id)] = _bot_agent_entry(bot)
        config["models"]["providers"][_bot_provider(bot.slot)] = _bot_model_provider(bot)
        secret_providers[f"bot{bot.slot}"] = {"source": "file", "path": f"{BOT_KEY_DIR}/{bot.id}.json", "mode": "json"}
    config["secrets"] = {"providers": secret_providers}

    config["channels"], config["bindings"] = _multi_agent_channels(parent["channels"], bots)
    every_channel_set = [parent["channels"], *(bot.overlay["channels"] for bot in bots)]
    for bot in bots:
        unmentioned = bot.overlay["messages"]["groupChat"]["unmentionedInbound"]
        agents["entries"][str(bot.id)]["groupChat"] = {"unmentionedInbound": unmentioned}

    plugins = config["plugins"]
    if any(any(_listen_in_rooms(channels).values()) for channels in every_channel_set):
        guard_config: dict = {
            "slackRooms": _listen_in_rooms(parent["channels"])["slack"],
            "agentSlackRooms": {str(bot.id): _listen_in_rooms(bot.overlay["channels"])["slack"] for bot in bots},
        }
        # Only the Parent Agent can limit its listen-in tools; a Bot's listen-in turns use all of its tools.
        parent_guard = parent["plugins"]["entries"].get("agentbarn-listen-in", {}).get("config", {})
        if MAIN_AGENT_ID in parent_guard.get("allowedTools", {}):
            guard_config["allowedTools"] = {MAIN_AGENT_ID: parent_guard["allowedTools"][MAIN_AGENT_ID]}
        _load_listen_in(plugins, guard_config)
    overlays = [(MAIN_AGENT_ID, parent), *((str(bot.id), bot.overlay) for bot in bots)]
    if slack_access := {agent: access for agent, overlay in overlays if (access := _slack_access_of(overlay))}:
        _load_slack_access(plugins, slack_access)
    if config["channels"]:
        for key in [*config["channels"], "agentbarn-observer"]:
            if key not in plugins["allow"]:
                plugins["allow"].append(key)
        for key in config["channels"]:
            plugins["entries"].setdefault(key, {"enabled": True})
        plugins["entries"].setdefault(
            "agentbarn-observer", {"enabled": True, "hooks": {"allowConversationAccess": True}}
        )
        if _OBSERVER_PLUGIN_PATH not in plugins["load"]["paths"]:
            plugins["load"]["paths"].append(_OBSERVER_PLUGIN_PATH)
    plugins["allow"].append("agentbarn-bot-env")
    plugins["load"]["paths"].append(_BOT_ENV_PLUGIN_PATH)
    platforms = {
        MAIN_AGENT_ID: list(parent["channels"]),
        **{str(bot.id): list(bot.overlay["channels"]) for bot in bots},
    }
    plugins["entries"]["agentbarn-bot-env"] = {
        "enabled": True,
        "config": {"parentNames": sorted(parent_env_names), "platforms": platforms},
    }
    plugins["entries"]["agentbarn-approvals"]["config"]["modes"] = {
        agent: overlay["plugins"]["entries"]["agentbarn-approvals"]["config"]["modes"][MAIN_AGENT_ID]
        for agent, overlay in overlays
    }
    agent_ports = {str(bot.id): BOT_LIVE_BASE_PORT + bot.slot for bot in bots}
    plugins["entries"]["agentbarn-live"] = {"enabled": True, "config": {"agentPorts": agent_ports}}
    plugins["entries"]["agentbarn-approvals"]["config"]["agentPorts"] = agent_ports
    plugins["entries"]["agentbarn-approvals"]["config"]["stepPorts"] = {
        str(bot.id): BOT_TRIGGER_BASE_PORT + bot.slot for bot in bots
    }
    plugins["entries"]["active-memory"]["config"]["agents"] = [MAIN_AGENT_ID, *(str(bot.id) for bot in bots)]
    hindsight = plugins["entries"]["hindsight-openclaw"]
    if hindsight["enabled"]:
        hindsight["config"]["ignoreSessionPatterns"] = [f"agent:{bot.id}:**" for bot in bots]
    config["tools"]["agentToAgent"] = {"enabled": False}
    return config


def multi_agent_runtime_env(parent_env: Mapping[str, str], bots: Sequence[OpenClawBot]) -> dict[str, str]:
    if not bots:
        return {}
    env = {"RUNTIME_MODEL": MULTI_AGENT_RUNTIME_MODEL, "RUNTIME_SESSION_PREFIX": f"agent:{MAIN_AGENT_ID}:"}
    parent_platforms = [name for name in parent_env.get("AGENTBARN_NATIVE_CHANNELS", "").split(",") if name]
    if platforms := _platforms(parent_platforms, bots):
        env["AGENTBARN_NATIVE_CHANNELS"] = ",".join(platforms)
    return env


def native_slack_bot_access(settings: dict) -> dict:
    """Which Slack bots the Agent answers, for ``agentbarn-slack-access``."""
    policy = slack_bot_policy(settings)
    return {"policy": policy, "allowed": list(settings["allowed_bot_ids"]) if policy == "allowlist" else []}


def native_slack_channel(settings: dict, home_channel: ConversationLocation | None = None) -> dict:
    """Map a Slack Connection's policy onto OpenClaw's native Slack channel.

    Tokens stay in the Secret (``SLACK_BOT_TOKEN``/``SLACK_APP_TOKEN``), not the
    config file persisted on the PVC.
    """
    dm_policy = settings.get("dm_policy", "off")
    channel: dict = {
        "enabled": True,
        "mode": "socket",
        "requireMention": True,
        "replyToMode": "all",
        # Replies stream through Slack's native API as markdown_text, so Slack renders
        # tables; OpenClaw's plain send would convert them to fenced code.
        "streaming": {"mode": "partial"},
        "groupPolicy": settings.get("group_policy", "allowlist"),
        # start_only accepts unmentioned replies in threads the Agent already joined.
        "implicitMentions": {"threadParticipation": settings.get("thread_mention_policy") == "start_only"},
        "dmPolicy": {"off": "disabled"}.get(dm_policy, dm_policy),
        # OpenClaw drops inbound files over 20 MB by default, which rules out meeting
        # recordings (an hour of MP3 is ~60-90 MB). A ~50 MB recording was verified on the
        # 1 GiB pod; a file near 100 MB is still to be checked in staging.
        "mediaMaxMb": 100,
    }
    if channel["groupPolicy"] == "allowlist":
        channel["channels"] = {channel_id: {"enabled": True} for channel_id in settings.get("channel_ids") or []}
    if listen_in := settings.get("listen_in_channel_ids") or []:
        rooms = channel.setdefault("channels", {})
        allowed = set(rooms) if channel["groupPolicy"] == "allowlist" else set(listen_in)
        for channel_id in listen_in:
            if channel_id in allowed:
                rooms[channel_id] = {**rooms.get(channel_id, {}), **_LISTEN_IN_ROOM}
    if slack_bot_policy(settings) != "off":
        channel["allowBots"] = "mentions"
    if dm_policy == "open":
        channel["allowFrom"] = ["*"]
    elif dm_policy == "allowlist":
        channel["allowFrom"] = list(settings.get("dm_user_ids") or [])
    if home_channel is not None:
        # ponytail: a home thread is dropped; cron results post top-level in the home channel.
        channel["defaultTo"] = f"channel:{home_channel.id}"
    else:
        # OpenClaw shows an in-chat setup prompt when defaultTo is absent. Keep
        # intentionally-unconfigured Connections quiet without selecting a real
        # channel for originless proactive messages.
        channel["defaultTo"] = _NO_HOME_CHANNEL_TARGET
    return channel


def native_discord_channel(settings: dict) -> dict:
    """Map a Discord Connection's global gates onto OpenClaw's native Discord channel.

    Agent Barn's channel, user, and role allowlists are not guild-scoped, so they
    apply to every guild through OpenClaw's ``"*"`` guild entry.
    """
    allow_all = bool(settings.get("allow_all_users"))
    users = _setting_ids(settings, "allowed_user_ids")
    roles = _setting_ids(settings, "allowed_role_ids")
    channel_ids = _setting_ids(settings, "allowed_channel_ids")
    channel: dict = {"enabled": True, "groupPolicy": "allowlist"}
    guild: dict = {"requireMention": bool(settings.get("require_mention", True))}
    if not allow_all:
        if users:
            guild["users"] = users
        if roles:
            guild["roles"] = roles
    # Reply in a thread per message, as Hermes does. Threads inherit their parent
    # channel's entry, and "*" keeps an empty channel allowlist unrestricted.
    # ponytail: OpenClaw skips requireMention inside threads the bot created, and
    # has no switch to keep it; Hermes still requires the mention there. With
    # listen-in rooms the gateway config stops auto-threading the other channels.
    rooms: dict[str, dict] = {channel_id: {"enabled": True, "autoThread": True} for channel_id in channel_ids or ["*"]}
    for channel_id in _setting_ids(settings, "listen_in_channel_ids"):
        if not channel_ids or channel_id in channel_ids:
            rooms[channel_id] = {"enabled": True, "autoThread": True, **_LISTEN_IN_ROOM}
    guild["channels"] = rooms
    if allow_all or users or roles or channel_ids:
        channel["guilds"] = {"*": guild}
    else:
        channel["groupPolicy"] = "disabled"
    # Roles cannot be resolved without a guild, so DMs admit listed users only.
    if allow_all:
        channel.update(dmPolicy="open", allowFrom=["*"])
    elif users:
        channel.update(dmPolicy="allowlist", allowFrom=users)
    else:
        channel["dmPolicy"] = "disabled"
    if home_channel_id := settings.get("home_channel_id"):
        channel["defaultTo"] = f"channel:{home_channel_id}"
    else:
        channel["defaultTo"] = _NO_HOME_CHANNEL_TARGET
    return channel


def agentbarn_telegram_channel(runtime: AgentBarnTelegramRuntime) -> dict:
    """OpenClaw's bundled Telegram channel behind Agent Barn's shared bot.

    Every Bot API call goes to Agent Barn's proxy (``apiRoot``), and the
    updates Agent Barn forwards arrive on a private webhook. Linking already
    admitted each sender, so DMs are open; groups are not part of the product.
    """
    return {
        "enabled": True,
        "dmPolicy": "open",
        "allowFrom": ["*"],
        "groupPolicy": "disabled",
        "apiRoot": runtime.api_root,
        "webhookUrl": runtime.webhook_url,
        # Resolved from the Secret at startup, so the value never sits in openclaw.json.
        "webhookSecret": "${AGENTBARN_TELEGRAM_WEBHOOK_SECRET}",
        "webhookHost": "0.0.0.0",
        "webhookPort": RUNTIME_WEBHOOK_PORT,
        "webhookPath": RUNTIME_WEBHOOK_PATH,
        "defaultTo": _NO_HOME_CHANNEL_TARGET,
    }


def agentbarn_telegram_channel_env(runtime: AgentBarnTelegramRuntime) -> dict[str, str]:
    """Secret entries for ``agentbarn_telegram_channel``."""
    return {
        "TELEGRAM_BOT_TOKEN": runtime.api_token,
        "AGENTBARN_TELEGRAM_WEBHOOK_SECRET": runtime.webhook_secret,
    }


def native_telegram_channel(settings: dict) -> dict:
    """Map a Telegram Connection onto OpenClaw's bundled Telegram channel.

    ``groups`` is the group allowlist and ``groupPolicy: "open"`` admits any member
    of those groups. Groups require a mention, except listen-in groups; DMs never do.
    """
    channel: dict = {"enabled": True, "dmPolicy": "disabled", "groupPolicy": "disabled"}
    user_ids = _setting_ids(settings, "allowed_user_ids")
    dm_policy = settings.get("dm_policy", "off")
    if dm_policy == "open":
        channel.update(dmPolicy="open", allowFrom=["*"])
    elif dm_policy == "allowlist" and user_ids:
        # An empty allowlist drops every DM anyway and OpenClaw warns about it.
        channel.update(dmPolicy="allowlist", allowFrom=user_ids)
    open_groups = settings.get("group_policy", "allowlist") == "open"
    group_ids = ["*"] if open_groups else _setting_ids(settings, "allowed_chat_ids")
    if group_ids:
        groups: dict[str, dict] = {group_id: {"requireMention": True} for group_id in group_ids}
        for chat_id in _setting_ids(settings, "listen_in_chat_ids"):
            if open_groups or chat_id in group_ids:
                groups[chat_id] = dict(_LISTEN_IN_ROOM)
        channel["groupPolicy"] = "open"
        channel["groups"] = groups
    if home_channel_id := settings.get("home_channel_id"):
        channel["defaultTo"] = str(home_channel_id)
    else:
        channel["defaultTo"] = _NO_HOME_CHANNEL_TARGET
    return channel


def native_whatsapp_channel(settings: dict) -> dict:
    """Map a WhatsApp Connection onto the ``@openclaw/whatsapp`` channel (WhatsApp Web).

    Bot mode answers allowed senders on the linked number and ignores the owner's own
    messages. Self-chat mode answers only the owner's Message yourself chat: OpenClaw
    adds the linked number to an allowlist that is otherwise empty, so other DMs are
    dropped without a pairing reply. ``groups`` is the group allowlist; any member of
    an allowed group may talk to the Agent.
    """
    if settings.get("mode") == "self_chat":
        # The prefix marks the Agent's replies apart from the owner's own messages in
        # the shared chat. OpenClaw also puts it before inbound lines, in place of its
        # default "[openclaw]".
        return {
            "enabled": True,
            "selfChatMode": True,
            "dmPolicy": "allowlist",
            "allowFrom": [],
            "groupPolicy": "disabled",
            "responsePrefix": "🤖",
        }
    channel: dict = {"enabled": True, "selfChatMode": False, "dmPolicy": "disabled", "groupPolicy": "disabled"}
    numbers = [f"+{number}" for number in settings.get("allowed_numbers") or []]
    dm_policy = settings.get("dm_policy", "allowlist")
    if dm_policy == "open":
        channel.update(dmPolicy="open", allowFrom=["*"])
    elif dm_policy == "allowlist" and numbers:
        # An empty allowlist drops every DM anyway and OpenClaw warns about it.
        channel.update(dmPolicy="allowlist", allowFrom=numbers)
    group_policy = settings.get("group_policy", "off")
    group_ids = ["*"] if group_policy == "open" else list(settings.get("allowed_group_ids") or [])
    if group_policy != "off" and group_ids:
        require_mention = bool(settings.get("require_mention", True))
        channel.update(
            groupPolicy="open",
            groupAllowFrom=["*"],
            groups={group_id: {"requireMention": require_mention} for group_id in group_ids},
        )
    return channel


def runtime_teams_channel(settings: dict) -> dict:
    """Configure OpenClaw's runtime-owned Microsoft Teams webhook adapter.

    Credentials remain Kubernetes Secret values and are read from OpenClaw's
    documented ``MSTEAMS_*`` environment variables rather than being written to
    its persistent config.
    Agent Barn's public relay owns Connection policy enforcement.
    """
    channel = {
        "enabled": True,
        "webhook": {"port": 3978, "path": "/api/messages"},
        "dmPolicy": "open",
        "allowFrom": ["*"],
        "groupPolicy": "open",
        "groupAllowFrom": ["*"],
    }
    if home_channel_id := settings.get("home_channel_id"):
        channel["defaultTo"] = f"conversation:{home_channel_id}"
    else:
        channel["defaultTo"] = "conversation:__agentbarn_no_home_channel__"
    return channel


def native_channel_env(credentials_by_platform: dict[str, dict]) -> dict[str, str]:
    """Secret entries for native channel tokens and the observer."""
    env = {
        "AGENTBARN_NATIVE_CHANNELS": ",".join(credentials_by_platform),
    }
    if slack := credentials_by_platform.get("slack"):
        env["SLACK_BOT_TOKEN"] = slack["bot_token"]
        env["SLACK_APP_TOKEN"] = slack["app_token"]
    if discord := credentials_by_platform.get("discord"):
        env["DISCORD_BOT_TOKEN"] = discord["bot_token"]
    if telegram := credentials_by_platform.get("telegram"):
        env["TELEGRAM_BOT_TOKEN"] = telegram["bot_token"]
    if teams := credentials_by_platform.get("msteams"):
        env["MSTEAMS_APP_ID"] = teams["app_id"]
        env["MSTEAMS_APP_PASSWORD"] = teams["app_password"]
        env["MSTEAMS_TENANT_ID"] = teams["tenant_id"]
    return env


def build_config_map(
    agent_id: UUID,
    org_id: UUID,
    namespace: str,
    soul_md: str,
    identity_md: str,
    user_md: str,
    tools_md: str,
    agents_md: str,
    boot_md: str,
    bootstrap_md: str,
    heartbeat_md: str,
    openclaw_config_overlay: dict | None = None,
    aai_cli_config_toml: str | None = None,
    aai_cli_setup_sh: str | None = None,
    gog_setup_sh: str | None = None,
    gog_shim_sh: str | None = None,
    skills_json: str | None = None,
    memory_enabled: bool = False,
    artifacts_enabled: bool = False,
    chat_attachments: bool = False,
    bots_manifest: str | None = None,
    browser_enabled: bool = False,
) -> client.V1ConfigMap:
    data = {
        "SOUL.md": soul_md,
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
        + (MEMORY_TOOL_INSTRUCTIONS if memory_enabled else "")
        + (BROWSER_INSTRUCTIONS if browser_enabled else ""),
        "BOOT.md": boot_md,
        "BOOTSTRAP.md": bootstrap_md,
        "HEARTBEAT.md": heartbeat_md,
    }
    if openclaw_config_overlay is not None:
        data["openclaw-config-overlay.json"] = json.dumps(openclaw_config_overlay)
        data["init-openclaw.js"] = INIT_OPENCLAW_JS
        data["healthz-server.js"] = HEALTHZ_SERVER_JS
        data["start.sh"] = START_SH
        data["memory-gateway-ready.py"] = MEMORY_GATEWAY_READY_PY
        data["unfinished-tasks.py"] = UNFINISHED_TASKS_PY
        data["legacy-workspace-migration.sh"] = LEGACY_WORKSPACE_MIGRATION_SH
        data["openclaw-plugins.sh"] = OPENCLAW_PLUGINS_SH
        data["telemetry-push-index.js"] = TELEMETRY_PUSH_INDEX_JS
        data["telemetry-push-package.json"] = TELEMETRY_PUSH_PACKAGE_JSON
        data["telemetry-push-plugin.json"] = TELEMETRY_PUSH_PLUGIN_JSON
        data["agentbarn-observer-index.js"] = OBSERVER_INDEX_JS
        data["agentbarn-observer-package.json"] = OBSERVER_PACKAGE_JSON
        data["agentbarn-observer-plugin.json"] = OBSERVER_PLUGIN_JSON
        data["agentbarn-tasks-index.js"] = TASKS_PLUGIN_INDEX_JS
        data["agentbarn-tasks-package.json"] = TASKS_PLUGIN_PACKAGE_JSON
        data["agentbarn-tasks-plugin.json"] = TASKS_PLUGIN_JSON
        data["agentbarn-live-index.js"] = LIVE_PLUGIN_INDEX_JS
        data["agentbarn-live-package.json"] = LIVE_PLUGIN_PACKAGE_JSON
        data["agentbarn-live-plugin.json"] = LIVE_PLUGIN_JSON
        data["agentbarn-workflows-index.js"] = WORKFLOWS_PLUGIN_INDEX_JS
        data["agentbarn-workflows-package.json"] = WORKFLOWS_PLUGIN_PACKAGE_JSON
        data["agentbarn-workflows-plugin.json"] = WORKFLOWS_PLUGIN_JSON
        data["agentbarn-notices-index.js"] = NOTICES_PLUGIN_INDEX_JS
        data["agentbarn-notices-package.json"] = NOTICES_PLUGIN_PACKAGE_JSON
        data["agentbarn-notices-plugin.json"] = NOTICES_PLUGIN_JSON
        data["agentbarn-approvals-index.js"] = APPROVALS_PLUGIN_INDEX_JS
        data["agentbarn-approvals-package.json"] = APPROVALS_PLUGIN_PACKAGE_JSON
        data["agentbarn-approvals-plugin.json"] = APPROVALS_PLUGIN_JSON
        data["agentbarn-listen-in-index.js"] = LISTEN_IN_INDEX_JS
        data["agentbarn-listen-in-package.json"] = LISTEN_IN_PACKAGE_JSON
        data["agentbarn-listen-in-plugin.json"] = LISTEN_IN_PLUGIN_JSON
        data["agentbarn-slack-access-index.js"] = SLACK_ACCESS_INDEX_JS
        data["agentbarn-slack-access-package.json"] = SLACK_ACCESS_PACKAGE_JSON
        data["agentbarn-slack-access-plugin.json"] = SLACK_ACCESS_PLUGIN_JSON
        data["communications-runtime-adapter.py"] = COMMUNICATIONS_RUNTIME_ADAPTER_PY
        data["communications_live_events.py"] = COMMUNICATIONS_LIVE_EVENTS_PY
        data["agent-trigger-server.py"] = AGENT_TRIGGER_SERVER_PY
        data["retire-messaging.py"] = RETIRE_MESSAGING_PY
        data["file-sync.py"] = FILE_SYNC_PY
        data["file-sync-rules.json"] = json.dumps(rules_manifest(RUNTIME_OPENCLAW))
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
    if browser_enabled:
        # start.sh runs it in the background when present.
        data["browser-setup.sh"] = BROWSER_SETUP_SH
    if bots_manifest is not None:
        data["bots.json"] = bots_manifest
        data["bot-setup.py"] = BOT_SETUP_PY
        data["bot-run.py"] = BOT_RUN_PY
        data["agentbarn-bot-env-index.js"] = BOT_ENV_INDEX_JS
        data["agentbarn-bot-env-package.json"] = BOT_ENV_PACKAGE_JSON
        data["agentbarn-bot-env-plugin.json"] = BOT_ENV_PLUGIN_JSON
    return client.V1ConfigMap(
        metadata=client.V1ObjectMeta(
            name=_resource_name(agent_id),
            namespace=namespace,
            labels=_labels(agent_id, org_id),
        ),
        data=data,
    )


def build_secret_runtime(
    agent_id: UUID,
    org_id: UUID,
    namespace: str,
    *,
    runtime_api_key: str,
    litellm_api_key: str,
    litellm_base_url: str,
) -> client.V1Secret:
    return client.V1Secret(
        metadata=client.V1ObjectMeta(
            name=_resource_name(agent_id),
            namespace=namespace,
            labels=_labels(agent_id, org_id),
        ),
        string_data={
            "OPENCLAW_GATEWAY_TOKEN": runtime_api_key,
            "RUNTIME_API_KEY": runtime_api_key,
            "RUNTIME_API_URL": f"http://127.0.0.1:{OPENCLAW_GATEWAY_PORT}",
            "RUNTIME_MODEL": "openclaw/default",
            "RUNTIME_KIND": "openclaw",
            "AGENTBARN_LIVE_PORT": str(OPENCLAW_LIVE_PORT),
            "AGENT_TRIGGER_RECEIPT_PATH": "/home/node/.openclaw/agent-trigger-receipts.sqlite3",
            "LITELLM_API_KEY": litellm_api_key,
            "LITELLM_BASE_URL": litellm_base_url,
        },
    )


def build_deployment(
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

    The limit also sizes OpenClaw's heap: V8 sets its ceiling at about half the cgroup
    limit, so a bigger size gives Node more heap with no other change.
    """
    name = _resource_name(agent_id)
    labels = _labels(agent_id, org_id, runtime="openclaw")

    return client.V1Deployment(
        metadata=client.V1ObjectMeta(
            name=name,
            namespace=namespace,
            labels=labels,
        ),
        spec=client.V1DeploymentSpec(
            replicas=1,
            # replicas=1 backed by a ReadWriteOnce PVC: RollingUpdate's surge wants
            # a second pod, which doubles the agent's memory and then deadlocks
            # waiting for a volume the outgoing pod still holds.
            strategy=client.V1DeploymentStrategy(type="Recreate"),
            selector=client.V1LabelSelector(match_labels={"app": name}),
            template=client.V1PodTemplateSpec(
                metadata=client.V1ObjectMeta(labels=labels),
                spec=client.V1PodSpec(
                    hostname=name,
                    automount_service_account_token=False,
                    image_pull_secrets=(
                        [client.V1LocalObjectReference(name=image_pull_secret)] if image_pull_secret else None
                    ),
                    init_containers=[
                        client.V1Container(
                            name="fix-pvc-owner",
                            image=image,
                            command=["chown", "1000:1000", "/home/node/.openclaw"],
                            security_context=client.V1SecurityContext(
                                run_as_user=0,
                            ),
                            # Fixed, not the size: see INIT_CONTAINER_RESOURCES.
                            resources=INIT_CONTAINER_RESOURCES,
                            volume_mounts=[
                                client.V1VolumeMount(
                                    name="data",
                                    mount_path="/home/node/.openclaw",
                                ),
                            ],
                        ),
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
                                    mount_path="/home/node/.openclaw",
                                ),
                                *bot_mounts(bot_ids),
                            ],
                        )
                    ],
                    volumes=[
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
                        *bot_volumes(bot_ids),
                    ],
                ),
            ),
        ),
    )
