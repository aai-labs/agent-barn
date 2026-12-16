"""Reviews the activity of Agents in Organizations that turned anomaly detection on.

`main()` is one pass: the `activity-review` job (`api/jobs_app.py`) runs it every 15 minutes.
Locally the Compose service of the same name loops with `--watch` until `make jobs-up`
hands the jobs to the worker. Called as
`python -c "from api.domains.anomalies.reviews import main; main()"`, not `python -m`,
for the reason the cost sync gives.
"""

import argparse
import logging
import time

from api.core.utils import create_injector
from api.domains.anomalies.activity_review_service import ActivityReviewService

logger = logging.getLogger(__name__)

WATCH_INTERVAL_SECONDS = 900


def main() -> None:
    parser = argparse.ArgumentParser(description="Review the new activity of every Agent detection runs for.")
    parser.add_argument("--watch", action="store_true", help="Run now and every 15 minutes, for local development.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    service = create_injector().get(ActivityReviewService)
    while True:
        started = time.monotonic()
        try:
            summary = service.run_reviews()
            logger.info(
                "Reviewed %d agents in %d organizations, %d failed",
                summary.agents,
                summary.organizations,
                summary.failures,
            )
            # An Agent that failed is logged and retried by the next pass.
        except Exception:
            if not args.watch:
                raise
            logger.exception("Activity review failed; retrying on the next interval.")
        if not args.watch:
            return
        time.sleep(max(0, WATCH_INTERVAL_SECONDS - (time.monotonic() - started)))
