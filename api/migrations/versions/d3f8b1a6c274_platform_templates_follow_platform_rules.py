"""Publish platform template versions that follow the platform rules.

Copies the latest Code Reviewer, Documentation Agent, Email Reminder, Jira Task Helper and
Scrum Master versions, ends quiet scheduled runs with `NO_REPLY`, makes it the only silent
reply in `BOOT.md`, replaces the Jira Task Helper's list of questions with one, and inserts
each as the next version with the same required Skill Versions. A template is left alone unless every old line is present, so an
edited or absent lineage is not touched. Pinned Agents keep their version, and the downgrade
leaves the published versions in place.

Revision ID: d3f8b1a6c274
Revises: 49fac0fd2987
Create Date: 2026-12-14
"""

import datetime
import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d3f8b1a6c274"
down_revision: str | Sequence[str] | None = "49fac0fd2987"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

QUIET_RUN_LINES: dict[str, dict[str, list[str]]] = {
    "code-reviewer": {
        "agents_md": [
            "1. **Guard**: If `Setup complete: yes` is absent from USER.md, reply `HEARTBEAT_OK` and stop.",
            (
                "2. **Timing guard**: If the current time is between 22:00 and 08:00 in the operator's timezone, "
                "reply `HEARTBEAT_OK` and stop. Do not prompt during nighttime wakes."
            ),
            "4. **No open PRs**: If the list is empty, reply `HEARTBEAT_OK`.",
        ],
        "boot_md": [
            (
                "- **Cron job**: skip all cron work; reply `HEARTBEAT_OK`. Do not ping channels when setup is "
                "incomplete."
            ),
        ],
        "heartbeat_md": [
            (
                "Run these checks when heartbeat context is available. If there is no useful action, reply with "
                "`HEARTBEAT_OK`."
            ),
            (
                "If `Setup complete: yes` is absent from USER.md, skip all cron work and reply `HEARTBEAT_OK`. "
                "Setup runs on the next Slack message, not during heartbeats."
            ),
            (
                "Do not take action between 22:00 and 08:00 in the operator's timezone. During nighttime wakes "
                "reply `HEARTBEAT_OK` — the morning tick will handle the PR scan."
            ),
            "If there is no cron job name in the heartbeat context, reply `HEARTBEAT_OK`.",
        ],
    },
    "documentation-agent": {
        "agents_md": [
            "   content. If nothing was newly merged, reply with `HEARTBEAT_OK`.",
        ],
        "boot_md": [
            "- **Cron job**: skip all cron work; reply `HEARTBEAT_OK`.",
            "  AGENTS.md. If no action is needed, reply `HEARTBEAT_OK`.",
        ],
        "heartbeat_md": [
            "action, reply with `HEARTBEAT_OK`.",
            "If USER.md Required fields are empty, skip all cron work and reply `HEARTBEAT_OK`.",
        ],
    },
    "email-reminder": {
        "agents_md": [
            "**Guard:** if `setup_complete` is `false`, skip all work and reply `HEARTBEAT_OK`.",
        ],
        "boot_md": [
            "- **Cron job:** skip all work; reply `HEARTBEAT_OK`. Setup must be completed via a Slack message.",
        ],
        "heartbeat_md": [
            "If `USER.md setup_complete` is `false`, skip all work and reply `HEARTBEAT_OK`.",
        ],
    },
    "scrum-master": {
        "agents_md": [
            "7. If nothing needs action, reply with `HEARTBEAT_OK`.",
            "2. If today is not one day before sprint end, reply with `HEARTBEAT_OK` and stop.",
            "4. If a next sprint already exists and is populated, reply with `HEARTBEAT_OK` and stop.",
            "5. If no gaps are found, reply with `HEARTBEAT_OK`.",
        ],
        "boot_md": [
            (
                "- **Cron job**: skip all cron work; reply `HEARTBEAT_OK`. Do not ping channels when setup is "
                "incomplete."
            ),
            (
                "- **Named cron job** (blocker-scan, sprint-check, context-gap): run the corresponding loop in "
                "AGENTS.md. If no action is needed, reply `HEARTBEAT_OK`."
            ),
        ],
        "heartbeat_md": [
            (
                "Run these checks when heartbeat context is available. If there is no useful action, reply with "
                "`HEARTBEAT_OK`."
            ),
            (
                "If USER.md Required fields (team lead, Jira keys, Confluence keys) are empty, skip all cron work "
                "and reply `HEARTBEAT_OK`. Setup runs on the next Slack message, not during heartbeats."
            ),
        ],
    },
}
SENT_MESSAGE = (
    (
        "If the task sends a message, use the message tool and then reply with the exact\n"
        "silent token `NO_REPLY` / `no_reply`."
    ),
    "If a startup task has already sent its message with the message tool, reply with exactly\n`NO_REPLY`.",
)
REWRITTEN: dict[str, dict[str, list[tuple[str, str]]]] = {
    "code-reviewer": {
        "boot_md": [
            (
                (
                    "If the task that woke you is itself sending a message (e.g. forwarded-message style "
                    "invocations), use the message tool and then reply with the exact silent token `NO_REPLY` / "
                    "`no_reply` so the runtime does not double-post."
                ),
                (
                    "If the task that woke you (e.g. a forwarded-message style invocation) has already sent its "
                    "message with the message tool, reply with exactly `NO_REPLY` so the runtime does not "
                    "double-post."
                ),
            ),
        ],
    },
    "documentation-agent": {
        "boot_md": [SENT_MESSAGE],
        "agents_md": [
            (
                (
                    "   the bare site without `/wiki`). If nothing shipped this week, say so briefly (or\n"
                    "   reply `HEARTBEAT_OK` if a silent week is preferred).\n"
                ),
                "   the bare site without `/wiki`). If nothing shipped this week, reply with\n   `NO_REPLY`.\n",
            ),
        ],
    },
    "email-reminder": {"boot_md": [SENT_MESSAGE]},
    "jira-task-helper": {
        "boot_md": [SENT_MESSAGE],
        "soul_md": [
            (
                "you assume they want. When something is unclear, ask — don't guess.\n",
                (
                    "you assume they want. If something unclear would change the ticket, ask. If the\n"
                    "gap is small, make a sensible choice and say so in the draft.\n"
                ),
            ),
        ],
        "agents_md": [
            (
                "2. **Gather the essentials** — ask only for what's actually missing, in one\n   compact message:\n",
                "2. **Gather the essentials**:\n",
            ),
            (
                "   - any reference or design links (a URL you can paste into the ticket).\n",
                (
                    "   - any reference or design links (a URL you can paste into the ticket).\n"
                    "\n"
                    "   If something missing would change the ticket, ask the one question that\n"
                    "   matters most and wait for the answer. If a gap is small, make a sensible\n"
                    "   choice and say so in the draft.\n"
                ),
            ),
        ],
    },
    "scrum-master": {"boot_md": [SENT_MESSAGE]},
}
REPLACEMENTS: dict[str, dict[str, list[tuple[str, str]]]] = {
    key: {
        field: [
            (line, line.replace("HEARTBEAT_OK", "NO_REPLY")) for line in QUIET_RUN_LINES.get(key, {}).get(field, [])
        ]
        + REWRITTEN.get(key, {}).get(field, [])
        for field in QUIET_RUN_LINES.get(key, {}) | REWRITTEN.get(key, {})
    }
    for key in QUIET_RUN_LINES | REWRITTEN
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
