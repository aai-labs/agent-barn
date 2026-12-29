from datetime import datetime
from typing import Annotated
from uuid import UUID, uuid7

from fastapi import Query
from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict, EmailStr, StringConstraints
from sqlalchemy import Column, DateTime, Index
from sqlmodel import Field

from api.domains.organizations.models import PlatformOrganizationRead
from api.domains.users.organization_users.models import (
    OrganizationRole,
    OrganizationUserRead,
    PlatformOrganizationUserRead,
)
from api.infrastructure.postgres.models import BaseModel


class User(BaseModel, table=True):
    __tablename__: str = "user"
    __table_args__ = (
        Index("ix_user_email", "email", unique=True),
        Index("ix_user_is_platform_admin", "is_platform_admin"),
        Index("ix_user_google_sub", "google_sub", unique=True),
    )

    email: EmailStr = Field()
    full_name: str | None = None
    hashed_password: str
    is_platform_admin: bool = Field(default=False, sa_column_kwargs={"server_default": "false"})
    # Reads the Platform Usage page and nothing else on the platform; never writes there.
    is_platform_viewer: bool = Field(default=False, sa_column_kwargs={"server_default": "false"})
    security_stamp: str = Field(default_factory=lambda: uuid7().hex)
    email_verified_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=True))
    # Google's stable account id ("sub"), set the first time the user signs in with Google.
    # Matched before the email, since a Google account's address can change.
    google_sub: str | None = Field(default=None, nullable=True, max_length=255)
    # When the user signed themselves up. NULL for everyone a Platform Administrator or an
    # Organization brought in. Self-signed-up users don't create further Organizations.
    signed_up_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=True))
    # When a Platform Administrator ended this user's trial. Until then a self-signed-up
    # user creates no Organizations, even after deleting the trial.
    trial_ended_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=True))
    # When a Platform Administrator set this account up (or it became one). Only such
    # accounts create Organizations on the platform's renewing limit; everyone else's,
    # self-signed-up or invited by an Organization, run on credit.
    platform_provisioned_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    # When the user finished trial onboarding. NULL for everyone who never went through it.
    onboarding_completed_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )


class UserCreate(PydanticBaseModel):
    email: EmailStr
    full_name: str | None = None


class UserCreatePlatformAdmin(UserCreate):
    is_platform_admin: bool = True


class UserRead(BaseModel):
    full_name: str | None = None
    email: str
    is_platform_admin: bool
    is_platform_viewer: bool = False
    email_verified_at: datetime | None = None
    # Set for users who signed themselves up; they don't create further Organizations.
    signed_up_at: datetime | None = None
    trial_ended_at: datetime | None = None
    organization_users: list[OrganizationUserRead] | None = None


class PlatformUserRead(UserRead):
    """Platform View user read model with allowlisted membership organizations."""

    organization_users: list[PlatformOrganizationUserRead] | None = None


class PlatformUserCreate(PydanticBaseModel):
    model_config = {"extra": "forbid"}

    email: EmailStr
    full_name: (
        Annotated[
            str,
            StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
        ]
        | None
    ) = None
    organization_name: (
        Annotated[
            str,
            StringConstraints(strip_whitespace=True, min_length=3, max_length=255),
        ]
        | None
    ) = None


class PlatformUserCreateResult(PydanticBaseModel):
    user: PlatformUserRead
    organization: PlatformOrganizationRead
    invite_link: str


class PlatformUserInviteResult(PydanticBaseModel):
    invite_link: str


class PlatformPrivilegeUpdate(PydanticBaseModel):
    is_platform_admin: bool
    reason: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=1000),
    ]


class PlatformViewerUpdate(PydanticBaseModel):
    is_platform_viewer: bool
    reason: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=1000),
    ]


class UserUpdate(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    ]


class UserPasswordChange(PydanticBaseModel):
    old_password: str
    new_password: str


class UserFilter(PydanticBaseModel):
    search: str | None = None
    organization_roles: list[OrganizationRole] | None = Query(default=None)
    user_ids: list[UUID] | None = None


def get_user_filter(
    search: str | None = None,
    organization_roles: list[OrganizationRole] | None = Query(default=None),
) -> UserFilter:
    return UserFilter(search=search, organization_roles=organization_roles)
