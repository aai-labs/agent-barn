"""Leftover report: the Kubernetes objects of Agents that no longer exist, reported, never removed.

`main()` is one pass: the `agent-leftover-report` job (`api/jobs_app.py`) runs it daily and logs
one summary line. Nothing here deletes. See docs/features/agents.md#leftover-report.

An Agent's objects are named `agent-<id>`. Deployments, Services and volumes are listed; a
ConfigMap or Secret is only read by that name, for an Agent the report already suspects, so the
job needs no right to list them. Objects already being deleted are counted apart. Each Agent with
objects gets one verdict:

- its row is live: kept;
- a deleted Bot whose Parent Agent is running: kept, as its material stays until that stop;
- an object, or the proof that the Agent is gone, too new to judge: kept for a later pass;
- a deleted row, or no row but an `agent.deleted` event: a leftover;
- no row and no event: no proof either way, reported apart and never to be removed.

A database or cluster error fails the pass; leftovers and objects without proof do not.
"""

import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID

from kubernetes.client import V1ObjectMeta

from api.core.config import Config
from api.domains.agents.builders.restore_point import COMPONENT_LABEL as RESTORE_POINT_COMPONENT
from api.domains.agents.builders.restore_point import COMPONENT_LABEL_KEY
from api.domains.agents.models import Agent, AgentStatus
from api.domains.agents.repository import AgentRepository
from api.infrastructure.kubernetes.client import KubernetesClient

logger = logging.getLogger(__name__)

# A start creates its objects before it records the Agent RUNNING; an object younger than this
# may belong to a start still under way.
OBJECT_MIN_AGE = timedelta(minutes=30)
# A delete removes the objects before it records the row, but some outlive that write for a while:
# a start running beside the delete removes what it made only once its save finds the row
# deleted. Proof younger than this may belong to such a delete.
PROOF_MIN_AGE = timedelta(minutes=15)
# How far back a deleted Agent's ConfigMap and Secret are looked for when nothing listed points at
# it. A daily pass sees each deletion seven times. Deleted Bots are looked at however old: their
# ConfigMap and Secret are their only objects, so nothing listed ever points at them.
DELETED_LOOKBACK = timedelta(days=7)
# The most Agent ids each list of the summary line carries.
MAX_LOGGED_IDS = 50

_NAME = re.compile(r"agent-([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")


class ObjectKind(StrEnum):
    DEPLOYMENT = "deployment"
    SERVICE = "service"
    VOLUME = "volume"
    CONFIG_MAP = "config_map"
    SECRET = "secret"


class Verdict(StrEnum):
    LIVE = "live"
    BOT_OF_RUNNING_PARENT = "bot_of_running_parent"
    TOO_NEW = "too_new"
    LEFTOVER = "leftover"
    NO_PROOF = "no_proof"


class LeftoverReportCluster(Protocol):
    """The cluster reads the report makes, and nothing that could change the cluster."""

    def list_deployments(self, namespace: str) -> list[Any]: ...

    def list_services(self, namespace: str) -> list[Any]: ...

    def list_pvcs(self, namespace: str) -> list[Any]: ...

    def get_config_map_metadata(self, name: str, namespace: str) -> V1ObjectMeta | None: ...

    def get_secret_metadata(self, name: str, namespace: str) -> V1ObjectMeta | None: ...


@dataclass(frozen=True)
class AgentObjects:
    """What one Agent has in the cluster: each kind, with when it was created (None unknown)."""

    agent_id: UUID
    created: dict[ObjectKind, datetime | None]

    @property
    def newest(self) -> datetime | None:
        """When the newest object was created; None when any one's time is unknown."""
        times = list(self.created.values())
        return None if any(t is None for t in times) else max(t for t in times if t is not None)


@dataclass(frozen=True)
class LeftoverReport:
    verdicts: dict[UUID, Verdict] = field(default_factory=dict)
    objects: dict[UUID, AgentObjects] = field(default_factory=dict)
    # Objects of Agents that already carry a deletion time, by kind: the cluster is removing them.
    being_deleted: Counter[ObjectKind] = field(default_factory=Counter)

    def ids(self, verdict: Verdict) -> list[UUID]:
        return sorted(agent_id for agent_id, found in self.verdicts.items() if found == verdict)

    def leftover_kinds(self) -> Counter[ObjectKind]:
        return Counter(kind for agent_id in self.ids(Verdict.LEFTOVER) for kind in self.objects[agent_id].created)

    def summary(self) -> str:
        counts = Counter(self.verdicts.values())
        kinds = self.leftover_kinds()
        leftover, no_proof = self.ids(Verdict.LEFTOVER), self.ids(Verdict.NO_PROOF)
        return (
            f"Leftover report (read only): {len(self.verdicts)} agents with objects; "
            + ", ".join(f"{verdict.value}={counts[verdict]}" for verdict in Verdict)
            + "; leftover objects: "
            + ", ".join(f"{kind.value}={kinds[kind]}" for kind in ObjectKind)
            + "; objects being deleted: "
            + ", ".join(f"{kind.value}={self.being_deleted[kind]}" for kind in ObjectKind)
            + f"; leftover agents: {_logged(leftover)}; agents without proof: {_logged(no_proof)}"
        )


