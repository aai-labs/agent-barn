"""Leftover report: the Kubernetes objects of Agents that no longer exist, reported, and removed
only when the cleanup is switched on.

`main()` is one pass: the `agent-leftover-report` job (`api/jobs_app.py`) runs it daily, logs one
summary line and keeps the result for the environment health page, which judges what it lists
itself through `LeftoverFinder`. With `AGENT_LEFTOVER_CLEANUP_ENABLED`, `LeftoverCleanup` then
removes the objects of up to `MAX_CLEANED_AGENTS` leftover Agents. See
docs/features/agents.md#leftover-report.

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

The cleanup removes only `leftover` Agents' objects. For each, under its lifecycle lock, it
reads the row and the deletion event again and judges once more, and deletes each object only
while it is still the one the pass found (its uid). Any database or cluster error stops it.
"""

import logging
import re
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID

from injector import inject, singleton
from kubernetes.client import V1ObjectMeta

from api.core.config import Config
from api.domains.agents.builders.restore_point import COMPONENT_LABEL as RESTORE_POINT_COMPONENT
from api.domains.agents.builders.restore_point import COMPONENT_LABEL_KEY
from api.domains.agents.leftover_repository import AgentLeftoverReportRepository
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
# The most leftover Agents one pass of the cleanup removes objects of.
MAX_CLEANED_AGENTS = 10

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
    # Each object's uid, so a delete can be refused for an object made again since.
    uids: dict[ObjectKind, str | None] = field(default_factory=dict)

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

    def stored(self, removed: Mapping[UUID, Collection[ObjectKind]] | None = None) -> list[dict[str, Any]]:
        """What a pass keeps: every Agent it judged anything but live, and the kinds it found, less
        those the cleanup `removed`. An Agent with nothing left is left out."""
        removed = removed or {}
        stored = []
        for agent_id, verdict in sorted(self.verdicts.items()):
            kinds = [kind for kind in self.objects[agent_id].created if kind not in removed.get(agent_id, ())]
            if verdict != Verdict.LIVE and kinds:
                stored.append({"agent_id": str(agent_id), "verdict": verdict.value, "kinds": [k.value for k in kinds]})
        return stored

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


Created = dict[UUID, dict[ObjectKind, datetime | None]]
Uids = dict[UUID, dict[ObjectKind, str | None]]


def record(
    created: Created,
    being_deleted: Counter[ObjectKind],
    agent_id: UUID,
    kind: ObjectKind,
    metadata: V1ObjectMeta,
    uids: Uids | None = None,
) -> None:
    """Add one of an Agent's objects to `created`, and its uid to `uids`, or to `being_deleted`
    when the cluster is already removing it."""
    if metadata.deletion_timestamp is not None:
        being_deleted[kind] += 1
        return
    created[agent_id][kind] = metadata.creation_timestamp
    if uids is not None:
        uids.setdefault(agent_id, {})[kind] = metadata.uid


def collect(
    created: Created,
    being_deleted: Counter[ObjectKind],
    kind: ObjectKind,
    items: Iterable[Any],
    uids: Uids | None = None,
) -> None:
    """Record the Agent objects among listed `items`."""
    for item in items:
        agent_id = agent_id_of(item.metadata.name, item.metadata.labels)
        if agent_id is not None:
            record(created, being_deleted, agent_id, kind, item.metadata, uids)


def judge(
    repository: AgentRepository, created: Created, now: datetime, rows: dict[UUID, Agent] | None = None
) -> dict[UUID, Verdict]:
    """The verdict for each Agent in `created`. `rows`, when given, already holds the row of every
    Agent in `created` that has one; else they are read here. The Parent Agents' rows and the
    deletion events are always read here."""
    rows = dict(rows) if rows is not None else {row.id: row for row in repository.find_including_deleted(set(created))}
    parent_ids = {row.parent_agent_id for row in rows.values() if row.parent_agent_id is not None}
    rows.update({row.id: row for row in repository.find_including_deleted(parent_ids - set(rows))})
    deletion_events = repository.deletion_events([agent_id for agent_id in created if agent_id not in rows])

    verdicts: dict[UUID, Verdict] = {}
    for agent_id, kinds in created.items():
        row = rows.get(agent_id)
        parent = rows.get(row.parent_agent_id) if row is not None and row.parent_agent_id else None
        verdicts[agent_id] = classify(AgentObjects(agent_id, kinds), row, parent, deletion_events.get(agent_id), now)
    return verdicts


