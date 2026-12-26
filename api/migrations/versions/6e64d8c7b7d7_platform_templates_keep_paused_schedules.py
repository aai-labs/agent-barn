"""Publish platform template versions whose startup check leaves paused and removed jobs alone.

Code Reviewer, Documentation Agent, Email Reminder and Scrum Master re-create their scheduled
jobs on every start. A person can now pause or remove one from the Agent's Schedules panel, so
each startup check lists paused jobs too, never resumes one, and skips any job named in the
Agent's `REMOVED-SCHEDULES.md`. Copies each latest version with that paragraph added after its
job list and inserts it as the next version with the same required Skill Versions. A template is
left alone unless its job list is present and the paragraph is not, so an edited or absent
lineage is not touched. Pinned Agents keep their version, and the downgrade leaves the published
versions in place. See docs/features/agent-schedules.md.

Revision ID: 6e64d8c7b7d7
Revises: 45d01cdfea6f
Create Date: 2026-12-16
"""

import datetime
import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "6e64d8c7b7d7"
down_revision: str | Sequence[str] | None = "45d01cdfea6f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KEEP_PAUSED = (
    "Before creating any, list every scheduled job, including paused or disabled ones. A paused job "
    "already exists: leave it paused and never resume or re-enable it. Never create a job named in "
    "`REMOVED-SCHEDULES.md` in your workspace, if that file exists: someone removed it on purpose."
)
# The line each startup check's job list ends with; the paragraph follows it.
JOB_LIST_ENDS: dict[str, str] = {
    "code-reviewer": "- **review-health-scan** — every 3 hours starting at 09:00 operator local time\n",
    "documentation-agent": "- **weekly-digest** — weekly, by default every Monday at 09:00\n",
    "email-reminder": "Create it if missing (creation is idempotent).\n",
    "scrum-master": "- **context-gap** — daily at 09:10 team local time\n",
}
REPLACEMENTS: dict[str, dict[str, list[tuple[str, str]]]] = {
    key: {"boot_md": [(line, f"{line}\n{KEEP_PAUSED}\n")]} for key, line in JOB_LIST_ENDS.items()
}
CONTENT_COLUMNS = (
    "template_name",
    "description",
    "soul_md",
    "identity_md",
    "user_md",
    "tools_md",
    "agents_md",
    "boot_md",
    "bootstrap_md",
    "heartbeat_md",
)


def _replaced(row: sa.Row, fields: dict[str, list[tuple[str, str]]]) -> dict[str, str] | None:
    content = row._mapping
    result: dict[str, str] = {}
    for field, pairs in fields.items():
        text = content[field]
        if KEEP_PAUSED in text:
            return None
        for old, new in pairs:
            if text.count(old) != 1:
                return None
            text = text.replace(old, new)
        result[field] = text
    return result


def _versions(bind: sa.Connection, template_key: str) -> list[sa.Row]:
    columns = ", ".join(("id", "version", *CONTENT_COLUMNS))
    return list(
        bind.execute(
            sa.text(f"SELECT {columns} FROM platform_template WHERE template_key = :key ORDER BY version DESC"),
            {"key": template_key},
        )
    )


def upgrade() -> None:
    bind = op.get_bind()
    now = datetime.datetime.now(datetime.UTC)
    for template_key, fields in REPLACEMENTS.items():
        versions = _versions(bind, template_key)
        if not versions:
            continue
        latest = versions[0]
        replaced = _replaced(latest, fields)
        if replaced is None:
            continue
        content = {column: replaced.get(column, latest._mapping[column]) for column in CONTENT_COLUMNS}
        new_id = uuid.uuid7()
        bind.execute(
            sa.text(
                "INSERT INTO platform_template (id, created_at, updated_at, template_key, version, "
                f"{', '.join(CONTENT_COLUMNS)}) VALUES (:id, :now, :now, :key, :version, "
                f"{', '.join(':' + column for column in CONTENT_COLUMNS)})"
            ),
            {"id": new_id, "now": now, "key": template_key, "version": latest.version + 1, **content},
        )
        skills = bind.execute(
            sa.text("SELECT skill_id, skill_version, group_key FROM platform_template_skill WHERE template_id = :id"),
            {"id": latest.id},
        )
        for skill_id, skill_version, group_key in skills.all():
            bind.execute(
                sa.text(
                    "INSERT INTO platform_template_skill (id, created_at, updated_at, template_id, skill_id, "
                    "skill_version, group_key) VALUES (:id, :now, :now, :template_id, :skill_id, "
                    ":skill_version, :group_key)"
                ),
                {
                    "id": uuid.uuid7(),
                    "now": now,
                    "template_id": new_id,
                    "skill_id": skill_id,
                    "skill_version": skill_version,
                    "group_key": group_key,
                },
            )


def downgrade() -> None:
    """Keeps every published version."""
