"""Let the Agent manage workflows for the person it is chatting with.

Registers an `agentbarn_workflow` tool that runs the in-pod `agentbarn-workflow` command, so the
command stays the one client of the workflow routes. The command needs the conversation the turn
belongs to: it asks Agent Barn for a chat grant for that conversation, which is issued only for a
Member who wrote there moments ago. Hermes binds an API-server turn's tools to its run id, so the
Communications adapter records which conversation each run belongs to and the tool looks it up.
"""

import json
import os
import re
import subprocess
from pathlib import Path

_TOOL = "agentbarn_workflow"
_ACTIONS = ["list", "show", "create", "start", "runs", "run"]
_COMMAND_TIMEOUT_SECONDS = 150
_RUN_SESSIONS_DIR = os.environ.get("AGENTBARN_RUN_SESSIONS_DIR", "/tmp/agentbarn-run-sessions")
_RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,128}")
_CONVERSATION = "connection:"
_IDENTITY_NAMES = ("AGENT_ID", "INGEST_URL", "INGEST_API_KEY")
_NO_CONVERSATION = (
    "Workflows can only be managed for a person who asked in Agent Barn Web Chat. "
    "Ask them to make the request there, or to use the Workflows page in the dashboard."
)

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


def _conversation() -> str:
    """The runtime session key of the conversation this turn answers, or "" when it has none."""
    run_id = _session_env("HERMES_SESSION_KEY")
    if _RUN_ID.fullmatch(run_id or ""):
        try:
            recorded = (Path(_RUN_SESSIONS_DIR) / run_id).read_text(encoding="utf-8").strip()
        except OSError:
            recorded = ""
        if _CONVERSATION in recorded:
            return recorded
    # A turn the adapter did not start, or one that has not been compacted, may name it directly.
    for name in ("HERMES_SESSION_KEY", "HERMES_SESSION_CHAT_ID", "HERMES_SESSION_ID"):
        value = _session_env(name)
        if _CONVERSATION in value:
            return value
    return ""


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


def _run(argv: list[str], stdin: str, conversation: str) -> tuple[bool, str]:
    try:
        completed = subprocess.run(
            [os.environ.get("AGENTBARN_WORKFLOW_COMMAND") or "/usr/local/bin/agentbarn-workflow", *argv],
            input=stdin,
            capture_output=True,
            text=True,
            timeout=_COMMAND_TIMEOUT_SECONDS,
            env={
                **{name: value for name, value in os.environ.items() if name not in _IDENTITY_NAMES},
                **_identity(),
                "AGENTBARN_SESSION_KEY": conversation,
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
