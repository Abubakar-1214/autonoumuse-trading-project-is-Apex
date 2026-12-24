"""Token bucket rate limiter.

The contract says the rate limit lives inside the connector, not in a caller
and not in a proxy. This is that limiter. Clock and sleep are injectable so
tests never actually wait.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable


@dataclass
class TokenBucket:
    """Classic token bucket: `rate_per_min` sustained, `burst` at once."""

    rate_per_min: float
    burst: float | None = None
    clock: Callable[[], float] = time.monotonic
    sleeper: Callable[[float], None] = time.sleep

    def __post_init__(self) -> None:
        if self.rate_per_min <= 0:
            raise ValueError("rate_per_min must be positive")
        if self.burst is None:
            self.burst = max(1.0, self.rate_per_min / 60.0)
        if self.burst <= 0:
            raise ValueError("burst must be positive")
        self._tokens = float(self.burst)
        self._last = self.clock()
        self._lock = threading.Lock()

    @property
    def _per_second(self) -> float:
        return self.rate_per_min / 60.0

    def _refill(self) -> None:
        now = self.clock()
        elapsed = max(0.0, now - self._last)
        self._last = now
        self._tokens = min(float(self.burst), self._tokens + elapsed * self._per_second)

    def try_acquire(self, n: float = 1.0) -> bool:
        with self._lock:
            self._refill()
            if self._tokens >= n:
                self._tokens -= n
                return True
            return False

    def acquire(self, n: float = 1.0) -> float:
        """Block until n tokens are free. Returns seconds actually waited."""
        if n > float(self.burst):
            raise ValueError(f"cannot acquire {n} tokens, burst is {self.burst}")
        waited = 0.0
        while True:
            with self._lock:
                self._refill()
                if self._tokens >= n:
                    self._tokens -= n
                    return waited
                deficit = n - self._tokens
                delay = deficit / self._per_second
            self.sleeper(delay)
            waited += delay


def from_source_record(rate_limit: str) -> TokenBucket:
    """Parse the source record's `rate_limit` field, e.g. "120/min"."""
    text = rate_limit.strip().lower()
    if "/min" in text:
        per_min = float(text.split("/min")[0])
    elif "/hour" in text:
        per_min = float(text.split("/hour")[0]) / 60.0
    elif "/sec" in text:
        per_min = float(text.split("/sec")[0]) * 60.0
    else:
        raise ValueError(f"unparseable rate_limit: {rate_limit!r}")
    return TokenBucket(rate_per_min=per_min)
