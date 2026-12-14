"""Trial onboarding: the platform's trial settings and what the onboarding flow reads."""

import re
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Self
from uuid import UUID

import sqlalchemy as sa
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator
from sqlmodel import Field as SqlField
from sqlmodel import SQLModel

TRIAL_SETTINGS_SUBJECT_DISPLAY = "Trial settings"
# Bounds no real trial reaches; they only stop a typo from granting a fortune.
MAX_TRIAL_CREDIT_USD = 10_000.0
MAX_TRIAL_AGENT_LIMIT = 50
DEFAULT_TRIAL_AGENT_LIMIT = 1
MAX_ACTIVE_TRIALS_CAP = 100_000
MAX_SIGNUP_DOMAINS = 1_000
MAX_SIGNUP_DOMAIN_ENTRIES = 10 * MAX_SIGNUP_DOMAINS
# Where the blocklist starts: common free email providers. Stored with the settings once
# saved, so Platform Administrators add and remove domains without a release.
DEFAULT_BLOCKED_DOMAINS: tuple[str, ...] = (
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
)
_DOMAIN = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")


class SignupDomainMode(StrEnum):
    """Which email domains may sign up for a trial."""

    ANY = "any"
    # Every domain except those on the blocklist.
    BLOCKLIST = "blocklist"
    # Only domains on the allowlist.
    ALLOWLIST = "allowlist"


def _ascii_domain(domain: str) -> str:
    """The domain lowercased, without a trailing dot, an internationalised one in its
    ASCII (punycode) form, so `bücher.de` and `xn--bcher-kva.de` are the same domain.
    Left as it is when it can't be encoded; it then fails as a domain."""
    domain = domain.strip().lower().removesuffix(".")
    try:
        return domain.encode("idna").decode("ascii")
    except UnicodeError:
        return domain


def _tidy_domains(domains: list[str]) -> list[str]:
    """Each domain once, sorted, in ASCII, without a leading @ or a trailing dot. The
    limit counts distinct domains, so pasting a list twice doesn't trip it."""
    tidy = set()
    for raw in domains:
        domain = _ascii_domain(raw.strip().removeprefix("@"))
        if not _DOMAIN.match(domain):
            raise ValueError(f"{raw!r} is not a domain")
        tidy.add(domain)
    if len(tidy) > MAX_SIGNUP_DOMAINS:
        raise ValueError(f"A list can hold at most {MAX_SIGNUP_DOMAINS:,} domains, not {len(tidy):,}")
    return sorted(tidy)


# Entries as sent, duplicates included: a bound on the work, not the stored limit.
SignupDomains = Annotated[list[str], Field(max_length=MAX_SIGNUP_DOMAIN_ENTRIES), AfterValidator(_tidy_domains)]


def domain_matches(email: str, domains: list[str]) -> bool:
    """Whether the address's domain is one of `domains` or a subdomain of one."""
    domain = _ascii_domain(email.rpartition("@")[2])
    return any(domain == listed or domain.endswith(f".{listed}") for listed in domains)


class PlatformTrialSettings(SQLModel, table=True):
    """The one row of signup settings, created on first save. Without a row, signup is
    disabled. The trial's credit and Agent limit are the Free Tier's, kept on its row."""

    __tablename__: str = "platform_trial_settings"
    __table_args__ = (
        sa.CheckConstraint("id = 1", name="ck_platform_trial_settings_singleton"),
        sa.CheckConstraint("max_active_trials >= 1", name="ck_platform_trial_settings_max_active_trials_positive"),
        sa.CheckConstraint(
            "signup_domain_mode IN ('any', 'blocklist', 'allowlist')",
            name="ck_platform_trial_settings_signup_domain_mode",
        ),
    )
    id: int = SqlField(default=1, primary_key=True)
    self_signup_enabled: bool = SqlField(default=False, sa_column_kwargs={"server_default": "false"})
    # How many Organizations may be on a trial at once, checked at sign-up. None: no cap.
    max_active_trials: int | None = SqlField(default=None, nullable=True)
    signup_domain_mode: str = SqlField(
        default=SignupDomainMode.ANY, sa_column_kwargs={"server_default": SignupDomainMode.ANY.value}
    )
    blocked_domains: list[str] = SqlField(
        default_factory=lambda: list(DEFAULT_BLOCKED_DOMAINS),
        sa_column=sa.Column(sa.ARRAY(sa.Text()), nullable=False, server_default="{}"),
    )
    allowed_domains: list[str] = SqlField(
        default_factory=list, sa_column=sa.Column(sa.ARRAY(sa.Text()), nullable=False, server_default="{}")
    )
    # Whether an address whose domain is refused may still sign up without a trial, to
    # subscribe. Off: it is turned away.
    refused_domains_may_subscribe: bool = SqlField(default=False, sa_column_kwargs={"server_default": "false"})
    updated_at: datetime = SqlField(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False))
    updated_by: UUID | None = SqlField(default=None, foreign_key="user.id", ondelete="SET NULL")


