"""Store the chosen decision model as a slug

Revision ID: 870d30e44441
Revises: d6d200ac64d0
Create Date: 2026-12-03

`platform_decision_settings.model` held a name from `DECISION_MODELS`, which is gone; it now holds
the model as `{connection slug}/{model id}`. The two names that could be saved become the slugs
they mapped to by default.

The downgrade turns those two slugs back into their names, and any other model into `jev`, the
name that answered by default.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "870d30e44441"
down_revision: str | Sequence[str] | None = "d6d200ac64d0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "platform_decision_settings"
_SLUGS = {"jev": "openrouter/typesafe/jev-1.14", "openai": "openrouter/openai/gpt-6-luna-decisions"}
_DEFAULT_NAME = "jev"


def upgrade() -> None:
    for name, slug in _SLUGS.items():
        op.execute(sa.text(f"UPDATE {_TABLE} SET model = :slug WHERE model = :name").bindparams(slug=slug, name=name))


def downgrade() -> None:
    op.execute(
        sa.text(f"UPDATE {_TABLE} SET model = :name WHERE model NOT IN :slugs")
        .bindparams(sa.bindparam("slugs", expanding=True))
        .bindparams(name=_DEFAULT_NAME, slugs=list(_SLUGS.values()))
    )
    for name, slug in _SLUGS.items():
        op.execute(sa.text(f"UPDATE {_TABLE} SET model = :name WHERE model = :slug").bindparams(name=name, slug=slug))
