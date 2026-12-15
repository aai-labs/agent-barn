import hashlib
import json
import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock

import pytest
from dramatiq.middleware.time_limit import TimeLimitExceeded
from fastapi import status
from hamcrest import (
    assert_that,
    contains_exactly,
    contains_string,
    empty,
    equal_to,
    has_entries,
    has_length,
    is_not,
    none,
)
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, select

from api.domains.agent_memory.models import MemoryKeyRevocation
from api.domains.agents.models import AgentOverrideEdit
from api.domains.agents.service import AgentService
from api.domains.auth.models import CurrentUserContext
from api.domains.costs.models import CostRecord
from api.domains.costs.repository import CostRepository
from api.domains.organizations.llm_budget_service import OrganizationLlmBudgetService
from api.domains.organizations.repository import OrganizationRepository
from api.domains.rbac.catalog import AGENT_EDITOR_ROLE_ID, AGENT_VIEWER_ROLE_ID
from api.domains.template_checks.constants import TEMPLATE_CHECK_QUEUED_STALE_AFTER_SECONDS
from api.domains.template_checks.keys import TemplateCheckKeys
from api.domains.template_checks.models import (
    TemplateCheckError,
    TemplateCheckKey,
    TemplateCheckSource,
    TemplateCheckStatus,
)
from api.domains.template_checks.repository import TemplateCheckRepository
from api.domains.template_checks.service import TemplateCheckService
from api.domains.templates.models import PlatformTemplate
from api.domains.templates.repository import TemplateRepository
from api.domains.users.organization_users.models import OrganizationRole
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
from api.tests.steps.agent import TEST_ENCRYPTION_KEY, there_is_agent_access, there_is_an_agent
from api.tests.steps.cost import cost_records_are_clean
from api.tests.steps.decisions import a_platform_admin_without_membership
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token
from api.tests.steps.template_checks import (
    ORGANIZATION_KEY,
    PLATFORM_KEY,
    dismissal_rows,
    process_queued_check,
    stored_keys,
    template_check_rows,
    template_checks_api_setup,
)
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

BASE = "/api/v1/platform/templates"
BLOCKED_SAVE_WAIT_SECONDS = 2
THREAD_TIMEOUT_SECONDS = 30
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
CONFLICT_ID = hashlib.sha256(
    json.dumps(["agents.md", "scheduled-silence", "reply HEARTBEAT_OK and stop"]).encode()
).hexdigest()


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
                        "id": CONFLICT_ID,
                        "file": "AGENTS.md",
                        "quote": "reply HEARTBEAT_OK and stop",
                        "first_line": 4,
                        "last_line": 4,
                        "dismissed": False,
                        "suggestion": "reply NO_REPLY and stop",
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
            context.litellm.generate_service_key.assert_called_once()
            _, limit, period, models = context.litellm.generate_service_key.call_args.args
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
        context.litellm.generate_service_key.side_effect = ["sk-platform-second"]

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
        make_key = context.litellm.generate_service_key.side_effect
        context.litellm.generate_service_key.side_effect = LiteLLMError("LiteLLM is down")

        with when("LiteLLM can't make the key, then comes back"):
            process_queued_check(context)
            failed = _check(context).json()
            context.litellm.generate_service_key.side_effect = make_key
            _start(context)
            process_queued_check(context)

        with then("the first try said why, and the second one worked"):
            assert_that(failed, has_entries(status="FAILED", error_code="model_unavailable"))
            assert_that(_check(context).json()["status"], equal_to("SUCCEEDED"))


@pytest.mark.parametrize("deleted", [True, False])
def test_a_key_that_cannot_be_stored_is_not_left_usable(monkeypatch, deleted):
    with given(_setup()) as context:
        context.litellm.delete_key.return_value = deleted
        commit = Session.commit

        def fail_to_store(session):
            if any(isinstance(row, TemplateCheckKey) for row in session.new):
                raise OperationalError("commit", {}, Exception("database unavailable"))
            return commit(session)

        with when("the database refuses the new key"):
            monkeypatch.setattr(Session, "commit", fail_to_store)
            with pytest.raises(OperationalError):
                context.injector.get(TemplateCheckKeys).key_for(None, [])

        with then("LiteLLM was told to delete it, or to block it when it could not"):
            context.litellm.delete_key.assert_called_once_with(PLATFORM_KEY)
            assert_that(
                [call.args for call in context.litellm.block_key.call_args_list],
                equal_to([] if deleted else [(PLATFORM_KEY,)]),
            )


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


def test_a_status_loaded_as_plain_text_is_still_shown(monkeypatch):
    with given(_setup(a_saved_draft())) as context:
        process_queued_check(context)
        (row,) = template_check_rows(context)
        row.sqlmodel_update({"status": "SUCCEEDED"})
        monkeypatch.setattr(context.injector.get(TemplateCheckRepository), "find", Mock(return_value=row))

        with then("the result is returned"):
            assert_that(_check(context).json()["status"], equal_to("SUCCEEDED"))


