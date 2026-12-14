import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock

import pytest
from dramatiq.middleware.time_limit import TimeLimitExceeded
from fastapi import status
from hamcrest import assert_that, contains_exactly, empty, equal_to, has_entries, has_length, is_not, none

from api.domains.template_checks.constants import TEMPLATE_CHECK_QUEUED_STALE_AFTER_SECONDS
from api.domains.template_checks.models import TemplateCheckError, TemplateCheckStatus
from api.domains.templates.models import PlatformTemplate
from api.domains.templates.repository import TemplateRepository
from api.infrastructure.crypto import decrypt_token
from api.infrastructure.litellm.client import LiteLLMError, LiteLLMKeyNotFound
from api.infrastructure.litellm.completions import (
    CompletionError,
    CompletionFailure,
    CompletionResult,
    LiteLLMCompletionClient,
)
from api.infrastructure.litellm.decisions import (
    DecisionError,
    DecisionFailure,
    DecisionResult,
    LiteLLMDecisionClient,
    YesNoAnswer,
)
from api.tests.core.givenpy import given, then, when
from api.tests.steps.agent import TEST_ENCRYPTION_KEY
from api.tests.steps.decisions import a_platform_admin_without_membership
from api.tests.steps.template_checks import (
    PLATFORM_KEY,
    process_queued_check,
    stored_keys,
    template_check_rows,
    template_checks_api_setup,
)

BASE = "/api/v1/platform/templates"
FILE_FIELDS = (
    "soul_md",
    "identity_md",
    "user_md",
    "tools_md",
    "agents_md",
    "boot_md",
    "bootstrap_md",
    "heartbeat_md",
)
CONFLICTING = "# Reports\n\nPost the weekly numbers.\nIf nothing changed, reply HEARTBEAT_OK and stop.\n"
FINDING = {
    "file": "agents.md",
    "quote": "reply HEARTBEAT_OK and stop",
    "rule": "scheduled-silence",
    "suggestion": "reply NO_REPLY and stop",
}


def _auth(context):
    return {"Authorization": f"Bearer {context.access_token}"}


def there_is_a_published_template(**files):
    def step(context):
        context.injector.get(TemplateRepository).save_platform_template(
            PlatformTemplate(
                template_key="reports",
                template_name="Reports",
                version=1,
                **{field: "Be kind." for field in FILE_FIELDS} | files,
            )
        )

    return step


def the_models_find(*findings):
    def step(context):
        context.complete = Mock(
            return_value=CompletionResult(
                content=json.dumps({"findings": list(findings)}),
                prompt_tokens=9000,
                completion_tokens=200,
                cost_usd=Decimal("0.01"),
            )
        )
        context.decide = Mock(
            return_value=DecisionResult(
                answers={
                    "breaks": YesNoAnswer(0.9),
                    "remains": YesNoAnswer(0.1),
                    "changes_more": YesNoAnswer(0.1),
                },
                input_tokens=10,
                output_tokens=1,
                cost_usd=Decimal("0.001"),
            )
        )
        context.injector.get(LiteLLMCompletionClient).complete = context.complete
        context.injector.get(LiteLLMDecisionClient).decide = context.decide

    return step


def _setup(*steps, **options):
    return template_checks_api_setup(
        a_platform_admin_without_membership(),
        there_is_a_published_template(),
        the_models_find(FINDING),
        *steps,
        **options,
    )


def a_saved_draft(**files):
    def step(context):
        response = context.client.post(f"{BASE}/reports/draft", headers=_auth(context))
        assert response.status_code == status.HTTP_201_CREATED
        _save(context, **files)

    return step


def _save(context, **files):
    response = context.client.patch(
        f"{BASE}/reports/draft", json=files or {"agents_md": CONFLICTING}, headers=_auth(context)
    )
    assert response.status_code == status.HTTP_200_OK, response.text
    return response


def _check(context, source="draft", key="reports"):
    return context.client.get(f"{BASE}/{key}/check?source={source}", headers=_auth(context))


def _start(context, source="draft"):
    return context.client.post(f"{BASE}/reports/check?source={source}", headers=_auth(context))


