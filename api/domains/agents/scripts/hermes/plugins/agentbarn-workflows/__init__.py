"""Let the Agent manage workflows for the person it is chatting with.

Registers an `agentbarn_workflow` tool that runs the in-pod `agentbarn-workflow` command, so the
command stays the one client of the workflow routes. The command needs the conversation the turn
belongs to: it asks Agent Barn for a chat grant for that conversation, which is issued only for a
Member who wrote there moments ago. Hermes binds an API-server turn's tools to its run id, so the
Communications adapter records which conversation each run belongs to and the tool looks it up.

In Slack its `link` action has Agent Barn send the person the turn answers a link to link their Slack
account. With native Slack it also adds `/agentbarn link`, which does the same for the Slack user who
typed it, in apps whose manifest still declares the command; the reply goes to that person only.
"""

import asyncio
import contextvars
import json
import logging
import os
import re
import subprocess
from functools import wraps
from pathlib import Path

logger = logging.getLogger(__name__)

_TOOL = "agentbarn_workflow"
_ACTIONS = ["list", "show", "create", "start", "proposal", "confirm", "runs", "run", "decide", "link"]
_COMMAND_TIMEOUT_SECONDS = 150
_NO_ANSWER = (
    "Agent Barn workflows did not answer in time, so whether this happened is unknown. Check before trying again."
)
_RUN_SESSIONS_DIR = os.environ.get("AGENTBARN_RUN_SESSIONS_DIR", "/tmp/agentbarn-run-sessions")
_RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,128}")
_CONVERSATION = "connection:"
_IDENTITY_NAMES = ("AGENT_ID", "INGEST_URL", "INGEST_API_KEY")
_NO_CONVERSATION = (
    "Workflows can only be managed for a person who asked in Agent Barn Web Chat or in Slack. "
    "Ask them to make the request there, or to use the Workflows page in the dashboard."
)
_COMMAND = "agentbarn"
_COMMAND_DESCRIPTION = "Link your Slack account to Agent Barn"
_SLACK_USER = re.compile(r"[UW][A-Z0-9]{1,63}")
_LINK_TIMEOUT_SECONDS = 60
_COMMAND_HELP = "Type `/agentbarn link` to link your Slack account to Agent Barn, so its Agents here can act for you."
_SLACK_ONLY = "`/agentbarn` works in Slack."
_LINK_FAILED = "Agent Barn could not link your Slack account just now. Try again shortly."
# Who sent the event being dispatched. Hermes calls a plugin command with its arguments only, in the
# same dispatch that ran pre_gateway_dispatch with the event, so the hook leaves the sender here.
_slack_sender: contextvars.ContextVar[str | None] = contextvars.ContextVar("agentbarn_slack_sender", default=None)

_SCHEMA = {
    "name": _TOOL,
    "description": (
        "Manage Agent Barn workflows for the person you are chatting with, with their authority: `list` and "
        "`show` workflows, `create` a workflow and `start` a run as you, and follow runs with `runs` and `run`. "
        "`create` and `start` only propose: Agent Barn shows the proposal in the conversation, and nothing happens "
        "until the person confirms it themselves, on its card in Web Chat or by replying `confirm` in Slack, which "
        "`confirm` passes on; `proposal` shows what became of one. In Slack, when the person replies to a run "
        "waiting at an Approval step with approve, reject or changes, `decide` passes that on. Agent Barn reads "
        "their replies itself. You cannot confirm or decide on your own, cancel or re-run: otherwise give the "
        "person the proposal's `page_url` or the run's `run_page_url`. In Slack, when the person asks you to link "
        "their Slack account to Agent Barn, `link` has Agent Barn send them a link in their direct messages with "
        "you; tell them what it answers."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": _ACTIONS},
            "workflow_id": {
                "type": "string",
                "description": "The workflow's id, for show and start (or a runs filter).",
            },
            "version_id": {
                "type": "string",
                "description": "For start: the version you showed the person (its `version.id`). Defaults to the latest.",
            },
            "title": {"type": "string", "description": "For start: a short title for this run."},
            "request_id": {
                "type": "string",
                "description": "For create and start: only when trying again one whose answer was lost, the request id that answer gave. Leave it out otherwise.",
            },
            "inputs": {
                "type": "object",
                "description": "For start: each input key from show, with the value the person gave.",
            },
            "workflow": {
                "type": "object",
                "description": (
                    "For create: {name, description?, steps: [{goal, type?: 'agent'|'approval', allowed_decisions?: "
                    "['approve','request_changes','reject']}], inputs?: [{description, type?: "
                    "'text'|'number'|'boolean'|'file', required?}]}. An Approval step's goal is what the person "
                    "deciding should check, and it must follow an Agent step."
                ),
            },
            "proposal_id": {"type": "string", "description": "The proposal's id, for proposal and confirm."},
            "run_id": {"type": "string", "description": "The run's id, for run and decide."},
            "decision": {
                "type": "string",
                "enum": ["approve", "changes", "reject"],
                "description": "For decide: what the person's own reply says.",
            },
            "archived": {"type": "boolean", "description": "For list: archived workflows instead."},
            "waiting": {"type": "boolean", "description": "For runs: only runs waiting for a person's decision."},
            "status": {"type": "string", "enum": ["active", "settled"], "description": "For runs: a filter."},
            "page": {"type": "integer", "minimum": 1, "description": "For list and runs."},
        },
        "required": ["action"],
    },
}


