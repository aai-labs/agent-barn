import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from uuid import UUID

from injector import inject, singleton

from api.domains.decisions.service import DecisionService
from api.domains.template_checks.checker import (
    Conflict,
    Message,
    TemplateCheckFailed,
    Verdict,
    find_conflicts,
    judge_state,
)
from api.domains.template_checks.constants import TEMPLATE_CHECK_MODEL
from api.domains.template_checks.keys import TemplateCheckKeys
from api.domains.template_checks.models import TemplateCheckError
from api.domains.template_checks.prompts import JUDGE_QUESTIONS
from api.domains.template_checks.repository import TemplateCheckRepository
from api.domains.template_checks.rules import PlatformRule, platform_rules
from api.domains.template_checks.service import TemplateCheckService
from api.infrastructure.litellm.client import LiteLLMError
from api.infrastructure.litellm.completions import CompletionError, CompletionFailure, LiteLLMCompletionClient
from api.infrastructure.litellm.decisions import DecisionError, YesNoAnswer

logger = logging.getLogger(__name__)

MAX_ANSWER_TOKENS = 16_000
FAILURES = {
    CompletionFailure.BUDGET_EXCEEDED: TemplateCheckError.SPEND_LIMIT_REACHED,
    CompletionFailure.KEY_OR_MODEL_REJECTED: TemplateCheckError.MODEL_UNAVAILABLE,
    CompletionFailure.UNAVAILABLE: TemplateCheckError.MODEL_UNAVAILABLE,
    CompletionFailure.BAD_RESPONSE: TemplateCheckError.MODEL_ERROR,
}


@dataclass
class _Spend:
    costs: list[Decimal] = field(default_factory=list)

    def add(self, cost: Decimal | None) -> None:
        if cost is not None:
            self.costs.append(cost)

    def total(self) -> Decimal | None:
        return sum(self.costs, Decimal(0)) if self.costs else None


@inject
@singleton
@dataclass
class TemplateCheckProcessor:
    repository: TemplateCheckRepository
    checks: TemplateCheckService
    completions: LiteLLMCompletionClient
    decisions: DecisionService
    keys: TemplateCheckKeys

    def process(self, check_id: UUID) -> None:
        check = self.repository.claim(check_id)
        if check is None:
            return
        spend = _Spend()
        try:
            files = self.checks.files_for(check)
            if files is None:
                raise TemplateCheckFailed(TemplateCheckError.INTERRUPTED)
            conflicts = self._find(files, check.organization_id, spend)
        except TemplateCheckFailed as failure:
            logger.info("Template check %s failed: %s", check.id, failure.error.value)
            self.repository.fail(check.id, failure.error, TEMPLATE_CHECK_MODEL, spend.total())
        except Exception as exc:
            logger.error("Template check %s failed unexpectedly: %s", check.id, type(exc).__name__)
            self.repository.fail(check.id, TemplateCheckError.INTERNAL_ERROR, TEMPLATE_CHECK_MODEL, spend.total())
        except BaseException as exc:
            logger.warning("Template check %s interrupted: %s", check.id, type(exc).__name__)
            self.repository.fail(check.id, TemplateCheckError.INTERRUPTED, TEMPLATE_CHECK_MODEL, spend.total())
            raise
        else:
            self.repository.succeed(check.id, conflicts, TEMPLATE_CHECK_MODEL, spend.total())

    def _find(self, files: Mapping[str, str], organization_id: UUID | None, spend: _Spend) -> list[Conflict]:
        if not self.checks.available():
            raise TemplateCheckFailed(TemplateCheckError.MODEL_UNAVAILABLE)
        try:
            api_key = self.keys.key_for(organization_id, [TEMPLATE_CHECK_MODEL, self.decisions.current_model()])
        except LiteLLMError:
            raise TemplateCheckFailed(TemplateCheckError.MODEL_UNAVAILABLE) from None

        def ask(messages: list[Message]) -> str:
            try:
                result = self.completions.complete(
                    api_key, TEMPLATE_CHECK_MODEL, messages, max_tokens=MAX_ANSWER_TOKENS, json_response=True
                )
            except CompletionError as error:
                raise TemplateCheckFailed(FAILURES[error.failure]) from None
            spend.add(result.cost_usd)
            if result.truncated:
                raise TemplateCheckFailed(TemplateCheckError.MODEL_ERROR)
            return result.content

        def judge(conflict: Conflict, rule: PlatformRule, checked: Mapping[str, str]) -> Verdict:
            try:
                result = self.decisions.decide_with_key(api_key, judge_state(conflict, rule, checked), JUDGE_QUESTIONS)
            except DecisionError as error:
                raise TemplateCheckFailed(FAILURES[error.failure]) from None
            spend.add(result.cost_usd)
            answers = {name: answer for name, answer in result.answers.items() if isinstance(answer, YesNoAnswer)}
            return Verdict(**{name: answers[name].probability for name in JUDGE_QUESTIONS})

        return find_conflicts(files, platform_rules(), ask, judge)
