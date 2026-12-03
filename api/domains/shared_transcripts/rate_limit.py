import threading
from dataclasses import dataclass, field

from injector import singleton

# The API never sees a visitor's own address (the page is rendered by the web app's
# server, and the shared cluster's ingress hides client addresses), so the limits are
# per Share Link and for the public read as a whole, never per visitor.
PER_LINK_PER_SECOND = 1.0
PER_LINK_BURST = 30.0
TOTAL_PER_SECOND = 20.0
TOTAL_BURST = 100.0
# Buckets for links read recently; older ones are dropped, since a full bucket
# and a missing one behave the same.
MAX_TRACKED_LINKS = 10_000


@dataclass
class _Bucket:
    rate: float
    capacity: float
    tokens: float
    updated_at: float

    def take(self, now: float) -> float:
        """Spend one read and return 0, or return the seconds until one fits."""
        self.tokens = min(self.capacity, self.tokens + (now - self.updated_at) * self.rate)
        self.updated_at = now
        if self.tokens >= 1:
            self.tokens -= 1
            return 0.0
        return (1 - self.tokens) / self.rate


@singleton
@dataclass
class PublicReadRateLimiter:
    """Token buckets for the unauthenticated Share Link read, per API process."""

    _total: _Bucket | None = field(default=None, init=False)
    _links: dict[str, _Bucket] = field(default_factory=dict, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def take_total(self, now: float) -> float:
        with self._lock:
            if self._total is None:
                self._total = _Bucket(TOTAL_PER_SECOND, TOTAL_BURST, TOTAL_BURST, now)
            return self._total.take(now)

    def take_link(self, token_hash: str, now: float) -> float:
        with self._lock:
            bucket = self._links.get(token_hash)
            if bucket is None:
                if len(self._links) >= MAX_TRACKED_LINKS:
                    self._links.clear()
                bucket = self._links[token_hash] = _Bucket(PER_LINK_PER_SECOND, PER_LINK_BURST, PER_LINK_BURST, now)
            return bucket.take(now)
