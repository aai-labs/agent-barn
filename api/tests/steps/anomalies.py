from datetime import UTC, datetime

from sqlmodel import Session

from api.domains.anomalies.models import PlatformAnomalySettings


def anomaly_detection_is_on_for_the_platform():
    """As after a Platform Administrator turned it on; it is off on a clean database."""

    def step(context):
        with Session(context.postgres_delegate.engine) as session:
            session.merge(PlatformAnomalySettings(id=1, enabled=True, updated_at=datetime.now(UTC)))
            session.commit()

    return step