@pytest.mark.parametrize(("step", "first"), [("keep_only", "save"), ("queue", "start")])
def test_a_save_during_another_request_keeps_its_own_check(monkeypatch, step, first):
    with given(_setup(a_saved_draft())) as context:
        repository = context.injector.get(TemplateCheckRepository)
        original = getattr(repository, step)
        newer = threading.Thread(target=lambda: _save(context, agents_md=f"{CONFLICTING}\nNewest text."))

        def interrupted(*args):
            if newer.ident is None:
                newer.start()
                newer.join(BLOCKED_SAVE_WAIT_SECONDS)
            return original(*args)

        with when("newer text is saved after the first request read the Template and before it wrote its checks"):
            monkeypatch.setattr(repository, step, interrupted)
            if first == "save":
                _save(context, agents_md=f"{CONFLICTING}\nOlder text.")
            else:
                _start(context)
            newer.join(THREAD_TIMEOUT_SECONDS)

        with then("only the newest text has a check, and it completes"):
            assert_that(newer.is_alive(), equal_to(False))
            assert_that(_check(context).json()["status"], equal_to("QUEUED"))
            assert_that(template_check_rows(context), has_length(1))
            while context.queue.enqueued:
                process_queued_check(context)
            assert_that(_check(context).json()["status"], equal_to("SUCCEEDED"))
            assert_that(str(context.complete.call_args.args[2]), contains_string("Newest text."))


def test_published_text_is_checked_while_a_different_draft_exists():
    with given(_setup(a_saved_draft())) as context:
        process_queued_check(context)

        with when("the published version is checked"):
            _start(context, "published")
            process_queued_check(context)

        with then("the model read the published text"):
            sent = str(context.complete.call_args.args[2])
            assert_that(sent, contains_string("Be kind."))
            assert_that(sent, is_not(contains_string("Post the weekly numbers.")))
            assert_that(_check(context, "published").json()["status"], equal_to("SUCCEEDED"))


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


def _org_base(context):
    return f"/api/v1/organizations/{context.organization.id}/templates"


def _org_check(context, key, source="draft"):
    return context.client.get(f"{_org_base(context)}/{key}/check?source={source}", headers=_auth(context))


def an_organization_draft(**files):
    def step(context):
        response = context.client.post(
            _org_base(context),
            json={"template_name": "Our reports", **(files or {"agents_md": CONFLICTING})},
            headers=_auth(context),
        )
        assert response.status_code == status.HTTP_201_CREATED, response.text
        context.template_key = response.json()["template_key"]

    return step


def _organization_setup(*steps, **options):
    return template_checks_api_setup(
        there_is_a_published_template(agents_md=CONFLICTING), the_models_find(FINDING), *steps, **options
    )


def the_caller_is_another_member(role):
    def step(context):
        organization = context.organization
        there_is_a_user(email="colleague@example.com", role=role, organization_id=organization.id)(context)
        there_is_an_access_token_for_user()(context)
        context.organization = organization

    return step


def test_an_organizations_draft_is_checked_on_its_own_key():
    with given(_organization_setup(an_organization_draft())) as context:
        with when("the worker runs the check its first save queued"):
            process_queued_check(context)

        with then("the owner sees the conflict"):
            body = _org_check(context, context.template_key).json()
            assert_that(body["status"], equal_to("SUCCEEDED"))
            assert_that(body["conflicts"], has_length(1))

        with then("a key on the Organization's team, with the spending limit, paid for every call"):
            organization_id = str(context.organization.id)
            assert_that({call.args[0] for call in context.complete.call_args_list}, equal_to({ORGANIZATION_KEY}))
            assert_that({call.args[0] for call in context.decide.call_args_list}, equal_to({ORGANIZATION_KEY}))
            context.litellm.ensure_team_exists.assert_called_once()
            assert_that(context.litellm.ensure_team_exists.call_args.args[0], equal_to(organization_id))
            assert_that(context.litellm.generate_service_key.call_args.kwargs, equal_to({"team_id": organization_id}))
            context.litellm.attach_key_to_team.assert_called_once_with(ORGANIZATION_KEY, organization_id)
            (stored,) = stored_keys(context)
            assert_that(stored.organization_id, equal_to(context.organization.id))
            assert_that(decrypt_token(stored.key_encrypted, TEST_ENCRYPTION_KEY), equal_to(ORGANIZATION_KEY))


