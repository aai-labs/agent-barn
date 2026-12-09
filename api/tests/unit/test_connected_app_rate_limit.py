import pytest

from api.domains.connected_apps.rate_limit import (
    AUTHORIZE_BURST,
    REGISTER_BURST,
    REGISTER_PER_SECOND,
    OAuthRateLimiter,
    RateLimited,
)


def test_registrations_beyond_the_burst_wait_for_the_bucket_to_refill() -> None:
    limiter = OAuthRateLimiter()
    for _ in range(int(REGISTER_BURST)):
        limiter.take_register(now=0.0)

    with pytest.raises(RateLimited) as limited:
        limiter.take_register(now=0.0)
    limiter.take_register(now=1 / REGISTER_PER_SECOND)

    assert limited.value.retry_after == pytest.approx(1 / REGISTER_PER_SECOND)


def test_authorization_requests_and_registrations_are_counted_apart() -> None:
    limiter = OAuthRateLimiter()
    for _ in range(int(AUTHORIZE_BURST)):
        limiter.take_authorize(now=0.0)

    limiter.take_register(now=0.0)
    with pytest.raises(RateLimited):
        limiter.take_authorize(now=0.0)
