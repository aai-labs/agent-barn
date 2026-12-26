import logging
from collections.abc import Callable

from api.domains.organizations.llm_budget_service import OrganizationLlmBudgetService

logger = logging.getLogger(__name__)


def build_service() -> OrganizationLlmBudgetService:
    from api.core.utils import create_injector

    return create_injector().get(OrganizationLlmBudgetService)


def run(operation: Callable[[OrganizationLlmBudgetService], object]) -> None:
    """Shared entry point for the budget jobs: one pass.

    They keep separate modules because the job registry names each one directly, but the
    bodies were identical apart from the method called.
    """
    logging.basicConfig(level=logging.INFO)
    operation(build_service())
