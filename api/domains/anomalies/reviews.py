"""Reviews the activity of Agents in Organizations that turned anomaly detection on.

Run every minute by the `activity-review` Deployment, and locally by the Compose service
of the same name, both with `--watch`; without it, one pass. Called as
`python -c "from api.domains.anomalies.reviews import main; main()"`, not `python -m`,
for the reason the cost sync gives.

A long-running loop rather than a CronJob: a Job a minute would start 1,440 pods a day.
It touches a heartbeat file when it starts, after each Agent and after each pass, which
the Deployment's liveness probe reads: a pass over many Agents can take minutes.
"""

import argparse
import logging
import time
from pathlib import Path

from api.core.utils import create_injector
from api.domains.anomalies.activity_review_service import ActivityReviewService

logger = logging.getLogger(__name__)

WATCH_INTERVAL_SECONDS = 60
HEARTBEAT = Path("/tmp/activity-review-heartbeat")


def main() -> None:
    parser = argparse.ArgumentParser(description="Review the new activity of every Agent detection runs for.")
    parser.add_argument("--watch", action="store_true", help="Run now and every minute.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    service = create_injector().get(ActivityReviewService)
    if args.watch:
        HEARTBEAT.touch()
    while True:
        started = time.monotonic()
        try:
            summary = service.run_reviews(heartbeat=HEARTBEAT.touch) if args.watch else service.run_reviews()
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
        HEARTBEAT.touch()
        time.sleep(max(0, WATCH_INTERVAL_SECONDS - (time.monotonic() - started)))
