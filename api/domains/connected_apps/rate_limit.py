import threading
import time
from dataclasses import dataclass, field

from injector import singleton

REGISTER_PER_SECOND = 0.1
REGISTER_BURST = 20.0
AUTHORIZE_PER_SECOND = 1.0
AUTHORIZE_BURST = 30.0


class RateLimited(Exception):
    def __init__(self, retry_after: float) -> None:
        super().__init__("Too many requests")
        self.retry_after = retry_after


@dataclass
class _Bucket:
    rate: float
    capacity: float
    tokens: float
    updated_at: float

    def take(self, now: float) -> float:
        """Spend one request and return 0, or return the seconds until one fits."""
        self.tokens = min(self.capacity, self.tokens + (now - self.updated_at) * self.rate)
        self.updated_at = now
        if self.tokens >= 1:
            self.tokens -= 1
            return 0.0
        return (1 - self.tokens) / self.rate


@singleton
@dataclass
class OAuthRateLimiter:
    """Token buckets for client registration and authorization requests, per API process."""

    _register: _Bucket | None = field(default=None, init=False)
    _authorize: _Bucket | None = field(default=None, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def take_register(self, now: float | None = None) -> None:
        with self._lock:
            now = time.monotonic() if now is None else now
            if self._register is None:
                self._register = _Bucket(REGISTER_PER_SECOND, REGISTER_BURST, REGISTER_BURST, now)
            wait = self._register.take(now)
        if wait > 0:
            raise RateLimited(wait)

    def take_authorize(self, now: float | None = None) -> None:
        with self._lock:
            now = time.monotonic() if now is None else now
            if self._authorize is None:
                self._authorize = _Bucket(AUTHORIZE_PER_SECOND, AUTHORIZE_BURST, AUTHORIZE_BURST, now)
            wait = self._authorize.take(now)
        if wait > 0:
            raise RateLimited(wait)
