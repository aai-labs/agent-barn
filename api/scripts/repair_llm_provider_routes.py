"""Rewrite the LiteLLM routes of every keyed LLM provider connection that LiteLLM lists
differently from its stored models and key, for an operator maintenance task.

Run this inside the target ``agentbarn-api`` pod. The command is dry-run by default.
OpenRouter is skipped.

Example::

    python -m api.scripts.repair_llm_provider_routes --apply
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from api.core.utils import create_injector
from api.domains.llm_providers.service import PlatformLlmProviderService


def run(*, apply: bool) -> int:
    service = create_injector().get(PlatformLlmProviderService)
    repairs = service.repair_routes(apply=apply)
    action = "Would repair" if not apply else "Repaired"
    for repair in repairs:
        if repair.error is not None:
            print(f"FAILED: {repair.slug}: {repair.error}")
        else:
            print(f"{action}: {repair.slug}: {repair.differing} route(s)")
    failed = sum(repair.error is not None for repair in repairs)
    summary = "Dry run complete" if not apply else "Repair complete"
    print(f"{summary}: {len(repairs)} connection(s) checked, {failed} failed.")
    return 1 if failed else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Rewrite the routes; omit for a dry run.")
    args = parser.parse_args(argv)
    return run(apply=args.apply)


if __name__ == "__main__":
    raise SystemExit(main())