def test_saving_a_draft_checks_it_and_shows_its_conflicts():
    with given(_setup(a_saved_draft())) as context:
        with then("the save queued a check"):
            assert_that(_check(context).json(), has_entries(status="QUEUED", conflicts=[]))

        with when("the worker runs it"):
            process_queued_check(context)

        with then("the owner sees the line and the platform rule in plain words"):
            body = _check(context).json()
            assert_that(body, has_entries(status="SUCCEEDED", error_code=None))
            assert_that(
                body["conflicts"],
                contains_exactly(
                    {
                        "file": "AGENTS.md",
                        "quote": "reply HEARTBEAT_OK and stop",
                        "first_line": 4,
                        "last_line": 4,
                        "rule": "Scheduled runs with nothing to send reply NO_REPLY. Any other text is posted to the channel.",
                    }
                ),
            )

        with then("the platform's own key paid for every call"):
            assert_that({call.args[0] for call in context.complete.call_args_list}, equal_to({PLATFORM_KEY}))
            assert_that({call.args[0] for call in context.decide.call_args_list}, equal_to({PLATFORM_KEY}))
            (row,) = template_check_rows(context)
            assert_that(row.cost_usd, equal_to(Decimal("0.021")))


def test_the_first_check_makes_the_platform_key_and_later_checks_reuse_it():
    with given(_setup(a_saved_draft())) as context:
        with when("two different texts are checked"):
            before = stored_keys(context)
            process_queued_check(context)
            _save(context, agents_md=f"{CONFLICTING}\nBe brief.")
            process_queued_check(context)

        with then("one key was made, with the spending limit and only the two models it needs"):
            assert_that(before, empty())
            context.litellm.generate_platform_key.assert_called_once()
            _, limit, period, models = context.litellm.generate_platform_key.call_args.args
            assert_that((limit, period), equal_to((20.0, "30d")))
            assert_that(models, equal_to(["openrouter/z-ai/glm-5.2", "openrouter/typesafe/jev-1.14"]))

        with then("it is stored encrypted, and the later check kept its limit up to date"):
            (stored,) = stored_keys(context)
            assert_that(stored.key_encrypted, is_not(equal_to(PLATFORM_KEY)))
            assert_that(decrypt_token(stored.key_encrypted, TEST_ENCRYPTION_KEY), equal_to(PLATFORM_KEY))
            context.litellm.apply_key_budget.assert_called_once_with(PLATFORM_KEY, 20.0, "30d")
            context.litellm.set_key_models.assert_called_once_with(PLATFORM_KEY, models)


def test_a_key_that_litellm_no_longer_knows_is_replaced():
    with given(_setup(a_saved_draft())) as context:
        process_queued_check(context)
        context.litellm.apply_key_budget.side_effect = LiteLLMKeyNotFound()
        context.litellm.generate_platform_key.return_value = "sk-platform-second"

        with when("the next text is checked"):
            _save(context, agents_md=f"{CONFLICTING}\nBe brief.")
            process_queued_check(context)

        with then("a new key paid for it and took the old one's place"):
            assert_that(_check(context).json()["status"], equal_to("SUCCEEDED"))
            assert_that(context.complete.call_args.args[0], equal_to("sk-platform-second"))
            (stored,) = stored_keys(context)
            assert_that(decrypt_token(stored.key_encrypted, TEST_ENCRYPTION_KEY), equal_to("sk-platform-second"))


def test_a_check_without_a_key_fails_and_can_be_tried_again():
    with given(_setup(a_saved_draft())) as context:
        context.litellm.generate_platform_key.side_effect = LiteLLMError("LiteLLM is down")

        with when("LiteLLM can't make the key, then comes back"):
            process_queued_check(context)
            failed = _check(context).json()
            context.litellm.generate_platform_key.side_effect = None
            _start(context)
            process_queued_check(context)

        with then("the first try said why, and the second one worked"):
            assert_that(failed, has_entries(status="FAILED", error_code="model_unavailable"))
            assert_that(_check(context).json()["status"], equal_to("SUCCEEDED"))


def test_a_new_template_is_checked_when_it_is_first_saved():
    with given(_setup()) as context:
        with when("a Platform Administrator creates a Template"):
            created = context.client.post(BASE, json={"template_name": "Night shift"}, headers=_auth(context))

        with then("its text is queued for a check"):
            body = _check(context, key=created.json()["template_key"]).json()
            assert_that(body["status"], equal_to("QUEUED"))
            assert_that(context.queue.enqueued, has_length(1))


