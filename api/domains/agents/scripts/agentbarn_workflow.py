"""Manage the Organization's workflows for the Member this Agent is chatting with, for both runtimes.

Every call first asks Agent Barn for a chat grant for the conversation the Agent is in
(AGENTBARN_SESSION_KEY, set by the runtime plugin), so it acts with that Member's authority.
A conversation with no recent message from a Member can do nothing here.
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, cast
from urllib.parse import quote, urlencode, urlsplit

GRANT_HEADER = "X-Agentbarn-Chat-Grant"
UNCONFIRMED = "Agent Barn workflows are unavailable right now, so nothing was confirmed. Try again shortly."
PROPOSAL_UNCONFIRMED = (
    "Agent Barn did not confirm whether it took the proposal (request id {request_id}). To try again, repeat the "
    "same command with this request id, so it is proposed only once."
)
# The runtimes stop this command after 150 seconds; every request together stays well inside that.
TIME_BUDGET_SECONDS = 120
REQUEST_TIMEOUT_SECONDS = 40
_DEADLINE = time.monotonic() + TIME_BUDGET_SECONDS
# Request ids of proposals are derived in this namespace, so the same request always gets the same id.
START_NAMESPACE = uuid.UUID("6f3f1c1e-8a52-4d0b-9a57-3a1f0f4f2b6e")
NOT_CONFIGURED = "Agent Barn workflows are not configured for this Agent. Restart this Agent."
NO_CONVERSATION = (
    "Workflows can only be managed for a person who asked in Agent Barn Web Chat or in Slack. "
    "Ask them to make the request there, or to use the Workflows page in the dashboard."
)
LINK_SLACK_ONLY = (
    "A Slack account can be linked only in Slack: ask the person to ask an Agent of the Organization there."
)
STEP_TYPES = ("agent", "approval")
DECISIONS = ("approve", "request_changes", "reject")
INPUT_TYPES = ("text", "number", "boolean", "file")
NAME_LIMIT = 200
JSON_LIMIT = 200_000


class Refused(Exception):
    """A request this command will not send, with the reason to report."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


def refusal(error: urllib.error.HTTPError) -> str:
    """The service's own explanation where it gives one; a plain message otherwise."""
    try:
        detail = json.loads(error.read(65536)).get("detail")
    except (OSError, ValueError, AttributeError):
        detail = None
    if error.code == 422 and isinstance(detail, list):
        messages = [
            f"{'.'.join(str(part) for part in item.get('loc', [])[1:])}: {item.get('msg')}".lstrip(": ")
            for item in detail
            if isinstance(item, dict) and isinstance(item.get("msg"), str)
        ]
        if messages:
            return "The request was refused: " + "; ".join(messages)
    if error.code in {400, 403, 404, 409, 422} and isinstance(detail, str):
        return detail
    return {
        401: "This Agent's credential was refused. Restart this Agent.",
        404: "Not found. List the workflows or runs to find their ids.",
    }.get(error.code, UNCONFIRMED)


