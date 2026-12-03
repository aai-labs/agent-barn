"""Store the chosen decision model as a slug

Revision ID: 870d30e44441
Revises: d6d200ac64d0
Create Date: 2026-12-03

`platform_decision_settings.model` held a name from `DECISION_MODELS`, which is gone; it now holds
the model as `{connection slug}/{model id}`. The saved name becomes the slug it mapped to: by
`DECISION_MODELS` when it is set while this runs, laid over the default map, else by the default
map. A value already shaped as a slug is kept. Any other name stops the upgrade with nothing
written, so the deployment sets `DECISION_MODELS` as it was and runs it again.

The downgrade turns a slug back into its name, a name from `DECISION_MODELS` before a default one,
and any other model into `jev`, the name that answered by default.
"""

import json
import os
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


def _configured() -> dict[str, str]:
    configured = os.environ.get("DECISION_MODELS", "")
    return json.loads(configured) if configured else {}


def _chosen() -> str | None:
    return op.get_bind().execute(sa.text(f"SELECT model FROM {_TABLE} WHERE id = 1")).scalar_one_or_none()


def _save(model: str) -> None:
    op.execute(sa.text(f"UPDATE {_TABLE} SET model = :model WHERE id = 1").bindparams(model=model))


def upgrade() -> None:
    chosen = _chosen()
    if chosen is None or "/" in chosen:
        return
    slugs = {**_SLUGS, **_configured()}
    if chosen not in slugs:
        raise RuntimeError(
            f"The saved decision model {chosen!r} is not a name in DECISION_MODELS. "
            "Set DECISION_MODELS as it was and run the migration again."
        )
    _save(slugs[chosen])


def downgrade() -> None:
    chosen = _chosen()
    if chosen is None:
        return
    names: dict[str, str] = {}
    for name, slug in [*_configured().items(), *_SLUGS.items()]:
        names.setdefault(slug, name)
    _save(names.get(chosen, _DEFAULT_NAME))