def test_unchanged_text_is_not_checked_again():
    with given(_setup(a_saved_draft())) as context:
        with when("the draft is saved again while its check waits, and again once it is done"):
            _save(context)
            process_queued_check(context)
            _save(context, agents_md=CONFLICTING, description="Only the description changed.")

        with then("there was one check"):
            assert_that(context.queue.enqueued, empty())
            assert_that(template_check_rows(context), has_length(1))


def test_an_edit_replaces_the_result_of_the_old_text():
    with given(_setup(a_saved_draft())) as context:
        with when("the owner fixes the line before the first check has started"):
            _save(context, agents_md="Post the weekly numbers.")
            process_queued_check(context)

        with then("the old text is never sent to a model, and its result never shows"):
            assert_that(context.complete.call_count, equal_to(0))
            assert_that(_check(context).json(), has_entries(status="QUEUED", conflicts=[]))
            assert_that(template_check_rows(context), has_length(1))


def test_a_draft_published_before_its_check_finishes_shows_the_result_when_published():
    with given(_setup(a_saved_draft())) as context:
        with when("the draft is published and the worker runs afterwards"):
            published = context.client.post(f"{BASE}/reports/draft/publish", headers=_auth(context))
            process_queued_check(context)

        with then("publishing was not held up, and the published Template shows the conflict"):
            assert_that(published.status_code, equal_to(status.HTTP_201_CREATED))
            body = _check(context, "published").json()
            assert_that(body["status"], equal_to("SUCCEEDED"))
            assert_that(body["conflicts"], has_length(1))


def test_publishing_a_restored_version_without_editing_it_checks_it():
    with given(_setup()) as context:
        with when("an unedited draft is published"):
            context.client.post(f"{BASE}/reports/draft", headers=_auth(context))
            unsaved = list(context.queue.enqueued)
            context.client.post(f"{BASE}/reports/draft/publish", headers=_auth(context))

        with then("publishing queued the check"):
            assert_that(unsaved, empty())
            assert_that(_check(context, "published").json()["status"], equal_to("QUEUED"))


def test_a_discarded_draft_leaves_no_result_behind():
    with given(_setup(a_saved_draft())) as context:
        with when("the draft is discarded before its check ran"):
            context.client.delete(f"{BASE}/reports/draft", headers=_auth(context))
            process_queued_check(context)

        with then("nothing was sent or kept"):
            assert_that(context.complete.call_count, equal_to(0))
            assert_that(template_check_rows(context), empty())


def test_published_text_that_was_never_checked_can_be_checked():
    with given(_setup()) as context:
        with when("a Platform Administrator asks for the check"):
            before = _check(context, "published").json()
            started = _start(context, "published")
            process_queued_check(context)

        with then("the published text is checked"):
            assert_that(before["status"], equal_to("NOT_CHECKED"))
            assert_that(started.status_code, equal_to(status.HTTP_202_ACCEPTED))
            assert_that(started.json()["status"], equal_to("QUEUED"))
            assert_that(_check(context, "published").json()["status"], equal_to("SUCCEEDED"))


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (CompletionFailure.BUDGET_EXCEEDED, TemplateCheckError.SPEND_LIMIT_REACHED),
        (CompletionFailure.UNAVAILABLE, TemplateCheckError.MODEL_UNAVAILABLE),
        (CompletionFailure.KEY_OR_MODEL_REJECTED, TemplateCheckError.MODEL_UNAVAILABLE),
        (CompletionFailure.BAD_RESPONSE, TemplateCheckError.MODEL_ERROR),
    ],
)
def test_a_check_the_model_cannot_do_says_so_and_publishing_still_works(failure, error):
    with given(_setup(a_saved_draft())) as context:
        context.complete.side_effect = CompletionError(failure)

        with when("the worker runs the check and the draft is published"):
            process_queued_check(context)
            body = _check(context).json()
            published = context.client.post(f"{BASE}/reports/draft/publish", headers=_auth(context))

        with then("the check failed with a reason instead of reporting no conflicts"):
            assert_that(body, has_entries(status="FAILED", error_code=error.value, conflicts=[]))
            assert_that(published.status_code, equal_to(status.HTTP_201_CREATED))


