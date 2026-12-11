"""Publish platform template versions that describe schedules in plain words.

Copies the latest Documentation Agent and Email Reminder versions, replaces their cron
expressions with plain-language schedules, and inserts each as the next version with the
same required Skill Versions. A template is left alone unless every old line is present,
so an edited or absent lineage is not touched. Pinned Agents keep their version.

Revision ID: 49fac0fd2987
Revises: e7a3c9b1d5f2
Create Date: 2026-12-11
"""

import datetime
import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "49fac0fd2987"
down_revision: str | Sequence[str] | None = "e7a3c9b1d5f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REPLACEMENTS: dict[str, dict[str, list[tuple[str, str]]]] = {
    "documentation-agent": {
        "agents_md": [
            (
                "1. **doc-scan** — daily (`0 6 * * *`); task:",
                "1. **doc-scan** — daily at 06:00; task:",
            ),
            (
                (
                    "2. **weekly-digest** — weekly on the team's chosen day/time, default Monday 09:00 "
                    "(`0 9 * * MON`); task:"
                ),
                (
                    "2. **weekly-digest** — weekly on the team's chosen day and time, by default every "
                    "Monday at 09:00; task:"
                ),
            ),
        ],
        "boot_md": [
            (
                (
                    "- **doc-scan** — daily (`0 6 * * *`)\n"
                    "- **weekly-digest** — weekly, default Monday 09:00 (`0 9 * * MON`)\n"
                ),
                "- **doc-scan** — daily at 06:00\n- **weekly-digest** — weekly, by default every Monday at 09:00\n",
            ),
        ],
    },
    "email-reminder": {
        "agents_md": [
            (
                "- `hourly` → `0 * * * *`\n- `4h` → `0 */4 * * *`\n- `daily` → `0 9 * * *`\n",
                "- `hourly` → every hour\n- `4h` → every 4 hours\n- `daily` → every day at 09:00\n",
            ),
        ],
    },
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
        for old, new in pairs:
            if old not in text:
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
    bind = op.get_bind()
    for template_key, fields in REPLACEMENTS.items():
        versions = _versions(bind, template_key)
        if len(versions) < 2:
            continue
        latest, previous = versions[0], versions[1]
        replaced = _replaced(previous, fields)
        if replaced is None or latest.version != previous.version + 1:
            continue
        expected = {column: replaced.get(column, previous._mapping[column]) for column in CONTENT_COLUMNS}
        if any(latest._mapping[column] != value for column, value in expected.items()):
            continue
        pinned = bind.execute(
            sa.text("SELECT 1 FROM agent WHERE platform_template_id = :id LIMIT 1"), {"id": latest.id}
        ).first()
        if pinned is not None:
            continue
        bind.execute(sa.text("DELETE FROM platform_template_skill WHERE template_id = :id"), {"id": latest.id})
        bind.execute(sa.text("DELETE FROM platform_template WHERE id = :id"), {"id": latest.id})