def _profile_env() -> dict[str, str]:
    """A Bot's profile .env when the plugin runs in one; empty for the pod's own gateway."""
    try:
        lines = (Path(__file__).resolve().parents[2] / ".env").read_text(encoding="utf-8").splitlines()
    except (OSError, IndexError):
        lines = []
    values = {}
    for line in lines:
        name, separator, value = line.partition("=")
        if separator:
            values[name] = value[1:-1].replace('\\"', '"').replace("\\\\", "\\") if value.startswith('"') else value
    return values


def _identity() -> dict[str, str]:
    """This Agent's identity: a Bot's profile .env when the plugin runs in one, else the pod's."""
    values = _profile_env()
    source = values if values.get("AGENT_ID") else os.environ
    return {name: source[name] for name in _IDENTITY_NAMES if source.get(name)}


def _session_env(name: str) -> str:
    try:
        from gateway.session_context import get_session_env  # ty: ignore[unresolved-import]
    except ImportError:
        return os.environ.get(name, "")
    return get_session_env(name, "")


def _conversation() -> dict[str, str]:
    """How the workflow command names the conversation this turn answers; empty when it has none.

    A Slack turn names the Slack channel, thread and person, which Agent Barn checks with Slack.
    A Web Chat turn names its runtime session key.
    """
    if _session_env("HERMES_SESSION_PLATFORM") == "slack":
        channel, user = _session_env("HERMES_SESSION_CHAT_ID"), _session_env("HERMES_SESSION_USER_ID")
        if not (channel and user):
            return {}
        thread = _session_env("HERMES_SESSION_THREAD_ID")
        return {
            "AGENTBARN_SLACK_CHANNEL": channel,
            "AGENTBARN_SLACK_USER": user,
            **({"AGENTBARN_SLACK_THREAD_TS": thread} if thread else {}),
        }
    run_id = _session_env("HERMES_SESSION_KEY")
    if _RUN_ID.fullmatch(run_id or ""):
        try:
            recorded = (Path(_RUN_SESSIONS_DIR) / run_id).read_text(encoding="utf-8").strip()
        except OSError:
            recorded = ""
        if _CONVERSATION in recorded:
            return {"AGENTBARN_SESSION_KEY": recorded}
    # A turn the adapter did not start, or one that has not been compacted, may name it directly.
    for name in ("HERMES_SESSION_KEY", "HERMES_SESSION_CHAT_ID", "HERMES_SESSION_ID"):
        value = _session_env(name)
        if _CONVERSATION in value:
            return {"AGENTBARN_SESSION_KEY": value}
    return {}


def _argv(args: dict) -> tuple[list[str], str] | str:
    """The command line and standard input for one tool call, or what is missing from it.

    Option values are joined to their option (`--title=-v`), and ids follow `--`, so a value
    starting with a dash is never read as an option.
    """
    action = args.get("action")
    if action == "list":
        argv = ["list"]
        if args.get("archived"):
            argv.append("--archived")
        if _page(args.get("page")):
            argv.append(f"--page={args['page']}")
        return argv, ""
    if action == "show":
        if not args.get("workflow_id"):
            return "show needs a workflow_id."
        return ["show", "--", str(args["workflow_id"])], ""
    if action == "create":
        if not isinstance(args.get("workflow"), dict):
            return "create needs the workflow: a name and its steps."
        argv = ["create"]
        if args.get("request_id"):
            argv.append(f"--request-id={args['request_id']}")
        return argv, json.dumps(args["workflow"])
    if action == "start":
        if not args.get("workflow_id"):
            return "start needs a workflow_id."
        argv = ["start"]
        for option in ("version_id", "title", "request_id"):
            if args.get(option):
                argv.append(f"--{option.replace('_', '-')}={args[option]}")
        inputs = args.get("inputs") or {}
        if not isinstance(inputs, dict):
            return "inputs must be an object of input key to value."
        return [*argv, "--", str(args["workflow_id"])], json.dumps(inputs)
    if action in ("proposal", "confirm"):
        if not args.get("proposal_id"):
            return f"{action} needs a proposal_id."
        return [action, "--", str(args["proposal_id"])], ""
    if action == "runs":
        argv = ["runs"]
        if args.get("workflow_id"):
            argv.append(f"--workflow-id={args['workflow_id']}")
        if args.get("waiting"):
            argv.append("--waiting")
        if args.get("status") in {"active", "settled"}:
            argv.append(f"--status={args['status']}")
        if _page(args.get("page")):
            argv.append(f"--page={args['page']}")
        return argv, ""
    if action == "run":
        if not args.get("run_id"):
            return "run needs a run_id."
        return ["run", "--", str(args["run_id"])], ""
    if action == "decide":
        if not args.get("run_id") or args.get("decision") not in ("approve", "changes", "reject"):
            return "decide needs a run_id and a decision: approve, changes or reject."
        return ["decide", f"--decision={args['decision']}", "--", str(args["run_id"])], ""
    if action == "link":
        # The command names the person and conversation from the turn, never from the model.
        return ["link-slack"], ""
    return "action must be one of: " + ", ".join(_ACTIONS) + "."