def fetch(request: urllib.request.Request):
    """(True, the JSON response) or (False, the message to report instead)."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        remaining = _DEADLINE - time.monotonic()
        if remaining <= 1:
            return False, UNCONFIRMED
        with opener.open(request, timeout=min(REQUEST_TIMEOUT_SECONDS, remaining)) as response:
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ValueError("Response too large")
            return True, json.loads(raw) if raw else None
    except urllib.error.HTTPError as error:
        return False, refusal(error)
    except (OSError, ValueError):
        return False, UNCONFIRMED


def start_request_id(message_id: str, workflow_id: str, version_id: str, inputs: dict) -> str:
    """The same id for the same run proposed in answer to the same message, so a retry proposes it once.

    The title is left out: a retry that words it differently is still the same run."""
    request = json.dumps([message_id, workflow_id, version_id, inputs], sort_keys=True, default=str)
    return str(uuid.uuid5(START_NAMESPACE, request))


def create_request_id(message_id: str, draft: dict) -> str:
    """The same id for the same workflow proposed in answer to the same message.

    Step ids are left out: the command makes new ones each time."""
    steps = [{name: value for name, value in step.items() if name != "id"} for step in draft.get("steps", [])]
    request = json.dumps([message_id, "create", {**draft, "steps": steps}], sort_keys=True, default=str)
    return str(uuid.uuid5(START_NAMESPACE, request))


def read_json(what: str):
    raw = sys.stdin.read(JSON_LIMIT + 1)
    if len(raw) > JSON_LIMIT:
        raise Refused(f"The {what} is too large.")
    if not raw.strip():
        return None
    try:
        return json.loads(raw)
    except ValueError:
        raise Refused(f"Provide the {what} as JSON on standard input.") from None


def _short(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _key(text: str, taken: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:48] or "input"
    if not base[0].isalpha():
        base = "input_" + base
    key, number = base, 2
    while key in taken:
        key, number = f"{base}_{number}", number + 1
    taken.add(key)
    return key


def draft_from(plan: Any) -> dict:
    """A workflow draft from a short plan, filling in what the editor fills in for a person.

    Steps need only their `goal` (for an Approval step: what the person should check); names,
    ids and input keys are derived when left out.
    """
    if not isinstance(plan, dict):
        raise Refused("The workflow must be a JSON object with a name and steps.")
    name = plan.get("name")
    steps = plan.get("steps")
    if not isinstance(name, str) or not name.strip():
        raise Refused("The workflow needs a name.")
    if not isinstance(steps, list) or not steps:
        raise Refused("The workflow needs at least one step.")
    draft_steps = []
    for number, given in enumerate(steps, start=1):
        if not isinstance(given, (str, dict)):
            raise Refused(f"Step {number} must be an object with a goal.")
        step: dict[str, Any] = {"goal": given} if isinstance(given, str) else cast("dict[str, Any]", given)
        goal = step.get("goal") or step.get("instructions")
        if not isinstance(goal, str) or not goal.strip():
            raise Refused(f"Step {number} needs a goal.")
        kind = step.get("type", "agent")
        if kind not in STEP_TYPES:
            raise Refused(f"Step {number}: type must be one of {', '.join(STEP_TYPES)}.")
        item = {
            "id": str(uuid.uuid4()),
            "name": _short(
                step_name if isinstance(step_name := step.get("name"), str) and step_name.strip() else goal, NAME_LIMIT
            ),
            "goal": goal.strip(),
        }
        if kind == "approval":
            item["type"] = "approval"
            decisions = step.get("allowed_decisions")
            if decisions is not None:
                if not isinstance(decisions, list) or any(value not in DECISIONS for value in decisions):
                    raise Refused(f"Step {number}: allowed_decisions may hold {', '.join(DECISIONS)}.")
                item["allowed_decisions"] = decisions
        draft_steps.append(item)
    taken: set[str] = set()
    inputs = []
    for number, field in enumerate(plan.get("inputs") or [], start=1):
        if isinstance(field, str):
            field = {"description": field}
        if not isinstance(field, dict):
            raise Refused(f"Input {number} must be an object with a description.")
        description = field.get("description") or field.get("label")
        if not isinstance(description, str) or not description.strip():
            raise Refused(f"Input {number} needs a description.")
        kind = field.get("type", "text")
        if kind not in INPUT_TYPES:
            raise Refused(f"Input {number}: type must be one of {', '.join(INPUT_TYPES)}.")
        label = _short(field.get("label") or description, NAME_LIMIT)
        key = field.get("key")
        if isinstance(key, str) and key:
            taken.add(key)
        else:
            key = _key(label, taken)
        inputs.append(
            {
                "key": key,
                "label": label,
                "description": description.strip(),
                "type": kind,
                "required": field.get("required", True) is not False,
            }
        )
    draft = {"name": name.strip(), "steps": draft_steps, "inputs": inputs}
    if isinstance(plan.get("description"), str):
        draft["description"] = plan["description"].strip()
    return draft


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Manage workflows for the Member you are chatting with: list, show, propose a new workflow "
        "or a run (nothing happens until they confirm it), follow runs, and pass on what they replied in Slack."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="List the Organization's workflows.")
    listing.add_argument("--archived", action="store_true", help="List archived workflows instead.")
    listing.add_argument("--page", type=int, default=1)
    show = commands.add_parser("show", help="Show a workflow's latest version: its steps and inputs.")
    show.add_argument("workflow_id")
    create = commands.add_parser(
        "create",
        help="Propose a new workflow for the Member, saved once they confirm it; JSON on standard input: "
        '{"name", "description"?, "steps": [{"goal", "type"?: "agent"|"approval", "allowed_decisions"?}], '
        '"inputs"?: [{"description", "type"?, "required"?}]}.',
    )
    create.add_argument(
        "--request-id",
        help="Only to try again a proposal whose answer was lost, with the request id that answer gave.",
    )
    start = commands.add_parser(
        "start",
        help="Propose a run as this Agent, started once the Member confirms it; the inputs as a JSON object on "
        "standard input (or none).",
    )
    start.add_argument("workflow_id")
    start.add_argument("--version-id", help="The version you showed the Member. Defaults to the latest.")
    start.add_argument("--title", help="A short title for this run.")
    start.add_argument(
        "--request-id",
        help="Only to try again a proposal whose answer was lost, with the request id that answer gave; by default "
        "the id comes from the message being answered, so repeating a proposal never makes it twice.",
    )
    proposal = commands.add_parser("proposal", help="Show a proposal: whether it is confirmed, and what it made.")
    proposal.add_argument("proposal_id")
    confirm = commands.add_parser(
        "confirm",
        help="Slack only: pass on the person's `confirm` reply to a proposal. Agent Barn reads their reply from "
        "Slack and confirms only if it says so.",
    )
    confirm.add_argument("proposal_id")
    runs = commands.add_parser("runs", help="List this Agent's runs, newest first.")
    runs.add_argument("--workflow-id")
    runs.add_argument("--waiting", action="store_true", help="Only runs waiting for a person's decision.")
    runs.add_argument("--status", choices=("active", "settled"))
    runs.add_argument("--page", type=int, default=1)
    run = commands.add_parser("run", help="Show one run: its state, steps, result and run page link.")
    run.add_argument("run_id")
    decide = commands.add_parser(
        "decide",
        help="Pass on the decision the person just replied in Slack at a run's waiting Approval step. "
        "Agent Barn reads their reply from Slack and takes the decision only if it says so.",
    )
    decide.add_argument("run_id")
    decide.add_argument("--decision", required=True, choices=("approve", "changes", "reject"))
    link = commands.add_parser(
        "link-slack",
        help="Slack only: Agent Barn sends the person who asked in this conversation a link to link their account.",
    )
    link.add_argument("--user", help="After `/agentbarn link`: the Slack user who typed the command.")
    args = parser.parse_args()

    agent_id = os.environ.get("AGENT_ID", "")
    base = os.environ.get("INGEST_URL", "").rstrip("/")
    key = os.environ.get("INGEST_API_KEY", "")
    session_key = os.environ.get("AGENTBARN_SESSION_KEY", "")
    # A Slack turn names its conversation and person instead of a session key.
    slack = {
        name: value
        for name, value in (
            ("channel_id", os.environ.get("AGENTBARN_SLACK_CHANNEL", "")),
            ("user_id", os.environ.get("AGENTBARN_SLACK_USER", "")),
            ("thread_ts", os.environ.get("AGENTBARN_SLACK_THREAD_TS", "")),
        )
        if value
    }
    parts = urlsplit(base)
    if (
        not agent_id
        or not key
        or parts.scheme not in {"http", "https"}
        or not parts.netloc
        or parts.username
        or parts.query
        or parts.fragment
    ):
        return fail(NOT_CONFIGURED)
    agent_url = f"{base}/agents/{quote(agent_id, safe='')}"
    auth = {"Authorization": "Bearer " + key}

    def request(target: str, method: str, payload=None, grant: str | None = None) -> urllib.request.Request:
        headers = {**auth, "Content-Type": "application/json"}
        if grant:
            headers[GRANT_HEADER] = grant
        data = None if payload is None else json.dumps(payload).encode()
        return urllib.request.Request(target, data=data, headers=headers, method=method)

    if args.command == "link-slack":
        # Agent Barn sends the link to that Slack user itself, so naming someone else only reaches them.
        if args.user:
            ok, reply = fetch(request(f"{agent_url}/slack-links/requests", "POST", {"user_id": args.user}))
        elif slack.get("channel_id") and slack.get("user_id"):
            # Asked in a Slack turn: Agent Barn checks with Slack that this person asked here.
            ok, reply = fetch(request(f"{agent_url}/slack-links/asks", "POST", slack))
        else:
            return fail(LINK_SLACK_ONLY)
        if not ok:
            return fail(reply)
        print(json.dumps(reply))
        return 0

    if slack.get("channel_id") and slack.get("user_id"):
        conversation = {"slack": slack}
    elif session_key:
        conversation = {"session_key": session_key}
    else:
        return fail(NO_CONVERSATION)
    ok, granted = fetch(request(f"{agent_url}/chat-grants", "POST", conversation))
    if not ok:
        return fail(f"{granted.rstrip('.')}. {NO_CONVERSATION}" if granted != UNCONFIRMED else granted)
    grant = granted.get("grant") if isinstance(granted, dict) else None
    message_id = granted.get("message_id") if isinstance(granted, dict) else None
    if not isinstance(grant, str):
        return fail(UNCONFIRMED)

    def call(path: str, method: str = "GET", payload=None, query: dict | None = None):
        target = f"{agent_url}{path}"
        filters = {name: value for name, value in (query or {}).items() if value not in (None, False)}
        if filters:
            target += "?" + urlencode(
                {name: str(value).lower() if value is True else value for name, value in filters.items()}
            )
        return fetch(request(target, method, payload, grant))

    def done(result) -> int:
        ok, answer = result
        if not ok:
            return fail(answer)
        print(json.dumps(answer))
        return 0

    def proposed(result, request_id: str) -> int:
        ok, answer = result
        # The proposal may have been saved before the answer was lost; never invite a blind retry.
        if not ok and answer == UNCONFIRMED:
            return fail(PROPOSAL_UNCONFIRMED.format(request_id=request_id))
        return done(result)

    if args.command == "list":
        return done(call("/workflows", query={"archived": args.archived, "page": args.page}))
    if args.command == "show":
        return done(call(f"/workflows/{quote(args.workflow_id, safe='')}"))
    if args.command == "create":
        try:
            draft = draft_from(read_json("workflow"))
        except Refused as error:
            return fail(str(error))
        request_id = args.request_id
        if not request_id:
            if not isinstance(message_id, str):
                return fail(UNCONFIRMED)
            request_id = create_request_id(message_id, draft)
        return proposed(call("/workflows", "POST", {"draft": draft, "client_request_id": request_id}), request_id)
    if args.command == "start":
        try:
            inputs = {} if sys.stdin.isatty() else read_json("inputs")
        except Refused as error:
            return fail(str(error))
        if inputs is None:
            inputs = {}
        if not isinstance(inputs, dict):
            return fail("Provide the inputs as a JSON object of input key to value.")
        version_id = args.version_id
        if not version_id:
            ok, workflow = call(f"/workflows/{quote(args.workflow_id, safe='')}")
            if not ok:
                return fail(workflow)
            version_id = (workflow.get("version") or {}).get("id") if isinstance(workflow, dict) else None
            if not isinstance(version_id, str):
                return fail(UNCONFIRMED)
        request_id = args.request_id
        if not request_id:
            if not isinstance(message_id, str):
                return fail(UNCONFIRMED)
            request_id = start_request_id(message_id, args.workflow_id, version_id, inputs)
        payload = {
            "workflow_id": args.workflow_id,
            "version_id": version_id,
            "client_request_id": request_id,
            "inputs": inputs,
        }
        if args.title:
            payload["title"] = args.title
        return proposed(call("/workflow-runs", "POST", payload), request_id)
    if args.command == "proposal":
        return done(call(f"/workflow-proposals/{quote(args.proposal_id, safe='')}"))
    if args.command == "confirm":
        return done(call(f"/workflow-proposals/{quote(args.proposal_id, safe='')}/confirmation", "POST"))
    if args.command == "runs":
        query = {
            "workflow_id": args.workflow_id,
            "awaiting_decision": args.waiting,
            "status": args.status,
            "page": args.page,
        }
        return done(call("/workflow-runs", query=query))
    if args.command == "run":
        return done(call(f"/workflow-runs/{quote(args.run_id, safe='')}"))
    if args.command == "decide":
        decision = "request_changes" if args.decision == "changes" else args.decision
        return done(call(f"/workflow-runs/{quote(args.run_id, safe='')}/decision", "POST", {"decision": decision}))
    return fail("Unknown command.")


if __name__ == "__main__":
    raise SystemExit(main())
