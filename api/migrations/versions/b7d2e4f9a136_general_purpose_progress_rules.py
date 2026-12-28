"""Publish a General Purpose version that follows the progress rules.

Copies the latest General Purpose version, replaces its line about updates "within about
three minutes" with the progress rules, and inserts it as the next version with the same
required Skill Versions. The template is left alone unless the old line is present, so an
edited or absent lineage is not touched. Pinned Agents keep their version, and the
downgrade leaves the published version in place.

Revision ID: b7d2e4f9a136
Revises: f4a61c8e27d3
Create Date: 2026-12-21
"""

import datetime
import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7d2e4f9a136"
down_revision: str | Sequence[str] | None = "f4a61c8e27d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REPLACEMENTS: dict[str, dict[str, list[tuple[str, str]]]] = {
    "general-purpose": {
        "agents_md": [
            (
                (
                    "For substantial work, briefly say what you are investigating and what result to "
                    "expect. Send an update when a finding changes direction, a blocker appears, or the "
                    "work exceeds the expectation you set; for runs lasting several minutes, aim to update "
                    "within about three minutes when the surface permits. Do not post updates with no new "
                    "information, and do not promise a completion time without evidence."
                ),
                (
                    "For work that will take more than about a minute, post one start message in the chat, "
                    "saying what you are doing and what result to expect. "
                    "After that, post an update only when there is real news, such as a finding that "
                    "changes direction or a blocker, and at most once every 10 minutes. "
                    "Give the result, with its link, in your final reply. Do not promise a completion time "
                    "without evidence."
                ),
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
    """Keeps every published version."""
