"""Add the decision model's review of every tool call and message

Revision ID: c5a1e7d3b9f2
Revises: b3f1c7a2d940
Create Date: 2026-11-29

Every minute, the decision model reviews each opted-in Agent's new tool calls and
messages. One it finds concerning is recorded as a RISKY_ACTIVITY Anomaly naming the
tool call or message, with an excerpt whose secrets are masked. Each Agent's review
reads by insertion time from its own cursors, apart from the check's, and keeps the
tool calls it read while still running until their results are in.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "c5a1e7d3b9f2"
down_revision: str | Sequence[str] | None = "b3f1c7a2d940"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SIGNALS = (
    "LLM_TOKENS_PER_HOUR",
    "LLM_CALLS_PER_HOUR",
    "TOOL_CALLS_PER_HOUR",
    "TOOL_ERROR_RATE",
    "LLM_ERROR_RATE",
    "WRITES_PER_HOUR",
    "LLM_TOKENS_CAP",
    "LLM_CALLS_CAP",
    "NEW_TOOL",
    "NEW_INTEGRATION",
    "NEW_INTEGRATION_ACTION",
    "NEW_DESTINATION",
)
_RISKY_ACTIVITY = "RISKY_ACTIVITY"
_KINDS = ("TOOL_CALL", "INBOUND_MESSAGE", "OUTBOUND_MESSAGE")


def _check_in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(f"'{value}'" for value in values)})"


def upgrade() -> None:
    op.add_column(
        "agent_anomaly_state", sa.Column("tool_calls_reviewed_through", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "agent_anomaly_state", sa.Column("messages_reviewed_through", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("agent_anomaly_state", sa.Column("tool_calls_reviewed_through_id", sa.Uuid(), nullable=True))
    op.add_column("agent_anomaly_state", sa.Column("messages_reviewed_through_id", sa.Uuid(), nullable=True))
    op.add_column("agent_anomaly_state", sa.Column("tool_calls_awaiting_result", JSONB(), nullable=True))
    op.add_column("agent_anomaly", sa.Column("activity_kind", sa.String(length=32), nullable=True))
    op.add_column("agent_anomaly", sa.Column("activity_id", sa.Uuid(), nullable=True))
    op.add_column("agent_anomaly", sa.Column("activity_excerpt", sa.Text(), nullable=True))
    op.drop_constraint("check_agent_anomaly_signal", "agent_anomaly", type_="check")
    op.create_check_constraint(
        "check_agent_anomaly_signal", "agent_anomaly", _check_in("signal", (*_SIGNALS, _RISKY_ACTIVITY))
    )
    op.create_check_constraint("check_agent_anomaly_activity_kind", "agent_anomaly", _check_in("activity_kind", _KINDS))
    op.create_check_constraint(
        "check_agent_anomaly_activity_named",
        "agent_anomaly",
        f"(signal = '{_RISKY_ACTIVITY}') = (activity_kind IS NOT NULL)",
    )
    op.create_check_constraint(
        "check_agent_anomaly_activity_complete",
        "agent_anomaly",
        "(activity_kind IS NULL) = (activity_id IS NULL) AND (activity_id IS NULL) = (activity_excerpt IS NULL)",
    )


def downgrade() -> None:
    # Risky activity cannot be told without the columns it is recorded in.
    op.execute(f"DELETE FROM agent_anomaly WHERE signal = '{_RISKY_ACTIVITY}'")
    op.drop_constraint("check_agent_anomaly_activity_complete", "agent_anomaly", type_="check")
    op.drop_constraint("check_agent_anomaly_activity_named", "agent_anomaly", type_="check")
    op.drop_constraint("check_agent_anomaly_activity_kind", "agent_anomaly", type_="check")
    op.drop_constraint("check_agent_anomaly_signal", "agent_anomaly", type_="check")
    op.create_check_constraint("check_agent_anomaly_signal", "agent_anomaly", _check_in("signal", _SIGNALS))
    for column in ("activity_excerpt", "activity_id", "activity_kind"):
        op.drop_column("agent_anomaly", column)
    op.drop_column("agent_anomaly_state", "tool_calls_awaiting_result")
    op.drop_column("agent_anomaly_state", "messages_reviewed_through_id")
    op.drop_column("agent_anomaly_state", "tool_calls_reviewed_through_id")
    op.drop_column("agent_anomaly_state", "messages_reviewed_through")
    op.drop_column("agent_anomaly_state", "tool_calls_reviewed_through")