def test_a_finding_the_judge_could_not_confirm_fails_the_check():
    with given(_setup(a_saved_draft())) as context:
        context.decide.side_effect = DecisionError(DecisionFailure.UNAVAILABLE)

        with when("the worker runs the check"):
            process_queued_check(context)

        with then("the owner is not told there are no conflicts"):
            assert_that(_check(context).json(), has_entries(status="FAILED", error_code="model_unavailable"))


def test_a_failed_check_can_be_tried_again():
    with given(_setup(a_saved_draft())) as context:
        context.complete.side_effect = CompletionError(CompletionFailure.UNAVAILABLE)
        process_queued_check(context)
        context.complete.side_effect = None

        with when("a Platform Administrator tries again"):
            started = _start(context)
            process_queued_check(context)

        with then("the same text is checked"):
            assert_that(started.json(), has_entries(status="QUEUED", error_code=None))
            assert_that(_check(context).json(), has_entries(status="SUCCEEDED", error_code=None))


def test_a_queue_that_is_down_never_stops_a_save():
    with given(_setup(a_saved_draft(agents_md="Post the numbers."))) as context:
        context.queue.unavailable = True

        with when("the draft is saved"):
            saved = _save(context)

        with then("the save went through and the check says it could not start"):
            assert_that(saved.json()["agents_md"], equal_to(CONFLICTING))
            assert_that(_check(context).json(), has_entries(status="FAILED", error_code="enqueue_failed"))


def test_an_interrupted_check_is_recorded_and_the_interruption_passed_on():
    with given(_setup(a_saved_draft())) as context:
        context.complete.side_effect = TimeLimitExceeded()

        with when("the worker's time limit stops the check"):
            with pytest.raises(TimeLimitExceeded):
                process_queued_check(context)

        with then("the check says it was interrupted"):
            assert_that(_check(context).json(), has_entries(status="FAILED", error_code="interrupted"))


def test_a_check_whose_message_was_lost_can_be_tried_again():
    with given(_setup(a_saved_draft())) as context:
        (row,) = template_check_rows(context)
        row.queued_at = datetime.now(UTC) - timedelta(seconds=TEMPLATE_CHECK_QUEUED_STALE_AFTER_SECONDS + 60)
        context.postgres_delegate.save(row)

        with then("it no longer looks as if it is running"):
            assert_that(_check(context).json(), has_entries(status="FAILED", error_code="interrupted"))


def test_without_a_model_proxy_nothing_is_queued():
    with given(_setup(a_saved_draft(), litellm_url="")) as context:
        with then("the save works and checks are shown as unavailable"):
            assert_that(_check(context).json()["status"], equal_to("UNAVAILABLE"))
            assert_that(_start(context).status_code, equal_to(status.HTTP_503_SERVICE_UNAVAILABLE))
            assert_that(context.queue.enqueued, empty())


def test_checks_are_for_platform_administrators():
    with given(template_checks_api_setup(there_is_a_published_template(), the_models_find())) as context:
        with when("an Organization Owner asks for a built-in Template's check"):
            read, started = _check(context, "published"), _start(context, "published")

        with then("both are refused and nothing is queued"):
            assert_that(read.status_code, equal_to(status.HTTP_403_FORBIDDEN))
            assert_that(started.status_code, equal_to(status.HTTP_403_FORBIDDEN))
            assert_that(context.queue.enqueued, empty())


def test_a_missing_template_or_draft_is_not_found_and_a_bad_source_is_rejected():
    with given(_setup()) as context:
        with then("each request says why"):
            assert_that(_check(context).status_code, equal_to(status.HTTP_404_NOT_FOUND))
            assert_that(_start(context).status_code, equal_to(status.HTTP_404_NOT_FOUND))
            assert_that(_check(context, "published", "nobody").status_code, equal_to(status.HTTP_404_NOT_FOUND))
            assert_that(_check(context, "v1").status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))


def test_the_row_keeps_the_suggestion_and_no_template_text_beyond_the_quote():
    with given(_setup(a_saved_draft())) as context:
        process_queued_check(context)
        (row,) = template_check_rows(context)

        with then("only the quoted line of the Template is stored"):
            assert_that(row.status, equal_to(TemplateCheckStatus.SUCCEEDED))
            assert_that(row.conflicts[0]["suggestion"], equal_to("reply NO_REPLY and stop"))
            assert_that("Post the weekly numbers" in json.dumps(row.conflicts), equal_to(False))
            assert_that(row.finished_at, is_not(none()))