def test_every_change_to_an_organizations_text_is_checked():
    with given(_organization_setup(an_organization_draft(agents_md="Post the numbers."))) as context:
        draft = f"{_org_base(context)}/{context.template_key}/draft"
        process_queued_check(context)

        with when("the draft is saved, gets conventions and is published"):
            context.client.patch(draft, json={"agents_md": CONFLICTING}, headers=_auth(context))
            process_queued_check(context)
            context.client.post(f"{draft}/conventions", json={"rules": ["Use euros."]}, headers=_auth(context))
            process_queued_check(context)
            published = context.client.post(f"{draft}/publish", headers=_auth(context))

        with then("each new text was checked once and publishing the checked text queued nothing"):
            assert_that(published.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(context.queue.enqueued, empty())
            assert_that(_org_check(context, context.template_key, "published").json()["status"], equal_to("SUCCEEDED"))
            assert_that(template_check_rows(context), has_length(1))


def test_a_template_update_is_checked_as_the_organizations_text():
    with given(_organization_setup()) as context:
        draft = f"{_org_base(context)}/reports/draft"
        context.client.post(draft, headers=_auth(context))
        context.client.post(f"{draft}/publish", headers=_auth(context))
        context.injector.get(TemplateRepository).save_platform_template(
            PlatformTemplate(
                template_key="reports",
                template_name="Reports",
                version=2,
                **{field: "Be kind and brief." for field in FILE_FIELDS},
            )
        )
        context.queue.enqueued.clear()

        with when("the Organization applies the update"):
            updated = context.client.post(f"{_org_base(context)}/reports/platform-update", headers=_auth(context))

        with then("the new text is queued"):
            assert_that(updated.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(context.queue.enqueued, has_length(1))
            assert_that(_org_check(context, "reports", "published").json()["status"], equal_to("QUEUED"))


def test_the_same_text_is_checked_and_paid_for_by_each_owner():
    with given(_organization_setup()) as context:
        with when("the platform and the Organization each have the same published text"):
            context.client.post(f"{_org_base(context)}/reports/draft", headers=_auth(context))
            context.client.post(f"{_org_base(context)}/reports/draft/publish", headers=_auth(context))
            process_queued_check(context)
            own = _org_check(context, "reports", "published").json()
            a_platform_admin_without_membership()(context)
            platform = _check(context, "published").json()
            _start(context, "published")
            process_queued_check(context)

        with then("neither reads the other's result"):
            assert_that(own["status"], equal_to("SUCCEEDED"))
            assert_that(platform["status"], equal_to("NOT_CHECKED"))
            assert_that(
                {row.organization_id for row in template_check_rows(context)}, equal_to({None, context.organization.id})
            )
            assert_that(
                {call.args[0] for call in context.complete.call_args_list}, equal_to({ORGANIZATION_KEY, PLATFORM_KEY})
            )


def test_an_organizations_requests_leave_the_platforms_check_of_the_same_template_alone():
    with given(_organization_setup()) as context:
        context.injector.get(TemplateCheckService).check_changed_text("reports", TemplateCheckSource.PUBLISHED)
        (platform,) = template_check_rows(context)
        platform.queued_at = datetime.now(UTC) - timedelta(seconds=TEMPLATE_CHECK_QUEUED_STALE_AFTER_SECONDS + 60)
        context.postgres_delegate.save(platform)

        with when("the Organization drafts, edits and reads its own copy"):
            draft = f"{_org_base(context)}/reports/draft"
            context.client.post(draft, headers=_auth(context))
            context.client.patch(draft, json={"agents_md": "Use euros."}, headers=_auth(context))
            own = _org_check(context, "reports").json()

        with then("the platform's check is neither removed nor expired"):
            assert_that(own["status"], equal_to("QUEUED"))
            statuses = {row.organization_id: row.status for row in template_check_rows(context)}
            assert_that(
                statuses,
                equal_to({None: TemplateCheckStatus.QUEUED, context.organization.id: TemplateCheckStatus.QUEUED}),
            )


def test_members_and_other_organizations_cannot_reach_a_check():
    with given(
        _organization_setup(an_organization_draft(), the_caller_is_another_member(OrganizationRole.MEMBER))
    ) as context:
        url = f"{_org_base(context)}/{context.template_key}/check?source=draft"
        queued = list(context.queue.enqueued)

        with when("a Member asks, and then the Owner of another Organization"):
            answers = [context.client.request(method, url, headers=_auth(context)) for method in ("GET", "POST")]
            context.organization = None
            there_is_an_organization_with_user_and_access_token(email="owner@other.example", name="Other")(context)
            answers += [context.client.request(method, url, headers=_auth(context)) for method in ("GET", "POST")]
            own_address = _org_check(context, context.template_key)

        with then("they are refused, and the key is unknown in the other Organization"):
            assert_that({answer.status_code for answer in answers}, equal_to({status.HTTP_403_FORBIDDEN}))
            assert_that(own_address.status_code, equal_to(status.HTTP_404_NOT_FOUND))
            assert_that(context.queue.enqueued, equal_to(queued))


def test_an_organization_past_its_budget_can_still_save_and_publish():
    with given(_organization_setup(an_organization_draft())) as context:
        context.complete.side_effect = CompletionError(CompletionFailure.BUDGET_EXCEEDED)

        with when("the check hits the limit"):
            process_queued_check(context)
            body = _org_check(context, context.template_key).json()
            published = context.client.post(
                f"{_org_base(context)}/{context.template_key}/draft/publish", headers=_auth(context)
            )

        with then("it says so and publishing works"):
            assert_that(body, has_entries(status="FAILED", error_code="spend_limit_reached", conflicts=[]))
            assert_that(published.status_code, equal_to(status.HTTP_201_CREATED))


def test_a_deleted_template_leaves_no_check_behind():
    with given(_organization_setup(an_organization_draft())) as context:
        context.client.post(f"{_org_base(context)}/{context.template_key}/draft/publish", headers=_auth(context))

        with when("the Template is deleted"):
            deleted = context.client.delete(f"{_org_base(context)}/{context.template_key}", headers=_auth(context))

        with then("its check is gone"):
            assert_that(deleted.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that(template_check_rows(context), empty())


def _delete_organization(context):
    return context.client.delete(f"/api/v1/organizations/{context.organization.id}", headers=_auth(context))


def test_deleting_an_organization_deletes_its_key_and_keeps_the_platforms():
    with given(_organization_setup(an_organization_draft())) as context:
        process_queued_check(context)
        context.injector.get(TemplateCheckKeys).key_for(None, [])

        with when("the Organization is deleted"):
            deleted = _delete_organization(context)

        with then("LiteLLM was told to delete its key, and only the platform's is stored"):
            assert_that(deleted.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            context.litellm.delete_key.assert_any_call(hashlib.sha256(ORGANIZATION_KEY.encode()).hexdigest())
            assert_that([key.organization_id for key in stored_keys(context)], equal_to([None]))
            assert_that(template_check_rows(context), empty())


def _pending_revocations(context):
    with Session(context.postgres_delegate.engine) as session:
        return [row.key_hash for row in session.exec(select(MemoryKeyRevocation)).all()]


def test_a_key_litellm_could_not_delete_with_its_organization_is_deleted_later():
    with given(_organization_setup(an_organization_draft())) as context:
        process_queued_check(context)
        key_hash = hashlib.sha256(ORGANIZATION_KEY.encode()).hexdigest()
        context.litellm.delete_key.return_value = False

        with when("the Organization is deleted while LiteLLM is down, and LiteLLM comes back"):
            deleted = _delete_organization(context)
            waiting = _pending_revocations(context)
            context.litellm.block_key.assert_called_with(key_hash)
            context.litellm.delete_key.reset_mock()
            context.litellm.delete_key.return_value = True
            context.injector.get(OrganizationLlmBudgetService).reconcile_llm_budgets()

        with then("the key was remembered and the retry deleted it"):
            assert_that(deleted.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that(waiting, equal_to([key_hash]))
            context.litellm.delete_key.assert_called_once_with(key_hash)
            assert_that(_pending_revocations(context), empty())


def test_a_first_check_that_starts_during_the_deletion_leaves_no_key(monkeypatch):
    with given(_organization_setup(an_organization_draft())) as context:
        repository = context.injector.get(OrganizationRepository)
        delete = repository.delete_with_event

        def after_a_first_check(*args, **kwargs):
            process_queued_check(context)
            return delete(*args, **kwargs)

        with when("the first check makes the key just before the Organization is deleted"):
            monkeypatch.setattr(repository, "delete_with_event", after_a_first_check)
            deleted = _delete_organization(context)

        with then("that key is deleted too"):
            assert_that(deleted.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            context.litellm.delete_key.assert_called_once_with(hashlib.sha256(ORGANIZATION_KEY.encode()).hexdigest())


def test_a_deletion_waits_for_a_key_that_is_being_made():
    with given(_organization_setup()) as context:
        answers = []
        deletion = threading.Thread(target=lambda: answers.append(_delete_organization(context)))

        def make_key(*_, **__):
            deletion.start()
            deletion.join(BLOCKED_SAVE_WAIT_SECONDS)
            return ORGANIZATION_KEY

        with when("the Organization is deleted while LiteLLM makes its key"):
            context.litellm.generate_service_key.side_effect = make_key
            key = context.injector.get(TemplateCheckKeys).key_for(context.organization.id, [])
            deletion.join(THREAD_TIMEOUT_SECONDS)

        with then("the key was stored first and then deleted"):
            assert_that(key, equal_to(ORGANIZATION_KEY))
            assert_that([answer.status_code for answer in answers], equal_to([status.HTTP_204_NO_CONTENT]))
            context.litellm.delete_key.assert_called_once_with(hashlib.sha256(ORGANIZATION_KEY.encode()).hexdigest())


def _spend_without_an_agent(name, spend):
    def step(context):
        record = CostRecord(
            request_id=f"gen-{name}",
            litellm_key_hash="0" * 64,
            occurred_at=datetime.now(UTC),
            spend=Decimal(spend),
            model="test",
            status="success",
            agent_name=name,
            organization_id=context.organization.id,
        )
        context.injector.get(CostRepository).upsert_many([record])

    return step


def test_the_costs_page_shows_template_checks_beside_agent_memory():
    with given(
        template_checks_api_setup(
            cost_records_are_clean(),
            _spend_without_an_agent("Template checks", "0.25"),
            _spend_without_an_agent("Agent Memory", "0.75"),
        )
    ) as context:
        with when("the Owner reads spending by Agent"):
            response = context.client.get(
                f"/api/v1/organizations/{context.organization.id}/costs/agents", headers=_auth(context)
            )

        with then("each has its own row"):
            assert_that(
                [(row["agent_id"], row["agent_name"], row["spend"]) for row in response.json()],
                equal_to([(None, "Agent Memory", 0.75), (None, "Template checks", 0.25)]),
            )


def test_checks_stop_while_platform_features_may_not_use_the_provider():
    with given(_organization_setup(an_organization_draft())) as context:
        with context.postgres_delegate.engine.begin() as connection:
            connection.execute(text("UPDATE llm_provider_connection SET platform_features = false"))

        with when("a queued check runs and another draft is saved"):
            process_queued_check(context)
            (failed,) = template_check_rows(context)
            shown = _org_check(context, context.template_key).json()
            an_organization_draft()(context)

        with then("nothing is sent, and the new draft shows checks as unavailable"):
            assert_that(failed.error_code, equal_to("model_unavailable"))
            assert_that(shown["status"], equal_to("UNAVAILABLE"))
            assert_that(context.complete.call_count, equal_to(0))
            assert_that(context.queue.enqueued, empty())
            assert_that(_org_check(context, context.template_key).json()["status"], equal_to("UNAVAILABLE"))


def _dismissal(context, method="POST", conflict_id=CONFLICT_ID, base=BASE, key="reports", source="draft"):
    return context.client.request(
        method, f"{base}/{key}/check/dismissals/{conflict_id}?source={source}", headers=_auth(context)
    )


def _dismissed_in(response):
    return [conflict["dismissed"] for conflict in response.json()["conflicts"]]


def _dismissed(context, source="draft"):
    return _dismissed_in(_check(context, source))


def test_a_dismissed_conflict_stays_dismissed_after_the_next_check():
    with given(_setup(a_saved_draft())) as context:
        process_queued_check(context)

        with when("the owner dismisses it, saves another edit, and the model quotes more of the line"):
            answer = _dismissal(context)
            at_once = _dismissed(context)
            the_models_find(FINDING | {"quote": "If nothing changed, reply  HEARTBEAT_OK and stop."})(context)
            _save(context, agents_md=f"{CONFLICTING}\nBe brief.")
            process_queued_check(context)

        with then("it is dismissed at once and after the new check, and the row says who did it"):
            assert_that(answer.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that((at_once, _dismissed(context)), equal_to(([True], [True])))
            (row,) = dismissal_rows(context)
            assert_that(row.dismissed_by, equal_to(context.user.id))


def test_a_dismissal_covers_the_same_line_once_published():
    with given(_setup(a_saved_draft())) as context:
        process_queued_check(context)

        with when("a dismissed draft is published"):
            _dismissal(context)
            context.client.post(f"{BASE}/reports/draft/publish", headers=_auth(context))

        with then("the published Template shows it dismissed"):
            assert_that(_dismissed(context, "published"), equal_to([True]))


def test_rewording_the_line_ends_its_dismissal():
    with given(_setup(a_saved_draft())) as context:
        process_queued_check(context)
        _dismissal(context)

        with when("the line is reworded and later put back"):
            _save(context, agents_md="If nothing changed, reply HEARTBEAT_OK.")
            after_rewording = dismissal_rows(context)
            _save(context)
            while context.queue.enqueued:
                process_queued_check(context)

        with then("the warning is open again"):
            assert_that(after_rewording, empty())
            assert_that(_dismissed(context), equal_to([False]))


def test_a_dismissal_covers_only_its_own_rule_and_file():
    with given(_setup(a_saved_draft(agents_md=CONFLICTING, soul_md=CONFLICTING))) as context:
        the_models_find(FINDING, FINDING | {"rule": "plain-replies"}, FINDING | {"file": "soul.md"})(context)
        process_queued_check(context)

        with when("one of three conflicts with the same quote is dismissed"):
            _dismissal(context)

        with then("the same quote under another rule and in another file stays open"):
            conflicts = _check(context).json()["conflicts"]
            assert_that(conflicts, has_length(3))
            assert_that([c["id"] for c in conflicts if c["dismissed"]], equal_to([CONFLICT_ID]))


def test_undo_opens_the_conflict_again_and_repeating_either_changes_nothing():
    with given(_setup(a_saved_draft())) as context:
        process_queued_check(context)

        with when("the conflict is dismissed twice and then undone twice"):
            dismissed = [_dismissal(context).status_code for _ in range(2)]
            rows = dismissal_rows(context)
            undone = [_dismissal(context, "DELETE").status_code for _ in range(2)]

        with then("one row was saved, and it is gone"):
            assert_that({*dismissed, *undone}, equal_to({status.HTTP_204_NO_CONTENT}))
            assert_that(rows, has_length(1))
            assert_that(dismissal_rows(context), empty())
            assert_that(_dismissed(context), equal_to([False]))


def test_a_conflict_that_is_not_in_the_result_cannot_be_dismissed():
    with given(_setup(a_saved_draft())) as context:
        with when("it is dismissed before the check ran, by a wrong id, and for a missing Template"):
            before = _dismissal(context)
            process_queued_check(context)
            answers = [
                before,
                _dismissal(context, conflict_id="nope"),
                _dismissal(context, "DELETE", conflict_id="nope"),
                _dismissal(context, key="nobody"),
                _dismissal(context, source="published"),
            ]

        with then("each is not found and nothing is saved"):
            assert_that({answer.status_code for answer in answers}, equal_to({status.HTTP_404_NOT_FOUND}))
            assert_that(dismissal_rows(context), empty())


def test_a_discarded_draft_takes_its_dismissals_with_it():
    with given(_setup(a_saved_draft())) as context:
        process_queued_check(context)
        _dismissal(context)

        with when("the draft is discarded and the published text has no such line"):
            context.client.delete(f"{BASE}/reports/draft", headers=_auth(context))

        with then("the dismissal is gone"):
            assert_that(dismissal_rows(context), empty())


def test_dismissing_a_built_in_templates_conflict_is_for_platform_administrators():
    with given(template_checks_api_setup(there_is_a_published_template(), the_models_find())) as context:
        with when("an Organization Owner tries"):
            answers = [_dismissal(context, method, source="published") for method in ("POST", "DELETE")]

        with then("both are refused"):
            assert_that({answer.status_code for answer in answers}, equal_to({status.HTTP_403_FORBIDDEN}))


def test_one_owners_dismissal_leaves_the_others_alone():
    with given(_organization_setup()) as context:
        context.client.post(f"{_org_base(context)}/reports/draft", headers=_auth(context))
        context.client.post(f"{_org_base(context)}/reports/draft/publish", headers=_auth(context))
        process_queued_check(context)

        with when("the Organization dismisses the conflict in its copy, and the platform checks the same text"):
            answer = _dismissal(context, base=_org_base(context), source="published")
            own = _org_check(context, "reports", "published").json()["conflicts"]
            a_platform_admin_without_membership()(context)
            _start(context, "published")
            process_queued_check(context)

        with then("only the Organization's is dismissed"):
            assert_that(answer.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that([conflict["dismissed"] for conflict in own], equal_to([True]))
            assert_that(_dismissed(context, "published"), equal_to([False]))


def test_members_and_other_organizations_cannot_dismiss_or_undo():
    with given(_organization_setup(an_organization_draft())) as context:
        process_queued_check(context)
        base = _org_base(context)
        _dismissal(context, base=base, key=context.template_key)
        the_caller_is_another_member(OrganizationRole.MEMBER)(context)

        with when("a Member tries, and then the Owner of another Organization"):
            answers = [
                _dismissal(context, method, base=base, key=context.template_key) for method in ("POST", "DELETE")
            ]
            context.organization = None
            there_is_an_organization_with_user_and_access_token(email="owner@other.example", name="Other")(context)
            answers += [
                _dismissal(context, method, base=base, key=context.template_key) for method in ("POST", "DELETE")
            ]
            own_address = _dismissal(context, "DELETE", base=_org_base(context), key=context.template_key)

        with then("they are refused and the dismissal stays"):
            assert_that({answer.status_code for answer in answers}, equal_to({status.HTTP_403_FORBIDDEN}))
            assert_that(own_address.status_code, equal_to(status.HTTP_404_NOT_FOUND))
            assert_that(dismissal_rows(context), has_length(1))


@pytest.mark.parametrize("deleted", ["template", "organization"])
def test_dismissals_go_with_their_template_and_organization(deleted):
    with given(_organization_setup(an_organization_draft())) as context:
        process_queued_check(context)
        _dismissal(context, base=_org_base(context), key=context.template_key)
        context.client.post(f"{_org_base(context)}/{context.template_key}/draft/publish", headers=_auth(context))
        saved = dismissal_rows(context)

        with when("the owner deletes it"):
            if deleted == "template":
                context.client.delete(f"{_org_base(context)}/{context.template_key}", headers=_auth(context))
            else:
                _delete_organization(context)

        with then("nothing is left"):
            assert_that(saved, has_length(1))
            assert_that(dismissal_rows(context), empty())


def _agent_draft(context, agent_id=None):
    agent_id = agent_id or context.agent.id
    return f"/api/v1/organizations/{context.organization.id}/agents/{agent_id}/configuration/draft"


def _agent_check(context, agent_id=None):
    return context.client.get(f"{_agent_draft(context, agent_id)}/check", headers=_auth(context))


def _agent_dismissal(context, method="POST"):
    return context.client.request(
        method, f"{_agent_draft(context)}/check/dismissals/{CONFLICT_ID}", headers=_auth(context)
    )


def _start_agent_draft(context, agent_id=None):
    response = context.client.post(_agent_draft(context, agent_id), headers=_auth(context))
    assert response.status_code == status.HTTP_201_CREATED, response.text
    return response.json()


def _save_agent_draft(context, draft, **files):
    response = context.client.patch(
        _agent_draft(context), json={"expected_updated_at": draft["updated_at"], **files}, headers=_auth(context)
    )
    assert response.status_code == status.HTTP_200_OK, response.text
    return response.json()


def an_agent_draft(context):
    context.draft = _start_agent_draft(context)


def _agent_setup(*steps):
    return template_checks_api_setup(
        the_models_find(FINDING), there_is_an_agent(agents_md=CONFLICTING), an_agent_draft, *steps
    )


def test_an_agents_own_draft_is_checked_on_the_organizations_key():
    with given(_agent_setup()) as context:
        with then("starting the draft queued a check"):
            assert_that(_agent_check(context).json(), has_entries(status="QUEUED", conflicts=[]))

        with when("the worker runs it"):
            process_queued_check(context)

        with then("the conflict is shown, paid for by the Organization, and stored for that Agent"):
            (conflict,) = _agent_check(context).json()["conflicts"]
            assert_that(conflict, has_entries(id=CONFLICT_ID, file="AGENTS.md", first_line=4, dismissed=False))
            assert_that({call.args[0] for call in context.complete.call_args_list}, equal_to({ORGANIZATION_KEY}))
            (row,) = template_check_rows(context)
            assert_that((row.organization_id, row.agent_id), equal_to((context.organization.id, context.agent.id)))

        with when("the line is fixed and saved, then another field, then the draft is opened again"):
            the_models_find()(context)
            fixed = _save_agent_draft(context, context.draft, agents_md="Post the weekly numbers.")
            _save_agent_draft(context, fixed, description="For the weekly report")
            _start_agent_draft(context)

        with then("only the new text is checked, once"):
            assert_that(context.queue.enqueued, has_length(1))
            process_queued_check(context)
            assert_that(_agent_check(context).json(), has_entries(status="SUCCEEDED", conflicts=[]))
            assert_that(template_check_rows(context), has_length(1))


def test_an_edit_through_the_connector_is_checked():
    with given(_agent_setup()) as context:
        process_queued_check(context)

        with when("a connected assistant edits the draft"):
            context.injector.get(AgentService).edit_agent_override(
                context.agent.id,
                AgentOverrideEdit(
                    draft_updated_at=datetime.fromisoformat(context.draft["updated_at"]), agents_md="Newest text."
                ),
                CurrentUserContext(user=context.user, current_user_organization=context.organization_user),
            )

        with then("the new text is queued"):
            assert_that(context.queue.enqueued, has_length(1))
            assert_that(_agent_check(context).json()["status"], equal_to("QUEUED"))


def test_an_agents_check_can_be_started_again_and_needs_a_draft():
    with given(_agent_setup()) as context:
        context.injector.get(TemplateCheckRepository).fail(
            context.queue.enqueued.pop(), TemplateCheckError.INTERNAL_ERROR
        )

        with when("the owner tries again"):
            again = context.client.post(f"{_agent_draft(context)}/check", headers=_auth(context))

        with then("it is queued"):
            assert_that(again.status_code, equal_to(status.HTTP_202_ACCEPTED))
            assert_that(again.json()["status"], equal_to("QUEUED"))

        with when("the Agent has no draft"):
            there_is_an_agent(name="No draft")(context)
            missing = [
                _agent_check(context),
                context.client.post(f"{_agent_draft(context)}/check", headers=_auth(context)),
                _agent_dismissal(context),
                _agent_dismissal(context, "DELETE"),
            ]

        with then("there is nothing to check"):
            assert_that({answer.status_code for answer in missing}, equal_to({status.HTTP_404_NOT_FOUND}))


def test_agents_and_the_shared_template_keep_their_own_checks_and_dismissals():
    with given(_agent_setup()) as context:
        shared_key = context.draft["source_template_key"]
        created = context.client.post(
            f"/api/v1/organizations/{context.organization.id}/agents",
            json={"name": "Second", "template_key": shared_key},
            headers=_auth(context),
        )
        assert created.status_code == status.HTTP_201_CREATED, created.text
        second_id = created.json()["id"]
        _start_agent_draft(context, second_id)
        context.client.post(f"{_org_base(context)}/{shared_key}/check?source=published", headers=_auth(context))
        while context.queue.enqueued:
            process_queued_check(context)

        with when("the first Agent's conflict is dismissed"):
            dismissed = _agent_dismissal(context)

        with then("the second Agent and the Template they share still show it as open"):
            assert_that(dismissed.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that(_dismissed_in(_agent_check(context)), equal_to([True]))
            assert_that(_dismissed_in(_agent_check(context, second_id)), equal_to([False]))
            assert_that(_dismissed_in(_org_check(context, shared_key, "published")), equal_to([False]))

        with when("the shared Template is changed and published"):
            shared_draft = f"{_org_base(context)}/{shared_key}/draft"
            answers = [
                context.client.post(shared_draft, headers=_auth(context)),
                context.client.patch(shared_draft, json={"agents_md": "Be brief."}, headers=_auth(context)),
                context.client.post(f"{shared_draft}/publish", headers=_auth(context)),
            ]

        with then("the first Agent keeps its result and its dismissal"):
            assert_that([answer.status_code for answer in answers], equal_to([201, 200, 201]))
            assert_that(_dismissed_in(_agent_check(context)), equal_to([True]))

        with when("the first Agent's own line is changed"):
            _save_agent_draft(context, context.draft, agents_md="Post the weekly numbers.")

        with then("only its dismissal ends, and the second Agent keeps its result"):
            assert_that(dismissal_rows(context), empty())
            assert_that(_dismissed_in(_agent_check(context, second_id)), equal_to([False]))


def test_a_check_still_waiting_when_the_agents_draft_is_published_is_finished():
    with given(_agent_setup()) as context:
        with when("the draft is published before the worker starts, and a new one is made from it"):
            published = context.client.post(
                f"{_agent_draft(context)}/publish",
                json={"expected_updated_at": context.draft["updated_at"]},
                headers=_auth(context),
            )
            process_queued_check(context)
            _start_agent_draft(context)

        with then("the new draft shows the result without another check"):
            assert_that(published.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(context.queue.enqueued, empty())
            assert_that(_agent_check(context).json(), has_entries(status="SUCCEEDED", conflicts=has_length(1)))


def test_a_dismissal_survives_publishing_and_a_new_draft_from_it():
    with given(_agent_setup()) as context:
        process_queued_check(context)
        _agent_dismissal(context)

        with when("the draft is published, applied and a new one started from the same text"):
            published = context.client.post(
                f"{_agent_draft(context)}/publish",
                json={"expected_updated_at": context.draft["updated_at"]},
                headers=_auth(context),
            )
            _start_agent_draft(context)

        with then("nothing is checked again and the conflict is still dismissed"):
            assert_that(published.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(context.queue.enqueued, empty())
            assert_that([c["dismissed"] for c in _agent_check(context).json()["conflicts"]], equal_to([True]))

        with when("the dismissal is undone"):
            undone = _agent_dismissal(context, "DELETE")

        with then("it is open again"):
            assert_that(undone.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that([c["dismissed"] for c in _agent_check(context).json()["conflicts"]], equal_to([False]))


@pytest.mark.parametrize(
    ("role_id", "refused"),
    [
        (None, status.HTTP_404_NOT_FOUND),
        (AGENT_VIEWER_ROLE_ID, status.HTTP_403_FORBIDDEN),
        (AGENT_EDITOR_ROLE_ID, None),
    ],
)
def test_an_agents_check_is_for_people_who_may_edit_that_agent(role_id, refused):
    with given(_agent_setup()) as context:
        process_queued_check(context)
        the_caller_is_another_member(OrganizationRole.MEMBER)(context)
        if role_id is not None:
            there_is_agent_access(access_role_id=role_id)(context)

        with when("the Member uses every route"):
            answers = [
                _agent_check(context),
                context.client.post(f"{_agent_draft(context)}/check", headers=_auth(context)),
                _agent_dismissal(context),
                _agent_dismissal(context, "DELETE"),
            ]

        with then("only someone who may edit the Agent gets through"):
            expected = [refused] * 4 if refused else [200, 202, 204, 204]
            assert_that([answer.status_code for answer in answers], equal_to(expected))


def test_another_organization_cannot_reach_an_agents_check():
    with given(_agent_setup()) as context:
        process_queued_check(context)
        theirs = _agent_draft(context)
        context.organization = None
        there_is_an_organization_with_user_and_access_token(email="owner@other.example", name="Other")(context)

        with when("its Owner tries both addresses"):
            answers = [
                context.client.request(method, f"{base}/check{path}", headers=_auth(context))
                for base in (theirs, _agent_draft(context))
                for method, path in (
                    ("GET", ""),
                    ("POST", ""),
                    ("POST", f"/dismissals/{CONFLICT_ID}"),
                    ("DELETE", f"/dismissals/{CONFLICT_ID}"),
                )
            ]

        with then("every one is refused"):
            assert_that({answer.status_code for answer in answers[:4]}, equal_to({status.HTTP_403_FORBIDDEN}))
            assert_that({answer.status_code for answer in answers[4:]}, equal_to({status.HTTP_404_NOT_FOUND}))
            assert_that(dismissal_rows(context), empty())
