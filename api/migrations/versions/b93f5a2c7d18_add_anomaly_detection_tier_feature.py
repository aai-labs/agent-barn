"""Let Tiers allow anomaly detection.

Revision ID: b93f5a2c7d18
Revises: a71c3e5d9b24

`anomaly_detection` joins the features a Tier may allow. Every Tier but Free and none gets
it, so Organizations that could turn detection on before still can; Free and trial
Organizations, which run on Free's terms, cannot.
"""

import json

import sqlalchemy as sa
from alembic import op

revision = "b93f5a2c7d18"
down_revision = "a71c3e5d9b24"
branch_labels = None
depends_on = None

_FEATURE = "anomaly_detection"
# The order the API keeps features in: the new one sits before `priority_support`.
_AFTER = "priority_support"


def _set_features(connection, tier_id, features: list[str]) -> None:
    connection.execute(
        sa.text("UPDATE tier SET features = CAST(:features AS jsonb) WHERE id = :id"),
        {"features": json.dumps(features), "id": tier_id},
    )


def upgrade():
    connection = op.get_bind()
    tiers = connection.execute(sa.text("SELECT id, features FROM tier WHERE key NOT IN ('free', 'none')")).all()
    for tier_id, features in tiers:
        if _FEATURE in features:
            continue
        at = features.index(_AFTER) if _AFTER in features else len(features)
        _set_features(connection, tier_id, [*features[:at], _FEATURE, *features[at:]])


def downgrade():
    connection = op.get_bind()
    for tier_id, features in connection.execute(sa.text("SELECT id, features FROM tier")).all():
        if _FEATURE in features:
            _set_features(connection, tier_id, [feature for feature in features if feature != _FEATURE])
