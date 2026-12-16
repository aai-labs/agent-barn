"""Ends subscription periods that have run out and applies holds whose choosing time is up.

`main()` is one pass: the `tier-sweep` job (`api/jobs_app.py`) runs it. Called as `python -c "from api.domains.subscriptions.sweep import main; main()"`,
not `python -m`, for the reason the cost sync gives.
"""

import logging

from api.domains.subscriptions.service import SubscriptionService

logger = logging.getLogger(__name__)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    from api.core.utils import create_injector

    create_injector().get(SubscriptionService).sweep()