def _logged(ids: list[UUID]) -> str:
    shown = ", ".join(str(agent_id) for agent_id in ids[:MAX_LOGGED_IDS])
    more = len(ids) - MAX_LOGGED_IDS
    return f"[{shown}{f', and {more} more' if more > 0 else ''}]"


def agent_id_of(name: str | None, labels: dict[str, str] | None) -> UUID | None:
    """The Agent a listed object belongs to: named `agent-<id>` with the same `app` label, which
    every Agent object carries whatever labels it was created with. A restore point's object
    never counts, whatever its name."""
    labels = labels or {}
    if labels.get(COMPONENT_LABEL_KEY) == RESTORE_POINT_COMPONENT or labels.get("app") != name:
        return None
    match = _NAME.fullmatch(name or "")
    return UUID(match.group(1)) if match else None


def classify(
    objects: AgentObjects,
    row: Agent | None,
    parent: Agent | None,
    deletion_event_at: datetime | None,
    now: datetime,
) -> Verdict:
    """The verdict for one Agent's objects. `row` is the Agent's row, deleted or not, `parent` its
    Parent Agent's row when it is a Bot, and `deletion_event_at` when `agent.deleted` was first
    recorded for it."""
    if row is not None and row.deleted_at is None:
        return Verdict.LIVE
    newest = objects.newest
    if newest is None or now - newest < OBJECT_MIN_AGE:
        return Verdict.TOO_NEW
    if row is not None:
        if (
            row.parent_agent_id is not None
            and parent is not None
            and parent.deleted_at is None
            and parent.status == AgentStatus.RUNNING
        ):
            return Verdict.BOT_OF_RUNNING_PARENT
        proof = row.deleted_at
    else:
        proof = deletion_event_at
        if proof is None:
            return Verdict.NO_PROOF
    assert proof is not None
    return Verdict.TOO_NEW if now - proof < PROOF_MIN_AGE else Verdict.LEFTOVER


@dataclass
class LeftoverReportService:
    repository: AgentRepository
    k8s: LeftoverReportCluster
    namespace: str

    def run(self, now: datetime | None = None) -> LeftoverReport:
        now = now or datetime.now(UTC)
        report = LeftoverReport()
        created: dict[UUID, dict[ObjectKind, datetime | None]] = defaultdict(dict)

        def found(agent_id: UUID, kind: ObjectKind, metadata: V1ObjectMeta) -> None:
            if metadata.deletion_timestamp is not None:
                report.being_deleted[kind] += 1
            else:
                created[agent_id][kind] = metadata.creation_timestamp

        for kind, listed in (
            (ObjectKind.DEPLOYMENT, self.k8s.list_deployments(self.namespace)),
            (ObjectKind.SERVICE, self.k8s.list_services(self.namespace)),
            (ObjectKind.VOLUME, self.k8s.list_pvcs(self.namespace)),
        ):
            for item in listed:
                agent_id = agent_id_of(item.metadata.name, item.metadata.labels)
                if agent_id is not None:
                    found(agent_id, kind, item.metadata)

        rows = {row.id: row for row in self.repository.find_including_deleted(set(created))}
        rows.update({row.id: row for row in self.repository.find_deleted_since(now - DELETED_LOOKBACK)})
        rows.update({row.id: row for row in self.repository.find_all_deleted_bots()})
        suspects = {agent_id for agent_id in created if not _live(rows.get(agent_id))}
        suspects |= {agent_id for agent_id, row in rows.items() if row.deleted_at is not None}
        for agent_id in sorted(suspects):
            name = f"agent-{agent_id}"
            for kind, read in (
                (ObjectKind.CONFIG_MAP, self.k8s.get_config_map_metadata),
                (ObjectKind.SECRET, self.k8s.get_secret_metadata),
            ):
                metadata = read(name, self.namespace)
                if metadata is not None:
                    found(agent_id, kind, metadata)

        parent_ids = {row.parent_agent_id for row in rows.values() if row.parent_agent_id is not None}
        missing_parents = parent_ids - set(rows)
        rows.update({row.id: row for row in self.repository.find_including_deleted(missing_parents)})
        deletion_events = self.repository.deletion_events([agent_id for agent_id in created if agent_id not in rows])

        for agent_id, kinds in created.items():
            objects = AgentObjects(agent_id, kinds)
            row = rows.get(agent_id)
            parent = rows.get(row.parent_agent_id) if row is not None and row.parent_agent_id else None
            report.objects[agent_id] = objects
            report.verdicts[agent_id] = classify(objects, row, parent, deletion_events.get(agent_id), now)
        return report


def _live(row: Agent | None) -> bool:
    return row is not None and row.deleted_at is None


def main() -> None:
    """One pass of the `agent-leftover-report` job (`api/jobs_app.py`)."""
    logging.basicConfig(level=logging.INFO)
    from api.core.utils import create_injector

    injector = create_injector()
    service = LeftoverReportService(
        injector.get(AgentRepository), injector.get(KubernetesClient), injector.get(Config).k8s_namespace
    )
    logger.info(service.run().summary())
