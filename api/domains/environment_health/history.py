"""Reusing the page's slow history reads for a few minutes.

The 24-hour peaks and the 7-day restart history are the page's most expensive Prometheus
queries, and a few minutes change neither much. Everything the page shows as current is read
on every load.
"""

from collections.abc import Callable
from time import monotonic

HISTORY_REUSED_SECONDS = 300


class RecentRead[T]:
    """The last answer to one slow read, kept in this process for `HISTORY_REUSED_SECONDS`.

    A read that raises, or whose answer `worth_keeping` turns down, is not kept, so the next
    load asks again. Two loads at once may both read: the second answer replaces the first.
    """

    def __init__(self, worth_keeping: Callable[[T], bool] = lambda _: True) -> None:
        self._worth_keeping = worth_keeping
        self._kept: tuple[float, T] | None = None

    def get(self, read: Callable[[], T]) -> T:
        kept = self._kept
        if kept is not None and monotonic() - kept[0] < HISTORY_REUSED_SECONDS:
            return kept[1]
        answer = read()
        if self._worth_keeping(answer):
            self._kept = (monotonic(), answer)
        return answer
