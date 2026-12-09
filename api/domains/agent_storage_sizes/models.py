"""Agent Storage Sizes: the platform's catalog of the volume sizes an Agent can get.

Kept apart from Agent Sizes because what an Agent stores does not follow its CPU and
memory: an Agent that clones repositories needs a large volume on a small container. A
Platform Administrator keeps the catalog and marks one size the default; nobody types in
custom values. An Agent gets the size its Organization chose for it, or the default
(`is_default`), and its volume only ever grows. See `docs/features/agent-storage-sizes.md`.

A size is whole gibibytes, so the volume an Agent gets is requested as exactly that.
"""

from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict, Field, field_validator
from sqlmodel import Column, SQLModel
from sqlmodel import Field as SqlField

from api.infrastructure.postgres.models import BaseModel

GIB = 1024**3

# A bound no Agent should reach; it only stops a typo from becoming a volume no disk can hold.
MAX_STORAGE_BYTES = 1024 * GIB
MAX_NAME_LENGTH = 64

# The volume every Agent had before sizes existed, seeded by the migration that created the
# table as the default. Kept here for tests; the migration carries its own copy.
STANDARD_STORAGE_SIZE_ID = UUID("00000000-0000-7000-8000-00000000d15c")
STANDARD_STORAGE_SIZE_NAME = "Standard"
STANDARD_STORAGE_BYTES = 1 * GIB

# The settings a change Event can name, in the order a change is recorded.
STORAGE_SIZE_SETTINGS = ("name", "storage_bytes", "enabled", "is_default", "sort_order")


class AgentStorageSize(BaseModel, table=True):
    """One size in the catalog. Exactly one is the default, and the default is always enabled."""

    __tablename__: str = "agent_storage_sizes"
    __table_args__ = (
        sa.CheckConstraint("storage_bytes > 0", name="ck_agent_storage_sizes_storage_positive"),
        sa.CheckConstraint(f"storage_bytes % {GIB} = 0", name="ck_agent_storage_sizes_whole_gibibytes"),
        sa.CheckConstraint("enabled OR NOT is_default", name="ck_agent_storage_sizes_default_enabled"),
        sa.Index("uq_agent_storage_sizes_default", "is_default", unique=True, postgresql_where=sa.text("is_default")),
        # Unique whatever the case, as the service checks; this holds when two saves race.
        sa.Index("uq_agent_storage_sizes_name_lower", sa.text("lower(name)"), unique=True),
    )

    name: str = SqlField(max_length=MAX_NAME_LENGTH)
    # Bytes, 64-bit: the bound above does not fit in 32.
    storage_bytes: int = SqlField(sa_column=Column(sa.BigInteger(), nullable=False))
    enabled: bool = SqlField(default=True)
    is_default: bool = SqlField(default=False)
    sort_order: int = SqlField(default=0)


class OrganizationAgentStorageSize(SQLModel, table=True):
    """A storage size an Organization may choose, beyond the default. No rows: it cannot choose.

    The default is always choosable and never stored here, so changing the default never
    leaves an Organization with a stale allowance.
    """

    __tablename__: str = "organization_agent_storage_sizes"

    organization_id: UUID = SqlField(
        foreign_key="organization.id",
        primary_key=True,
        nullable=False,
        ondelete="CASCADE",
    )
    # Deleting a size withdraws it from every allowed set; Agents on it block the delete.
    agent_storage_size_id: UUID = SqlField(
        foreign_key="agent_storage_sizes.id",
        primary_key=True,
        nullable=False,
        ondelete="CASCADE",
        index=True,
    )


class AgentStorageSizeRead(PydanticBaseModel):
    id: UUID
    name: str
    storage_bytes: int
    enabled: bool
    is_default: bool
    sort_order: int
    created_at: datetime
    updated_at: datetime
    # Live Agents whose stored storage size this is, in one Organization when the list asks.
    agent_count: int = 0
    # On the default only: live Agents that follow it.
    following_agent_count: int = 0


def _name(value: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError("name must not be blank")
    return stripped


def _whole_gibibytes(value: int) -> int:
    if value % GIB:
        raise ValueError("storage must be a whole number of GiB")
    return value


class AgentStorageSizeCreate(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)
    storage_bytes: int = Field(gt=0, le=MAX_STORAGE_BYTES)
    enabled: bool = True
    sort_order: int = Field(default=0, ge=0, le=10_000)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        return _name(value)

    @field_validator("storage_bytes")
    @classmethod
    def _check_storage(cls, value: int) -> int:
        return _whole_gibibytes(value)


class AgentStorageSizeUpdate(PydanticBaseModel):
    """A partial edit. Omitting a field leaves it alone.

    `is_default` only accepts true: making another size the default is how this one stops
    being it, so the catalog always has exactly one.
    """

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=MAX_NAME_LENGTH)
    storage_bytes: int | None = Field(default=None, gt=0, le=MAX_STORAGE_BYTES)
    enabled: bool | None = None
    is_default: bool | None = None
    sort_order: int | None = Field(default=None, ge=0, le=10_000)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str | None) -> str | None:
        return None if value is None else _name(value)

    @field_validator("storage_bytes")
    @classmethod
    def _check_storage(cls, value: int | None) -> int | None:
        return None if value is None else _whole_gibibytes(value)

    @field_validator("is_default")
    @classmethod
    def _only_becomes_default(cls, value: bool | None) -> bool | None:
        if value is False:
            raise ValueError("make another size the default instead")
        return value


class AgentStorageSizeOption(PydanticBaseModel):
    """A storage size as an Organization sees it: what it is called and how much it holds."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    storage_bytes: int
    is_default: bool


class OrganizationAgentStorageSizesRead(PydanticBaseModel):
    """The storage sizes an Organization's Agents may be given: the default, then the enabled
    sizes the platform allowed it. `can_choose` is false when that is only the default."""

    can_choose: bool
    sizes: list[AgentStorageSizeOption]
    # Whether the platform's storage holds an Agent to its size; when false, it can store more.
    sizes_enforced: bool = False


class AgentStorageEnforcementRead(PydanticBaseModel):
    """Whether the platform's storage holds each Agent to its storage size."""

    sizes_enforced: bool


class OrganizationAgentStorageSizesUpdate(PydanticBaseModel):
    """The storage sizes an Organization may choose beyond the default. Empty: it cannot choose."""

    model_config = ConfigDict(extra="forbid")

    agent_storage_size_ids: list[UUID] = Field(max_length=100)


class AgentStorageSizeChoice(PydanticBaseModel):
    """The storage size an Agent should have. None follows the platform default.

    `move_data` confirms that a size smaller than the Agent's volume may move its files to a new
    volume, stopping the Agent while they move. Without it such a size is refused, saying so.
    """

    model_config = ConfigDict(extra="forbid")

    agent_storage_size_id: UUID | None
    move_data: bool = False


def format_gibibytes(storage_bytes: int) -> str:
    """A size the way the product shows it: "20 GiB"."""
    return f"{storage_bytes // GIB} GiB"


def storage_quantity(size: AgentStorageSize) -> str:
    """The size as a volume claim requests it."""
    return f"{size.storage_bytes // GIB}Gi"
