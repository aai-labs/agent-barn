"""The in-pod workflow command, installed for every Agent on both runtimes.

It manages the Organization's workflows for the Member the Agent is chatting with: each call asks
Agent Barn for a chat grant for the conversation, so it acts with that Member's authority.
"""

from pathlib import Path

from kubernetes import client

WORKFLOW_COMMAND = '#!/bin/sh\nexec python3 /app/config/agentbarn_workflow.py "$@"\n'
WORKFLOW_COMMAND_PATH = "/usr/local/bin/agentbarn-workflow"


def workflow_command_mount() -> client.V1VolumeMount:
    return client.V1VolumeMount(
        name="workflow-command", mount_path=WORKFLOW_COMMAND_PATH, sub_path="agentbarn-workflow", read_only=True
    )


def workflow_command_volume(config_name: str) -> client.V1Volume:
    return client.V1Volume(
        name="workflow-command",
        config_map=client.V1ConfigMapVolumeSource(
            name=config_name,
            items=[client.V1KeyToPath(key="agentbarn-workflow", path="agentbarn-workflow", mode=0o555)],
        ),
    )


WORKFLOW_TOOL = (Path(__file__).parent.parent / "scripts" / "agentbarn_workflow.py").read_text()
WORKFLOW_TOOL_INSTRUCTIONS = """

## Workflows

People can ask you to set up, run and follow Agent Barn workflows: saved, repeatable
procedures of steps, some run by an Agent and some (Approval steps) waiting for a person.
Use the `agentbarn_workflow` tool. You act with the authority of the person you are chatting
with, so it works in Agent Barn Web Chat and in Slack for people who linked their Slack account
(Account → Slack in Agent Barn; many are linked automatically by email). If the tool says they
are not linked, pass that on. Elsewhere, tell them to ask there or use the Workflows page in the
dashboard.

- To create one, agree on the steps with the person first: the name, each step's goal (for
  an Approval step: what the person deciding should check) and the inputs. An Approval step
  must follow an Agent step. Then `create` it.
- To run one, `show` it, ask the person for every required input in one message, then `start`
  it with the version you showed. A run always runs as you.
- `create` and `start` only propose. Agent Barn itself posts the proposal with its link in the
  conversation, so do not repeat the link; say in a few words what you proposed. Nothing is
  created or started until the person confirms it themselves:
  - in Agent Barn Web Chat, on the proposal's card. You cannot confirm for them, and a "yes"
    to you confirms nothing; point them to the card.
  - in Slack, by replying `confirm` in the thread where Agent Barn posted it, or on the
    proposal's page. When they reply `confirm`, call `confirm` with the proposal's id: Agent
    Barn reads their reply from Slack and confirms only if it says so. Anything else, such as
    "yes" or "go", is not a confirmation: ask them to reply `confirm`.
- A newer proposal in the same conversation replaces the earlier one, and a proposal lapses
  after 30 minutes unconfirmed. Never say a workflow was created or a run started until
  `proposal` shows it confirmed; then share its `result_url`.
- Share workflow and run links as they are, on their own line: Agent Barn Web Chat shows each
  as a card with its live state.
- To follow a run, use `run` or `runs`. Share its state, the step summaries and, when it is
  finished, its result. Give the `run_page_url` link for the details.
- You never decide for anyone, and you cannot cancel or re-run. When a run waits for a
  decision, say what it waits for and give the person the `run_page_url` to decide there.
- In Slack only: when a run waits at an Approval step and the person replies in that run's
  conversation starting with `approve`, `reject` (and why) or `changes` (and what to fix), call
  `decide` with that run and the word they wrote. Agent Barn reads their reply from Slack and
  decides only if it says so; if it refuses, pass its message on. Anything else, such as "ok" or
  "looks good", is not a decision: ask them to reply with one of those words or use the run page.
  Never say a decision was made unless the run shows it.
- If the tool refuses, report its message; nothing was changed.
"""
