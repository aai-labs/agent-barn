from dataclasses import dataclass
from uuid import UUID

from injector import inject, singleton

from api.domains.agent_storage_sizes.models import AgentStorageSize, AgentStorageSizeOption
from api.domains.agent_storage_sizes.repository import AgentStorageSizeRepository


class MissingDefaultAgentStorageSize(RuntimeError):
    """The catalog has no default size. The migration that created it seeds one, and the
    default can be neither disabled nor deleted, so this means the data was changed by hand."""


@dataclass(frozen=True)
class AgentStorageSizeCatalog:
    """Every size at one moment, so a list of Agents resolves theirs without a query each."""

    sizes: dict[UUID, AgentStorageSize]
    default: AgentStorageSize

    def resolve(self, agent_storage_size_id: UUID | None) -> AgentStorageSize:
        if agent_storage_size_id is not None and agent_storage_size_id in self.sizes:
            return self.sizes[agent_storage_size_id]
        return self.default


@inject
@singleton
@dataclass
class AgentStorageSizeLookupService:
    """Read-only storage size resolution for other domains, chiefly provisioning and Agent reads.

    Imports nothing but the repository, so AgentService can inject it without an import
    cycle. Mirrors AgentSizeLookupService.
    """

    repository: AgentStorageSizeRepository

    def resolve(self, agent_storage_size_id: UUID | None = None) -> AgentStorageSize:
        """The storage size an Agent gets: the one its Organization chose, or the default.

        A chosen size that was later disabled or withdrawn from the Organization still
        applies: those only stop it being chosen again.
        """
        if agent_storage_size_id is not None:
            size = self.repository.get(agent_storage_size_id)
            if size is not None:
                return size
        default = self.repository.get_default()
        if default is None:
            raise MissingDefaultAgentStorageSize("The Agent Storage Size catalog has no default size")
        return default

    def catalog(self) -> AgentStorageSizeCatalog:
        sizes = {size.id: size for size in self.repository.list_all()}
        default = next((size for size in sizes.values() if size.is_default), None)
        if default is None:
            raise MissingDefaultAgentStorageSize("The Agent Storage Size catalog has no default size")
        return AgentStorageSizeCatalog(sizes=sizes, default=default)

    def choosable(self, organization_id: UUID) -> list[AgentStorageSize]:
        """The sizes an Organization's Agents may be given: the default first, then the
        enabled sizes the platform allowed it, in catalog order."""
        allowed = self.repository.allowed_size_ids(organization_id)
        sizes = self.repository.list_all()
        default = next((size for size in sizes if size.is_default), None)
        if default is None:
            raise MissingDefaultAgentStorageSize("The Agent Storage Size catalog has no default size")
        return [default] + [size for size in sizes if size.id in allowed and size.enabled and not size.is_default]


def to_option(size: AgentStorageSize) -> AgentStorageSizeOption:
    return AgentStorageSizeOption.model_validate(size, from_attributes=True)
