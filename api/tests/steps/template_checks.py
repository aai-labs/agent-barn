from typing import Any
from uuid import UUID

from injector import Module, provider, singleton
from sqlmodel import Session, col, select

from api.domains.template_checks.models import TemplateCheck, TemplateCheckDismissal, TemplateCheckKey
from api.domains.template_checks.processor import TemplateCheckProcessor
from api.domains.template_checks.transport import TemplateCheckQueue
from api.infrastructure.litellm.client import LiteLLMClient
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector, set_env_variable
from api.tests.steps.agent import TEST_ENCRYPTION_KEY, MockK8sModule, MockLiteLLMModule, use_org_for_auth
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token

PLATFORM_KEY = "sk-platform-test"
ORGANIZATION_KEY = "sk-organization-test"


class RecordingTemplateCheckQueue(TemplateCheckQueue):
    def __init__(self) -> None:
        self.enqueued: list[UUID] = []
        self.unavailable = False

    def enqueue(self, check_id: UUID) -> None:
        if self.unavailable:
            raise ConnectionError("broker unavailable")
        self.enqueued.append(check_id)


class RecordingTemplateCheckQueueModule(Module):
    def __init__(self) -> None:
        self.queue = RecordingTemplateCheckQueue()

    @provider
    @singleton
    def provide_queue(self) -> TemplateCheckQueue:
        return self.queue


def template_checks_api_setup(*steps: Any, litellm_url: str = "http://litellm:4000") -> list[Any]:
    queue_module = RecordingTemplateCheckQueueModule()

    def remember_queue_and_litellm(context: Any) -> None:
        context.queue = queue_module.queue
        context.litellm = context.injector.get(LiteLLMClient)
        context.litellm.generate_service_key.side_effect = lambda *_, team_id=None: (
            ORGANIZATION_KEY if team_id else PLATFORM_KEY
        )

    return [
        set_env_variable(
            {
                "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
                "LITELLM_BASE_URL": litellm_url,
                "LITELLM_SECRET_NAME": "litellm",
                "OPENROUTER_API_KEY": "sk-or-test",
                "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            }
        ),
        prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule(), queue_module]),
        prepare_api_server(),
        create_test_client(),
        database_repo_is_ready(),
        database_is_clean(),
        there_is_an_organization_with_user_and_access_token(),
        use_org_for_auth(),
        remember_queue_and_litellm,
        *steps,
    ]


def template_check_rows(context: Any) -> list[TemplateCheck]:
    with Session(context.postgres_delegate.engine) as session:
        return list(session.exec(select(TemplateCheck).order_by(col(TemplateCheck.created_at))).all())


def dismissal_rows(context: Any) -> list[TemplateCheckDismissal]:
    with Session(context.postgres_delegate.engine) as session:
        return list(session.exec(select(TemplateCheckDismissal)).all())


def stored_keys(context: Any) -> list[TemplateCheckKey]:
    with Session(context.postgres_delegate.engine) as session:
        return list(session.exec(select(TemplateCheckKey)).all())


def process_queued_check(context: Any) -> None:
    context.injector.get(TemplateCheckProcessor).process(context.queue.enqueued.pop(0))
