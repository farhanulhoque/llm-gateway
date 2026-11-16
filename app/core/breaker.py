"""Circuit breaker.

Problem: when a provider is down, every request still waits for it to time out
before failing over. The breaker remembers recent failures and, once a provider
looks dead, skips it instantly for a cool-down period.

    CLOSED  --(N consecutive failures)-->  OPEN
    OPEN    --(cool-down elapsed)------->  HALF_OPEN   (let one probe through)
    HALF_OPEN --(probe succeeds)-------->  CLOSED
    HALF_OPEN --(probe fails)----------->  OPEN        (new cool-down)

State is deliberately per-process. Each gateway instance learns about a dead
provider within a handful of requests, and keeping it local means the breaker
has no dependency (e.g. Redis) that could itself fail.
"""
from __future__ import annotations

import time
from enum import Enum
from typing import Callable


class BreakerState(str, Enum):
    CLOSED = "closed"
    HALF_OPEN = "half_open"
    OPEN = "open"


class CircuitBreaker:
    def __init__(
        self,
        name: str,
        *,
        failure_threshold: int = 5,
        open_seconds: float = 30.0,
        half_open_max_calls: int = 1,
        clock: Callable[[], float] = time.monotonic,
        on_transition: Callable[[str, BreakerState], None] | None = None,
    ) -> None:
        self.name = name
        self.failure_threshold = failure_threshold
        self.open_seconds = open_seconds
        self.half_open_max_calls = half_open_max_calls
        self._clock = clock
        self._on_transition = on_transition
        self._state = BreakerState.CLOSED
        self._failures = 0
        self._opened_at = 0.0
        self._probes = 0

    # -- state ---------------------------------------------------------------
    @property
    def state(self) -> BreakerState:
        self._maybe_half_open()
        return self._state

    @property
    def consecutive_failures(self) -> int:
        return self._failures

    def _transition(self, state: BreakerState) -> None:
        if state is self._state:
            return
        self._state = state
        if self._on_transition:
            self._on_transition(self.name, state)

    def _maybe_half_open(self) -> None:
        if (
            self._state is BreakerState.OPEN
            and self._clock() - self._opened_at >= self.open_seconds
        ):
            self._probes = 0
            self._transition(BreakerState.HALF_OPEN)

    def _trip(self) -> None:
        self._opened_at = self._clock()
        self._failures = 0
        self._probes = 0
        self._transition(BreakerState.OPEN)

    # -- protocol: allow() then exactly one of success/failure/release -------
    def allow(self) -> bool:
        """May a call go through? In HALF_OPEN this reserves a probe slot."""
        self._maybe_half_open()
        if self._state is BreakerState.CLOSED:
            return True
        if self._state is BreakerState.OPEN:
            return False
        if self._probes < self.half_open_max_calls:
            self._probes += 1
            return True
        return False

    def record_success(self) -> None:
        if self._state is BreakerState.OPEN:
            return  # late result of a call that started before the trip
        self._failures = 0
        self._probes = 0
        self._transition(BreakerState.CLOSED)

    def record_failure(self) -> None:
        if self._state is BreakerState.HALF_OPEN:
            self._trip()
        elif self._state is BreakerState.CLOSED:
            self._failures += 1
            if self._failures >= self.failure_threshold:
                self._trip()

    def release(self) -> None:
        """The call ended without a verdict (e.g. client cancelled): free the probe slot."""
        if self._state is BreakerState.HALF_OPEN and self._probes > 0:
            self._probes -= 1

    def reset(self) -> None:
        self._failures = 0
        self._probes = 0
        self._transition(BreakerState.CLOSED)
