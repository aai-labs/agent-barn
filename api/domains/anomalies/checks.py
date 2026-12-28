"""Checks the Agents of Organizations where anomaly detection runs.

`main()` is one pass: the `anomaly-checks` job (`api/jobs_app.py`) runs it a few minutes
after each cost sync. Called as
`python -c "from api.domains.anomalies.checks import main; main()"`, not `python -m`,
for the reason the cost sync gives.
"""

import logging

from api.core.utils import create_injector
from api.domains.anomalies.service import AnomalyCheckService

logger = logging.getLogger(__name__)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    summary = create_injector().get(AnomalyCheckService).run_checks()
    # An Agent that failed is logged by the check and retried by the next run. Failing the
    # run would only retry it and check every other Agent again.
    logger.info(
        "Checked %d agents in %d organizations, %d failed",
        summary.agents,
        summary.organizations,
        summary.failures,
    )
