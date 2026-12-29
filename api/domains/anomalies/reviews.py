"""Reviews the activity of Agents in Organizations that turned anomaly detection on.

`main()` is one pass: the `activity-review` job (`api/jobs_app.py`) runs it every 15 minutes,
locally too once `make jobs-up` starts the engine. Called as
`python -c "from api.domains.anomalies.reviews import main; main()"`, not `python -m`,
for the reason the cost sync gives.
"""

import logging

from api.core.utils import create_injector
from api.domains.anomalies.activity_review_service import ActivityReviewService

logger = logging.getLogger(__name__)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    summary = create_injector().get(ActivityReviewService).run_reviews()
    # An Agent that failed is logged and retried by the next pass.
    logger.info(
        "Reviewed %d agents in %d organizations, %d failed",
        summary.agents,
        summary.organizations,
        summary.failures,
    )
