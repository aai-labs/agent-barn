"""Sequentially rebuild running Agent workloads for an operator maintenance task.

Run this inside the target ``agentbarn-api`` pod. The command is dry-run by
default and deliberately uses the Agent lifecycle service, so each rebuild
creates a fresh runtime Secret and ingest key. Without ``--agent-id`` it rebuilds
every running Agent; with one or more, only those. A requested Agent that is not
running (or not a Parent Agent: a Bot is rebuilt with its Parent) stops the
command before anything is rebuilt.

Example::

    python -m api.scripts.rebuild_running_agents --namespace agent-farm-staging --apply
    python -m api.scripts.rebuild_running_agents --namespace agent-farm \\
        --agent-id 019f612e-95f9-7149-b5ec-7ace3a9e1463 --agent-id 019fb34d-387a-755d-bf60-731ed9fd7643
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from uuid import UUID

from api.core.config import get_config
from api.core.utils import create_injector
from api.domains.agents.service import AgentService


def run(*, namespace: str, apply: bool, agent_ids: Sequence[UUID] | None = None) -> int:
    config = get_config()
    if namespace != config.k8s_namespace:
        raise ValueError(
            f"Requested namespace {namespace!r} does not match this API deployment's "
            f"K8S_NAMESPACE {config.k8s_namespace!r}"
        )

    service = create_injector().get(AgentService)
    if agent_ids:
        # Check every requested Agent before rebuilding any, so a typo never leaves a partial run.
        running, _ = service.rebuild_running_agents_for_maintenance(apply=False, agent_ids=agent_ids)
        missing = [agent_id for agent_id in dict.fromkeys(agent_ids) if agent_id not in {a.id for a in running}]
        if missing:
            for agent_id in missing:
                print(f"NOT RUNNING: {agent_id} is not a running Parent Agent")
            print("Nothing rebuilt.")
            return 1
    agents, failures = service.rebuild_running_agents_for_maintenance(apply=apply, agent_ids=agent_ids or None)
    action = "Would rebuild" if not apply else "Rebuilt"
    for agent in agents:
        print(f"{action}: {agent.name} ({agent.id})")
    if not apply:
        print(f"Dry run complete: {len(agents)} running Agent(s) would be rebuilt.")
        return 0
    for agent, error in failures:
        print(f"FAILED: {agent.name} ({agent.id}): {error}")
    print(f"Maintenance complete: {len(agents)} rebuilt, {len(failures)} failed.")
    return 1 if failures else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--apply", action="store_true", help="Perform rebuilds; omit for a dry run.")
    parser.add_argument(
        "--agent-id",
        dest="agent_ids",
        action="append",
        type=UUID,
        metavar="UUID",
        help="Rebuild only this running Agent. Repeat for several; omit to rebuild every running Agent.",
    )
    args = parser.parse_args(argv)
    return run(namespace=args.namespace, apply=args.apply, agent_ids=args.agent_ids)


if __name__ == "__main__":
    raise SystemExit(main())
