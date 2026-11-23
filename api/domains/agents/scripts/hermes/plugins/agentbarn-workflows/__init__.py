"""Let the Agent manage workflows for the person it is chatting with.

Registers an `agentbarn_workflow` tool that runs the in-pod `agentbarn-workflow` command, so the
command stays the one client of the workflow routes. The command needs the conversation the turn
belongs to: it asks Agent Barn for a chat grant for that conversation, which is issued only for a
Member who wrote there moments ago. Hermes binds an API-server turn's tools to its run id, so the
Communications adapter records which conversation each run belongs to and the tool looks it up.
"""

import asyncio
import json
import logging
import os
import re
import subprocess
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

_TOOL = "agentbarn_workflow"
_ACTIONS = ["list", "show", "create", "start", "runs", "run"]
_COMMAND_TIMEOUT_SECONDS = 150
_RUN_SESSIONS_DIR = os.environ.get("AGENTBARN_RUN_SESSIONS_DIR", "/tmp/agentbarn-run-sessions")
_RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,128}")
_CONVERSATION = "connection:"
_IDENTITY_NAMES = ("AGENT_ID", "INGEST_URL", "INGEST_API_KEY")
_NO_CONVERSATION = (
    "Workflows can only be managed for a person who asked in Agent Barn Web Chat or in Slack. "
    "Ask them to make the request there, or to use the Workflows page in the dashboard."
)
# A direct message that is only a Slack link code ("K7QM-3XPA", optionally after "link").
_LINK_CODE = re.compile(r"\s*(?:link\s+)?[A-HJ-NP-Z2-9]{4}-?[A-HJ-NP-Z2-9]{4}\s*", re.IGNORECASE)
_LINK_TIMEOUT_SECONDS = 60

_SCHEMA = {
    "name": _TOOL,
    "description": (
        "Manage Agent Barn workflows for the person you are chatting with, with their authority: `list` and "
        "`show` workflows, `create` one they confirmed, `start` a run as you with the inputs they gave, and follow "
        "runs with `runs` and `run`. You cannot approve, reject, request changes, cancel or re-run: give the "
        "person the run's `run_page_url` to decide there."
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
                "description": "For start: a UUID to reuse when retrying the same start, so the run starts once.",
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
            "run_id": {"type": "string", "description": "The run's id, for run."},
            "archived": {"type": "boolean", "description": "For list: archived workflows instead."},
            "waiting": {"type": "boolean", "description": "For runs: only runs waiting for a person's decision."},
            "status": {"type": "string", "enum": ["active", "settled"], "description": "For runs: a filter."},
            "page": {"type": "integer", "minimum": 1, "description": "For list and runs."},
        },
        "required": ["action"],
    },
}


def _identity() -> dict[str, str]:
    """This Agent's identity: a Bot's profile .env when the plugin runs in one, else the pod's."""
    try:
        lines = (Path(__file__).resolve().parents[2] / ".env").read_text(encoding="utf-8").splitlines()
    except (OSError, IndexError):
        lines = []
    values = {}
    for line in lines:
        name, separator, value = line.partition("=")
        if separator:
            values[name] = value[1:-1].replace('\\"', '"').replace("\\\\", "\\") if value.startswith('"') else value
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

    Option values are joined to their option (`--title=-v`) so a value starting with a dash is
    not read as another option.
    """
    action = args.get("action")
    if action == "list":
        argv = ["list"]
        if args.get("archived"):
            argv.append("--archived")
        if isinstance(args.get("page"), int):
            argv.append(f"--page={args['page']}")
        return argv, ""
    if action == "show":
        if not args.get("workflow_id"):
            return "show needs a workflow_id."
        return ["show", str(args["workflow_id"])], ""
    if action == "create":
        if not isinstance(args.get("workflow"), dict):
            return "create needs the workflow: a name and its steps."
        return ["create"], json.dumps(args["workflow"])
    if action == "start":
        if not args.get("workflow_id"):
            return "start needs a workflow_id."
        argv = ["start", str(args["workflow_id"])]
        for option in ("version_id", "title", "request_id"):
            if args.get(option):
                argv.append(f"--{option.replace('_', '-')}={args[option]}")
        inputs = args.get("inputs") or {}
        if not isinstance(inputs, dict):
            return "inputs must be an object of input key to value."
        return argv, json.dumps(inputs)
    if action == "runs":
        argv = ["runs"]
        if args.get("workflow_id"):
            argv.append(f"--workflow-id={args['workflow_id']}")
        if args.get("waiting"):
            argv.append("--waiting")
        if args.get("status") in {"active", "settled"}:
            argv.append(f"--status={args['status']}")
        if isinstance(args.get("page"), int):
            argv.append(f"--page={args['page']}")
        return argv, ""
    if action == "run":
        if not args.get("run_id"):
            return "run needs a run_id."
        return ["run", str(args["run_id"])], ""
    return "action must be one of: " + ", ".join(_ACTIONS) + "."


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
    except (OSError, subprocess.TimeoutExpired):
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


def _link_and_reply(adapter, loop, chat_id: str, ts: str, thread: str | None) -> None:
    """Link the sender of a link code, then tell them in the same conversation how it went."""
    argv = ["link-slack", f"--channel={chat_id}", f"--ts={ts}", *([f"--thread-ts={thread}"] if thread else [])]
    ok, output = _run(argv, "", {}, timeout=_LINK_TIMEOUT_SECONDS)
    try:
        reply = json.loads(output).get("message") if ok else None
    except (ValueError, AttributeError):
        reply = None
    reply = reply or "Agent Barn could not link your Slack account just now. Try again shortly."
    try:
        send = adapter.send(chat_id=chat_id, content=reply, metadata={"thread_id": thread} if thread else None)
        asyncio.run_coroutine_threadsafe(send, loop).result(timeout=_LINK_TIMEOUT_SECONDS)
    except Exception:
        logger.exception("agentbarn-workflows could not answer a Slack link code")


def _on_pre_gateway_dispatch(event=None, gateway=None, **_):
    """A Slack direct message that is only a link code links its sender and never reaches the model."""
    source = getattr(event, "source", None)
    platform = getattr(getattr(source, "platform", None), "value", None)
    if platform != "slack" or getattr(source, "chat_type", None) != "dm":
        return None
    text = getattr(event, "text", None)
    ts = getattr(event, "message_id", None)
    chat_id = getattr(source, "chat_id", None)
    if not isinstance(text, str) or not _LINK_CODE.fullmatch(text) or not ts or not chat_id:
        return None
    adapter = (getattr(gateway, "adapters", None) or {}).get(getattr(source, "platform", None))
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if adapter is None or loop is None:
        return None
    thread = getattr(source, "thread_id", None)
    threading.Thread(
        target=_link_and_reply,
        args=(adapter, loop, str(chat_id), str(ts), str(thread) if thread else None),
        daemon=True,
    ).start()
    return {"action": "skip", "reason": "agentbarn slack link code"}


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
    ctx.register_hook("pre_gateway_dispatch", _on_pre_gateway_dispatch)