@dataclass
class LeftoverReportService:
    repository: AgentRepository
    store: AgentLeftoverReportRepository
    k8s: LeftoverReportCluster
    namespace: str

    def run(self, now: datetime | None = None) -> LeftoverReport:
        """One pass: judge every Agent with objects, and keep the result for the health page."""
        now = now or datetime.now(UTC)
        report = LeftoverReport()
        created: Created = defaultdict(dict)
        uids: Uids = {}
        for kind, listed in (
            (ObjectKind.DEPLOYMENT, self.k8s.list_deployments(self.namespace)),
            (ObjectKind.SERVICE, self.k8s.list_services(self.namespace)),
            (ObjectKind.VOLUME, self.k8s.list_pvcs(self.namespace)),
        ):
            collect(created, report.being_deleted, kind, listed, uids)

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
                    record(created, report.being_deleted, agent_id, kind, metadata, uids)

        report.verdicts.update(judge(self.repository, created, now, rows))
        report.objects.update(
            {agent_id: AgentObjects(agent_id, kinds, uids.get(agent_id, {})) for agent_id, kinds in created.items()}
        )
        self.store.save(self.namespace, now, report.stored())
        return report


def _live(row: Agent | None) -> bool:
    return row is not None and row.deleted_at is None


class LeftoverCleanupCluster(Protocol):
    """The one cluster change the cleanup makes: deleting an object while it still has its uid."""

    def delete_if_uid(self, resource: str, name: str, namespace: str, uid: str) -> bool: ...


# The order an Agent's own delete removes its objects in: the runtime first, its volume after it.
_DELETE_ORDER = (ObjectKind.DEPLOYMENT, ObjectKind.SERVICE, ObjectKind.VOLUME, ObjectKind.SECRET, ObjectKind.CONFIG_MAP)
_RESOURCE = {
    ObjectKind.DEPLOYMENT: "deployment",
    ObjectKind.SERVICE: "service",
    ObjectKind.VOLUME: "persistentvolumeclaim",
    ObjectKind.SECRET: "secret",
    ObjectKind.CONFIG_MAP: "configmap",
}


@dataclass
class CleanupResult:
    # The kinds removed from each Agent, or found already gone.
    removed: dict[UUID, set[ObjectKind]] = field(default_factory=dict)
    deleted: Counter[ObjectKind] = field(default_factory=Counter)
    # Agents passed over: another lifecycle change held the lock, or the verdict changed.
    locked: list[UUID] = field(default_factory=list)
    changed: list[UUID] = field(default_factory=list)
    # Leftover Agents past `MAX_CLEANED_AGENTS`, left for the next pass.
    deferred: int = 0

    def summary(self) -> str:
        return (
            f"Leftover cleanup: {len(self.removed)} agents cleaned; deleted objects: "
            + ", ".join(f"{kind.value}={self.deleted[kind]}" for kind in ObjectKind)
            + f"; locked: {_logged(self.locked)}; no longer leftover: {_logged(self.changed)}"
            + f"; left for the next pass: {self.deferred}"
        )


@dataclass
class LeftoverCleanup:
    """Removes leftover Agents' objects, a few Agents a pass. Never an Agent of any other verdict."""

    repository: AgentRepository
    k8s: LeftoverCleanupCluster
    namespace: str

    def run(self, report: LeftoverReport, now: datetime) -> CleanupResult:
        result = CleanupResult()
        leftovers = report.ids(Verdict.LEFTOVER)
        result.deferred = max(0, len(leftovers) - MAX_CLEANED_AGENTS)
        for agent_id in leftovers[:MAX_CLEANED_AGENTS]:
            objects = report.objects[agent_id]
            with self.repository.lifecycle_lock(agent_id) as acquired:
                if not acquired:
                    result.locked.append(agent_id)
                    continue
                # Read again under the lock: a delete or start may have moved on since the pass.
                if judge(self.repository, {agent_id: dict(objects.created)}, now)[agent_id] != Verdict.LEFTOVER:
                    result.changed.append(agent_id)
                    continue
                result.removed[agent_id] = self._delete(agent_id, objects, result)
        return result

    def _delete(self, agent_id: UUID, objects: AgentObjects, result: CleanupResult) -> set[ObjectKind]:
        """Delete the Agent's objects, and audit those this pass deleted, even when a later delete
        fails. One found already gone counts as removed, but is not audited."""
        removed: set[ObjectKind] = set()
        deleted: list[ObjectKind] = []
        try:
            for kind in _DELETE_ORDER:
                if kind not in objects.created:
                    continue
                uid = objects.uids.get(kind)
                if uid is None:
                    # Every object the cluster returns has a uid; without one nothing proves it is the same.
                    raise RuntimeError(f"Leftover {kind.value} of agent {agent_id} has no uid")
                if self.k8s.delete_if_uid(_RESOURCE[kind], f"agent-{agent_id}", self.namespace, uid):
                    result.deleted[kind] += 1
                    deleted.append(kind)
                    logger.info("Deleted the leftover %s of agent %s", kind.value, agent_id)
                removed.add(kind)
        finally:
            if deleted:
                self.repository.record_leftovers_removed(agent_id, [kind.value for kind in deleted])
        return removed


