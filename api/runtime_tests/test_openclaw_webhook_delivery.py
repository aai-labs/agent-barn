"""The real OpenClaw image stores a "No channel post" webhook job with delivery switched off."""

from hamcrest import assert_that, equal_to, has_entries

from api.runtime_tests.memory_helpers import selected_image
from api.runtime_tests.webhook_delivery_contract import openclaw_no_post_job_has_no_delivery


def test_openclaw_creates_a_no_post_webhook_job_without_delivery() -> None:
    result = openclaw_no_post_job_has_no_delivery(selected_image("openclaw"))

    assert_that(result["sessionTarget"], equal_to("isolated"))
    assert_that(result["delivery"], has_entries(mode="none"))
