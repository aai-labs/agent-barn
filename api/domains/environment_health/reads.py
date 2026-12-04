"""Reading everything one load of the page needs, at once, and timing each read."""

import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Self

from kubernetes.client import V1Pod
from kubernetes.client.exceptions import ApiException
from kubernetes.config import ConfigException

from api.core.metrics import ENVIRONMENT_HEALTH_READ_SECONDS
from api.domains.environment_health import volume_usage
from api.domains.environment_health.models import EnvironmentSource, SourceState
from api.domains.environment_health.repository import EnvironmentHealthRepository
from api.infrastructure.prometheus.client import PrometheusError

logger = logging.getLogger(__name__)

# Enough for every cluster read, Prometheus query and the Garage read of the fullest section, so none waits on another.
_READ_WORKERS = 18
# The kubelets get threads of their own, so a node that does not answer holds none of the
# others'. Past this many nodes, the rest wait their turn.
_KUBELET_WORKERS = 8


def timed[T](what: str, read: Callable[[], T]) -> T:
    """The read's answer, with how long it took recorded under `what`, whether or not it failed."""
    with ENVIRONMENT_HEALTH_READ_SECONDS.labels(read=what).time():
        return read()


def _state_of(error: Exception) -> SourceState:
    if isinstance(error, ApiException) and error.status == 403:
        return SourceState.FORBIDDEN
    if isinstance(error, ConfigException):
        return SourceState.NOT_CONFIGURED
    return SourceState.UNAVAILABLE


def kubelet_summaries(
    reads: dict[str, Future[object]] | None, sources: dict[EnvironmentSource, SourceState]
) -> list[object]:
    """Every node's summary that came back. One node that cannot answer keeps the others' figures.

    With no pods to place them, no node is asked and the kubelet shares the pods' state. A
    refusal on any node is a refusal: the grant is cluster-wide, so it is missing everywhere.
    A 401 is one too: the kubelet does not take this account's credentials at all. A node
    that cannot be reached is logged without its traceback, since it repeats on every load.
    """
    if reads is None:
        sources[EnvironmentSource.KUBELET] = sources[EnvironmentSource.PODS]
        return []
    summaries: list[object] = []
    states: set[SourceState] = set()
    for node, read in reads.items():
        try:
            summaries.append(read.result())
        except Exception as error:
            unauthorized = isinstance(error, ApiException) and error.status == 401
            state = SourceState.FORBIDDEN if unauthorized else _state_of(error)
            if state == SourceState.UNAVAILABLE:
                logger.warning("Environment health cannot read the kubelet of node %s: %s", node, type(error).__name__)
            states.add(state)
    sources[EnvironmentSource.KUBELET] = next(
        (
            state
            for state in (SourceState.FORBIDDEN, SourceState.NOT_CONFIGURED, SourceState.UNAVAILABLE)
            if state in states
        ),
        SourceState.AVAILABLE,
    )
    return summaries


class ConcurrentReads:
    """One load's reads: each starts as it is asked for, and answers when its result is called.

    Every read waits on the network, and one after another they would add up to the page's load
    time. `sources` says how each one went: a source that is refused or cannot answer reads as
    None and leaves the rest of the page.
    """

    def __init__(self, repository: EnvironmentHealthRepository) -> None:
        self.sources: dict[EnvironmentSource, SourceState] = {}
        self._repository = repository
        self._pool = ThreadPoolExecutor(_READ_WORKERS, thread_name_prefix="environment-health")
        self._kubelets = ThreadPoolExecutor(_KUBELET_WORKERS, thread_name_prefix="environment-kubelet")

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self._pool.shutdown()
        self._kubelets.shutdown()

    def start[T](self, what: str, read: Callable[[], T], *, times_itself: bool = False) -> Callable[[], T]:
        """A read that handles its own failure.

        One that may reuse an earlier answer `times_itself`, so only its real reads are recorded.
        """
        return self._pool.submit(read if times_itself else lambda: timed(what, read)).result

    def cluster[T](self, source: EnvironmentSource, read: Callable[[], T]) -> Callable[[], T | None]:
        result = self.start(source.value, read)

        def settle() -> T | None:
            try:
                value = result()
            except Exception as error:
                state = _state_of(error)
                if state == SourceState.UNAVAILABLE:
                    logger.warning("Environment health source %s is unavailable", source.value, exc_info=True)
                self.sources[source] = state
                return None
            self.sources[source] = SourceState.AVAILABLE
            return value

        return settle

    def prometheus[T](
        self, what: str, read: Callable[[], T], *, optional: bool = False, times_itself: bool = False
    ) -> Callable[[], T | None]:
        """One query, on its own, so a failed one still keeps the others that answered.

        A failure makes monitoring unavailable, unless the query is `optional`.
        """
        if not self._repository.prometheus_configured:
            self.sources[EnvironmentSource.PROMETHEUS] = SourceState.NOT_CONFIGURED
            return lambda: None
        self.sources.setdefault(EnvironmentSource.PROMETHEUS, SourceState.AVAILABLE)
        result = self.start(what, read, times_itself=times_itself)

        def settle() -> T | None:
            try:
                return result()
            except PrometheusError:
                logger.warning("Environment health cannot read %s from Prometheus", what, exc_info=True)
                if not optional:
                    self.sources[EnvironmentSource.PROMETHEUS] = SourceState.UNAVAILABLE
                return None

        return settle

    def kubelets(self, pods: list[V1Pod] | None) -> Callable[[], list[object]]:
        """The summaries of the nodes running this namespace's pods, so only once the pods are known."""
        if not self._repository.kubelet_stats_enabled:
            self.sources[EnvironmentSource.KUBELET] = SourceState.NOT_CONFIGURED
            return list
        reads: dict[str, Future[object]] | None = None
        if pods is not None:
            reads = {
                node: self._kubelets.submit(self._kubelet_summary, address)
                for node, address in sorted(volume_usage.kubelet_addresses(pods).items())
            }
        return lambda: kubelet_summaries(reads, self.sources)

    def _kubelet_summary(self, address: str) -> object:
        return timed("kubelet", lambda: self._repository.kubelet_summary(address))