# What the health page shows: the Agents a pass would call leftovers, and those without proof.
SHOWN = (Verdict.LEFTOVER, Verdict.NO_PROOF)
# The kinds the page may not list, so takes from the last pass.
REPORTED_KINDS = (ObjectKind.CONFIG_MAP, ObjectKind.SECRET)


@dataclass(frozen=True)
class LeftoverAgent:
    agent_id: UUID
    verdict: Verdict
    kinds: tuple[ObjectKind, ...]


@dataclass(frozen=True)
class Leftovers:
    """The leftovers the health page shows, leftovers first. Deployments, Services and volumes are
    judged now; ConfigMaps and Secrets come from the last pass, which ran at `reported_at`."""

    agents: list[LeftoverAgent] = field(default_factory=list)
    reported_at: datetime | None = None


@inject
@singleton
@dataclass
class LeftoverFinder:
    """The leftover report's verdicts for the environment health page, which lists Deployments,
    Services and volumes itself and must never read a ConfigMap or Secret per Agent."""

    repository: AgentRepository
    store: AgentLeftoverReportRepository

    def find(self, listed: Iterable[tuple[ObjectKind, Iterable[Any]]], namespace: str, now: datetime) -> Leftovers:
        created: Created = defaultdict(dict)
        for kind, items in listed:
            collect(created, Counter(), kind, items)
        verdicts = judge(self.repository, created, now)

        kinds: dict[UUID, set[ObjectKind]] = {agent_id: set(found) for agent_id, found in created.items()}
        last = self.store.latest(namespace)
        for entry in last.agents if last is not None else []:
            agent_id, reported = UUID(entry["agent_id"]), Verdict(entry["verdict"])
            reported_kinds = {ObjectKind(kind) for kind in entry["kinds"]} & set(REPORTED_KINDS)
            if not reported_kinds:
                continue
            # An Agent this read judged keeps that verdict: it is the newer one.
            verdicts.setdefault(agent_id, reported)
            kinds.setdefault(agent_id, set()).update(reported_kinds)

        agents = [
            LeftoverAgent(agent_id, verdict, tuple(kind for kind in ObjectKind if kind in kinds[agent_id]))
            for agent_id, verdict in verdicts.items()
            if verdict in SHOWN
        ]
        agents.sort(key=lambda agent: (SHOWN.index(agent.verdict), str(agent.agent_id)))
        return Leftovers(agents=agents, reported_at=last.ran_at if last is not None else None)


def main() -> None:
    """One pass of the `agent-leftover-report` job (`api/jobs_app.py`)."""
    logging.basicConfig(level=logging.INFO)
    from api.core.utils import create_injector

    injector = create_injector()
    config = injector.get(Config)
    repository, store, k8s = (
        injector.get(AgentRepository),
        injector.get(AgentLeftoverReportRepository),
        injector.get(KubernetesClient),
    )
    now = datetime.now(UTC)
    report = LeftoverReportService(repository, store, k8s, config.k8s_namespace).run(now)
    logger.info(report.summary())
    if not config.agent_leftover_cleanup_enabled:
        logger.info("Leftover cleanup is off (AGENT_LEFTOVER_CLEANUP_ENABLED): nothing was removed")
        return
    cleanup = LeftoverCleanup(repository, k8s, config.k8s_namespace).run(report, now)
    logger.info(cleanup.summary())
    # The health page drops what was removed now, not a day later.
    store.save(config.k8s_namespace, now, report.stored(cleanup.removed))
