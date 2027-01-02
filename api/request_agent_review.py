"""Ask the Agent Barn PR Reviewer to review a pull request.

Run by .github/workflows/agent-review.yml with the runner's Python, so it uses only the
standard library. It exits 0 once the Agent has accepted the job and never waits for the
review, which arrives later as comments on the pull request.
"""

import json
import os
import sys
import urllib.error
import urllib.request

CONTRACT_VERSION = "1"
TIMEOUT_SECONDS = 60
REQUIRED_VARIABLES = (
    "AGENT_BARN_WEBHOOK_URL",
    "AGENT_BARN_WEBHOOK_SECRET",
    "REPOSITORY",
    "PR_NUMBER",
    "HEAD_SHA",
)
PROMPT = (
    "Review pull request {url} at commit {commit}. If its title or branch names a Jira ticket, check it against "
    "that ticket's acceptance criteria; otherwise check it against the pull request description. Follow the review "
    "protocol in the repository's AGENTS.md. Read your earlier comments on the pull request first and do not repeat "
    "them. Post your findings as comments on the pull request. The repository is public: say whether each "
    "acceptance criterion is met, but do not quote or describe the ticket. Do not approve, close or merge the pull "
    "request."
)


def build_request(env: dict[str, str]) -> urllib.request.Request:
    repository, number, commit = env["REPOSITORY"], env["PR_NUMBER"], env["HEAD_SHA"]
    url = f"https://github.com/{repository}/pull/{number}"
    payload = {
        "event_id": f"{repository}#{number}@{commit}",
        "prompt": PROMPT.format(url=url, commit=commit),
    }
    headers = {
        "Authorization": f"Bearer {env['AGENT_BARN_WEBHOOK_SECRET']}",
        "Content-Type": "application/json",
        "X-AgentBarn-Webhook-Version": CONTRACT_VERSION,
    }
    return urllib.request.Request(
        env["AGENT_BARN_WEBHOOK_URL"], data=json.dumps(payload).encode(), headers=headers, method="POST"
    )


def report_invocation(raw: bytes) -> int:
    try:
        invocation = json.loads(raw)
    except ValueError:
        invocation = None
    if not isinstance(invocation, dict) or not {"status", "invocation_id"} <= invocation.keys():
        print(f"Agent review not confirmed: unexpected answer from Agent Barn: {raw.decode(errors='replace')[:500]}")
        return 1
    status, invocation_id = invocation["status"], invocation["invocation_id"]
    earlier = " (already requested for this commit)" if invocation.get("duplicate") else ""
    if status == "SUBMITTED":
        print(f"Agent review requested{earlier}: the Agent accepted invocation {invocation_id}.")
        return 0
    print(
        f"Agent review not started{earlier}: invocation {invocation_id} is {status}. See the error in the webhook's "
        "invocation history in Agent Barn and retry it there. Re-running this job does not retry it."
    )
    return 1


def main() -> int:
    env = dict(os.environ)
    missing = [name for name in REQUIRED_VARIABLES if not env.get(name)]
    if missing:
        print(f"Agent review not requested: {', '.join(missing)} not set.")
        return 1
    try:
        with urllib.request.urlopen(build_request(env), timeout=TIMEOUT_SECONDS) as response:
            return report_invocation(response.read())
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")[:500]
        print(f"Agent review not requested: Agent Barn answered {error.code}: {detail}")
    except OSError as error:
        print(f"Agent review not requested: {error}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
