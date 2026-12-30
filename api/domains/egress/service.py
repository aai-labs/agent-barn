from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from injector import inject, singleton

from api.domains.auth.models import CurrentUserContext
from api.domains.egress.models import (
    AgentToRestartRead,
    DestinationRead,
    DestinationsRead,
    NetworkAccessRead,
    NetworkAccessUpdate,
)
from api.domains.egress.repository import EgressRepository
from api.domains.events import EventDeliveryDispatcher, resolve_actor_identity
from api.domains.organizations.lookup import OrganizationLookupService
from api.domains.rbac.catalog import PermissionKey
from api.domains.rbac.policy import PermissionPolicy

READ_DENIED_DETAIL = "You don't have permission to view network access in this organization."
MANAGE_DENIED_DETAIL = "You don't have permission to change network access in this organization."
DESTINATION_WINDOW = timedelta(days=30)
MAX_DESTINATIONS = 500


@inject
@singleton
@dataclass
class EgressService:
    """An Organization's network access mode and where its Agents connect.

    Only Organization Owners and Admins, who see every Agent, hold `egress.read` and `egress.manage`.
    """

    repository: EgressRepository
    permission_policy: PermissionPolicy
    organization_lookup: OrganizationLookupService
    event_delivery_dispatcher: EventDeliveryDispatcher

    def get_network_access(self, organization_id: UUID, context: CurrentUserContext) -> NetworkAccessRead:
        self.permission_policy.require(context, organization_id, PermissionKey.EGRESS_READ, detail=READ_DENIED_DETAIL)
        return self._network_access(organization_id, context)

    def update_network_access(
        self, organization_id: UUID, data: NetworkAccessUpdate, context: CurrentUserContext
    ) -> NetworkAccessRead:
        """Running Agents keep the mode they started in until they restart."""
        self.permission_policy.require(
            context, organization_id, PermissionKey.EGRESS_MANAGE, detail=MANAGE_DENIED_DETAIL
        )
        delivery_ids = self.repository.set_mode_with_event(
            organization_id,
            data.mode,
            actor=resolve_actor_identity(context, organization_id),
            actor_display=context.user.full_name or context.user.email,
            subject_display=self.organization_lookup.get_name(organization_id),
        )
        self.event_delivery_dispatcher.enqueue_immediate(delivery_ids)
        return self._network_access(organization_id, context)

    def list_destinations(self, organization_id: UUID, context: CurrentUserContext) -> DestinationsRead:
        self.permission_policy.require(context, organization_id, PermissionKey.EGRESS_READ, detail=READ_DENIED_DETAIL)
        since = datetime.now(UTC) - DESTINATION_WINDOW
        found = self.repository.destinations(organization_id, since=since, limit=MAX_DESTINATIONS + 1)
        return DestinationsRead(
            since=since,
            truncated=len(found) > MAX_DESTINATIONS,
            items=[DestinationRead.model_validate(destination) for destination in found[:MAX_DESTINATIONS]],
        )

    def _network_access(self, organization_id: UUID, context: CurrentUserContext) -> NetworkAccessRead:
        return NetworkAccessRead(
            mode=self.repository.mode(organization_id),
            can_manage=self.permission_policy.resolve(context, organization_id, PermissionKey.EGRESS_MANAGE)
            is not None,
            agents_to_restart=[
                AgentToRestartRead.model_validate(agent) for agent in self.repository.agents_to_restart(organization_id)
            ],
        )
