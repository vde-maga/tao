from __future__ import annotations

from top_anime_openings.ratelimit import TokenBucketRateLimiter


def test_waits_only_after_the_burst_is_used_up() -> None:
    now = 0.0
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        nonlocal now
        waits.append(seconds)
        now += seconds

    limiter = TokenBucketRateLimiter(capacity=2, refill_rate=0.5, clock=lambda: now, sleeper=sleep)
    for _ in range(3):
        limiter.acquire()
    assert waits == [2.0]

    now += 1000
    for _ in range(3):
        limiter.acquire()
    assert waits == [2.0, 2.0]
