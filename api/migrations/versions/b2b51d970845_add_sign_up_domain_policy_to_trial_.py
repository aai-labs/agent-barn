"""Add the sign-up domain policy to the platform trial settings.

Any domain may sign up, as before. The blocklist starts with common free email providers,
written onto a row that already exists; a row saved later takes them from the code's
default, the same list.

Revision ID: b2b51d970845
Revises: 674049c8fbbd
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b2b51d970845"
down_revision = "674049c8fbbd"
branch_labels = None
depends_on = None

# A copy, not an import: a migration keeps the list it shipped with.
_DEFAULT_BLOCKED_DOMAINS = [
    "126.com",
    "139.com",
    "163.com",
    "aol.co.uk",
    "aol.com",
    "att.net",
    "bk.ru",
    "bol.com.br",
    "btinternet.com",
    "comcast.net",
    "duck.com",
    "fastmail.com",
    "foxmail.com",
    "free.fr",
    "gmail.com",
    "gmx.at",
    "gmx.ch",
    "gmx.com",
    "gmx.de",
    "gmx.net",
    "googlemail.com",
    "hey.com",
    "hotmail.co.uk",
    "hotmail.com",
    "hotmail.com.br",
    "hotmail.de",
    "hotmail.es",
    "hotmail.fr",
    "hotmail.it",
    "icloud.com",
    "inbox.ru",
    "interia.pl",
    "laposte.net",
    "libero.it",
    "list.ru",
    "live.co.uk",
    "live.com",
    "live.de",
    "live.fr",
    "mac.com",
    "mail.com",
    "mail.ru",
    "me.com",
    "msn.com",
    "naver.com",
    "orange.fr",
    "outlook.com",
    "outlook.de",
    "outlook.es",
    "outlook.fr",
    "pm.me",
    "privaterelay.appleid.com",
    "proton.me",
    "protonmail.com",
    "qq.com",
    "rediffmail.com",
    "rocketmail.com",
    "sbcglobal.net",
    "seznam.cz",
    "sina.com",
    "t-online.de",
    "tuta.io",
    "tutanota.com",
    "verizon.net",
    "web.de",
    "wp.pl",
    "ya.ru",
    "yahoo.co.in",
    "yahoo.co.jp",
    "yahoo.co.uk",
    "yahoo.com",
    "yahoo.com.br",
    "yahoo.de",
    "yahoo.es",
    "yahoo.fr",
    "yahoo.it",
    "yandex.com",
    "yandex.ru",
    "ymail.com",
    "zoho.com",
    "zohomail.com",
]


def upgrade() -> None:
    op.add_column(
        "platform_trial_settings",
        sa.Column("signup_domain_mode", sa.String(), server_default="any", nullable=False),
    )
    op.create_check_constraint(
        "ck_platform_trial_settings_signup_domain_mode",
        "platform_trial_settings",
        "signup_domain_mode IN ('any', 'blocklist', 'allowlist')",
    )
    op.add_column(
        "platform_trial_settings",
        sa.Column("blocked_domains", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False),
    )
    op.add_column(
        "platform_trial_settings",
        sa.Column("allowed_domains", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False),
    )
    op.add_column(
        "platform_trial_settings",
        sa.Column("refused_domains_may_subscribe", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.get_bind().execute(
        sa.text("UPDATE platform_trial_settings SET blocked_domains = :domains").bindparams(
            sa.bindparam("domains", _DEFAULT_BLOCKED_DOMAINS, type_=postgresql.ARRAY(sa.Text()))
        )
    )


def downgrade() -> None:
    op.drop_column("platform_trial_settings", "refused_domains_may_subscribe")
    op.drop_column("platform_trial_settings", "allowed_domains")
    op.drop_column("platform_trial_settings", "blocked_domains")
    op.drop_constraint("ck_platform_trial_settings_signup_domain_mode", "platform_trial_settings", type_="check")
    op.drop_column("platform_trial_settings", "signup_domain_mode")
