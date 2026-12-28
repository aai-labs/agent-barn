"""Push each Organization's stored LLM budget onto its LiteLLM team, and each Agent's limit and model list onto its key."""

from api.domains.organizations.llm_budget_cron import run


def main() -> None:
    run(lambda service: service.reconcile_llm_budgets())


if __name__ == "__main__":
    main()