class TrialGrant(SQLModel, table=True):
    """An email address that has had a trial. Kept as a hash, and kept when the account
    is deleted, so signing up again with the same address grants no second trial."""

    __tablename__: str = "trial_grant"
    # SHA-256 hex of the address, lowercased.
    email_hash: str = SqlField(primary_key=True, max_length=64)
    created_at: datetime = SqlField(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False))


class TrialSettingsRead(BaseModel):
    self_signup_enabled: bool = False
    # The Free Tier's one-time credit and Agent limit: what a new trial gets.
    credit_usd: float = 0.0
    agent_limit: int = DEFAULT_TRIAL_AGENT_LIMIT
    # Whether the Free Tier is offered; sign-up grants it, so it is closed without.
    free_tier_offered: bool = False
    # Whether signup can offer a trial (with positive credit) or a paid subscription.
    signup_tier_available: bool = False
    # None: any number of trials may be active at once.
    max_active_trials: int | None = None
    # Organizations on a trial right now, counted against `max_active_trials`.
    active_trials: int = 0
    signup_domain_mode: SignupDomainMode = SignupDomainMode.ANY
    blocked_domains: list[str] = Field(default_factory=lambda: list(DEFAULT_BLOCKED_DOMAINS))
    allowed_domains: list[str] = Field(default_factory=list)
    refused_domains_may_subscribe: bool = False
    # None until the first save.
    updated_at: datetime | None = None

    def domain_allowed(self, email: str) -> bool:
        """Whether the address's domain may have a trial."""
        match self.signup_domain_mode:
            case SignupDomainMode.BLOCKLIST:
                return not domain_matches(email, self.blocked_domains)
            case SignupDomainMode.ALLOWLIST:
                return domain_matches(email, self.allowed_domains)
            case _:
                return True


TrialSettingValue = bool | float | int | str | list[str] | None


class TrialSettingsUpdate(BaseModel):
    """Omitting a setting leaves it as it is. `max_active_trials: null` removes the cap;
    every other setting always has a value (an empty list clears a domain list)."""

    model_config = ConfigDict(extra="forbid")
    self_signup_enabled: bool | None = None
    credit_usd: float | None = Field(default=None, ge=0, le=MAX_TRIAL_CREDIT_USD, allow_inf_nan=False)
    agent_limit: int | None = Field(default=None, ge=1, le=MAX_TRIAL_AGENT_LIMIT)
    max_active_trials: int | None = Field(default=None, ge=1, le=MAX_ACTIVE_TRIALS_CAP)
    signup_domain_mode: SignupDomainMode | None = None
    blocked_domains: SignupDomains | None = None
    allowed_domains: SignupDomains | None = None
    refused_domains_may_subscribe: bool | None = None

    @model_validator(mode="after")
    def _required_settings_keep_a_value(self) -> Self:
        for setting in sorted(self.model_fields_set - {"max_active_trials"}):
            if getattr(self, setting) is None:
                raise ValueError(f"{setting} can't be removed")
        return self

    def changes(self) -> dict[str, TrialSettingValue]:
        """The settings this update sets, a removed cap included."""
        return self.model_dump(include=self.model_fields_set)


class OnboardingRead(BaseModel):
    """Where the signed-in user stands in trial onboarding.

    `required` is false for anyone without a trial Organization of their own, and for
    everyone who already finished; the UI sends them straight to the dashboard.
    """

    required: bool
    completed_at: datetime | None = None
    organization_id: UUID | None = None
    credit_usd: float | None = None
    agent_id: UUID | None = None
    agent_name: str | None = None
    # The Agent's lifecycle status, as the Agents API reports it.
    agent_status: str | None = None
    connection_id: UUID | None = None
    # The shared bot the user chats with their Agent through.
    telegram_bot_username: str | None = None