def _page(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _run(
    argv: list[str], stdin: str, conversation: dict[str, str], timeout: float = _COMMAND_TIMEOUT_SECONDS
) -> tuple[bool, str]:
    try:
        completed = subprocess.run(
            [os.environ.get("AGENTBARN_WORKFLOW_COMMAND") or "/usr/local/bin/agentbarn-workflow", *argv],
            input=stdin,
            capture_output=True,
            text=True,
            timeout=timeout,
            env={
                **{
                    name: value
                    for name, value in os.environ.items()
                    if name not in _IDENTITY_NAMES
                    and not name.startswith(("AGENTBARN_SLACK_", "AGENTBARN_SESSION_KEY"))
                },
                **_identity(),
                **conversation,
            },
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, _NO_ANSWER
    except OSError:
        return False, "Agent Barn workflows are unavailable right now, so nothing was confirmed."
    if completed.returncode != 0:
        return False, completed.stderr.strip() or "The workflow command failed, so nothing was confirmed."
    return True, completed.stdout.strip()


def _handle_tool(args: dict, **_) -> str:
    built = _argv(args if isinstance(args, dict) else {})
    if isinstance(built, str):
        return json.dumps({"error": built})
    conversation = _conversation()
    if not conversation:
        return json.dumps({"error": _NO_CONVERSATION})
    argv, stdin = built
    ok, output = _run(argv, stdin, conversation)
    if not ok:
        return json.dumps({"error": output})
    try:
        return json.dumps(json.loads(output))
    except ValueError:
        return json.dumps({"result": output})


def _on_pre_gateway_dispatch(event=None, **_):
    """Remember who sent a Slack event, for `/agentbarn` later in the same dispatch; never changes it."""
    source = getattr(event, "source", None)
    platform = getattr(getattr(source, "platform", None), "value", None)
    user = getattr(source, "user_id", None)
    _slack_sender.set(str(user).upper() if platform == "slack" and user else None)


async def _agentbarn_command(raw_args: str = "") -> str:
    """`/agentbarn link`: Agent Barn sends the Slack user who typed it a link, in their own direct messages."""
    user = _slack_sender.get()
    if not user or not _SLACK_USER.fullmatch(user):
        return _SLACK_ONLY
    if (raw_args or "").split() != ["link"]:
        return _COMMAND_HELP
    ok, output = await asyncio.to_thread(_run, ["link-slack", f"--user={user}"], "", {}, _LINK_TIMEOUT_SECONDS)
    try:
        reply = json.loads(output).get("message") if ok else None
    except (ValueError, AttributeError):
        reply = None
    return reply if isinstance(reply, str) and reply else _LINK_FAILED


def _keep_the_command_among_slacks_slashes() -> None:
    """Put `/agentbarn` right after `/hermes` in the slash commands Hermes registers with Slack.

    Hermes registers at most 50 and fills them with its own commands before any plugin's, so a
    plugin command would never reach Slack. The adapter reads `slack_native_slashes` when it
    connects, after plugins load. A private Hermes API: check it whenever the Hermes image changes.
    """
    try:
        from hermes_cli import commands  # ty: ignore[unresolved-import]
    except ImportError:
        return
    original = commands.slack_native_slashes
    if getattr(original, "agentbarn", False):
        return
    limit = getattr(commands, "_SLACK_MAX_SLASH_COMMANDS", 50)

    @wraps(original)
    def slack_native_slashes():
        entries = [entry for entry in original() if entry[0] != _COMMAND]
        return [*entries[:1], (_COMMAND, _COMMAND_DESCRIPTION, "link"), *entries[1:]][:limit]

    slack_native_slashes.agentbarn = True  # ty: ignore[unresolved-attribute]
    commands.slack_native_slashes = slack_native_slashes


def register(ctx):
    identity = _identity()
    if not (identity.get("AGENT_ID") and identity.get("INGEST_URL") and identity.get("INGEST_API_KEY")):
        return
    ctx.register_tool(
        name=_TOOL,
        toolset="agentbarn",
        schema=_SCHEMA,
        handler=_handle_tool,
        description=_SCHEMA["description"],
        emoji="🔁",
    )
    # Only a gateway that runs the Slack app itself gets Slack's slash commands.
    if os.environ.get("SLACK_APP_TOKEN") or _profile_env().get("SLACK_APP_TOKEN"):
        ctx.register_hook("pre_gateway_dispatch", _on_pre_gateway_dispatch)
        ctx.register_command(_COMMAND, _agentbarn_command, description=_COMMAND_DESCRIPTION, args_hint="link")
        _keep_the_command_among_slacks_slashes()
