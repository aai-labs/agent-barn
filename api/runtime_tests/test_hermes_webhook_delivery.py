"""The real Hermes image stores a "No channel post" webhook job with no delivery target."""

from hamcrest import assert_that, equal_to, has_length

from api.runtime_tests.memory_helpers import selected_image
from api.runtime_tests.webhook_delivery_contract import hermes_no_post_job_has_no_delivery_target


def test_hermes_keeps_a_no_post_webhook_job_local() -> None:
    result = hermes_no_post_job_has_no_delivery_target(selected_image("hermes"))

    assert_that(result["none"]["deliver"], equal_to("local"))
    assert_that(result["none"]["targets"], equal_to([]))
    # The same probe does find a target for a platform, so an empty list is not a blind spot.
    assert_that(result["slack"]["targets"], has_length(1))
