"""The last leftover report of each namespace, kept so the environment health page can show the
ConfigMaps and Secrets it found: the page lists the other kinds itself, but may not list these.
See docs/features/agents.md#leftover-report."""

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field as SqlField
from sqlmodel import SQLModel

# A Kubernetes namespace name is a DNS-1123 label: at most 63 characters.
NAMESPACE_MAX_LENGTH = 63


class AgentLeftoverReport(SQLModel, table=True):
    """One row per namespace, replaced by each pass. `agents` holds every Agent the pass judged
    anything but live: `{"agent_id", "verdict", "kinds"}`."""

    __tablename__: str = "agent_leftover_report"
    namespace: str = SqlField(primary_key=True, max_length=NAMESPACE_MAX_LENGTH)
    ran_at: datetime = SqlField(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False))
    agents: list[dict[str, Any]] = SqlField(sa_column=sa.Column(JSONB, nullable=False))
