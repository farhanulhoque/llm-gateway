"""Circuit breaker state machine, driven by a fake clock."""
from app.core.breaker import BreakerState, CircuitBreaker


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def make(clock: Clock, **kw) -> CircuitBreaker:
    return CircuitBreaker("p", failure_threshold=3, open_seconds=10, clock=clock, **kw)


def test_opens_after_consecutive_failures():
    breaker = make(Clock())
    for _ in range(2):
        assert breaker.allow()
        breaker.record_failure()
    assert breaker.state is BreakerState.CLOSED
    breaker.allow()
    breaker.record_failure()
    assert breaker.state is BreakerState.OPEN
    assert not breaker.allow()


def test_success_resets_the_failure_count():
    breaker = make(Clock())
    breaker.record_failure()
    breaker.record_failure()
    breaker.record_success()
    breaker.record_failure()
    breaker.record_failure()
    assert breaker.state is BreakerState.CLOSED


def test_half_open_allows_a_single_probe():
    clock = Clock()
    breaker = make(clock)
    for _ in range(3):
        breaker.record_failure()
    clock.now = 9.9
    assert not breaker.allow()
    clock.now = 10.0
    assert breaker.state is BreakerState.HALF_OPEN
    assert breaker.allow()          # the probe
    assert not breaker.allow()      # everyone else keeps being skipped


def test_probe_success_closes_and_probe_failure_reopens():
    clock = Clock()
    breaker = make(clock)
    for _ in range(3):
        breaker.record_failure()
    clock.now = 10
    assert breaker.allow()
    breaker.record_failure()
    assert breaker.state is BreakerState.OPEN
    clock.now = 19.9
    assert not breaker.allow()      # a fresh cool-down started at t=10
    clock.now = 20
    assert breaker.allow()
    breaker.record_success()
    assert breaker.state is BreakerState.CLOSED and breaker.allow()


def test_release_frees_the_probe_slot():
    clock = Clock()
    breaker = make(clock)
    for _ in range(3):
        breaker.record_failure()
    clock.now = 10
    assert breaker.allow()
    breaker.release()               # probe was cancelled: no verdict
    assert breaker.state is BreakerState.HALF_OPEN
    assert breaker.allow()


def test_late_results_do_not_change_an_open_breaker():
    breaker = make(Clock())
    for _ in range(3):
        breaker.record_failure()
    breaker.record_success()        # a slow call that started before the trip
    assert breaker.state is BreakerState.OPEN


def test_transitions_are_reported():
    seen = []
    clock = Clock()
    breaker = make(clock, on_transition=lambda name, state: seen.append(state.value))
    for _ in range(3):
        breaker.record_failure()
    clock.now = 10
    breaker.allow()
    breaker.record_success()
    assert seen == ["open", "half_open", "closed"]
