"""Count anomaly settings an Organization never chose as on.

Revision ID: c4e81d07a6f3
Revises: b93f5a2c7d18

An Organization's detection is now on unless it turned it off. Until now a settings row
could say off without anyone having chosen that: changing only the alerts created the row
with detection at its old default. Those rows are set on. A row whose Organization ever
changed detection (it recorded `organization.anomaly_detection.changed`, which is kept)
is left as it is, since off there was a choice.
"""

import sqlalchemy as sa
from alembic import op

revision = "c4e81d07a6f3"
down_revision = "b93f5a2c7d18"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        sa.text(
            "UPDATE organization_anomaly_settings AS settings SET enabled = true"
            " WHERE settings.enabled = false AND NOT EXISTS ("
            "SELECT 1 FROM event_outbox_message AS event"
            " WHERE event.organization_id = settings.organization_id"
            " AND event.event_name = 'organization.anomaly_detection.changed')"
        )
    )


def downgrade():
    # Which rows were changed is not kept, and off was the default they came from.
    pass
