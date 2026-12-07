"""Whether anomaly detection may run for an Organization, before its own setting is asked.

Two things decide it: a Platform Administrator has it on for the platform, and the
Organization's plan allows it. Unlike other plan features it is asked continuously, not
only when turned on, so detection stops while either says no and resumes when both say yes.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from injector import inject, singleton

from api.domains.anomalies.repository import AnomalyRepository, PlatformAnomalyRepository
from api.domains.usage.guard import UsageAction, UsageGuard


@inject
@singleton
@dataclass
class AnomalyAvailability:
    platform_repository: PlatformAnomalyRepository
    usage: UsageGuard
    repository: AnomalyRepository

    def platform_enabled(self) -> bool:
        return self.platform_repository.read().enabled

    def plan_allows(self, organization_id: UUID) -> bool:
        return self.usage.allows(organization_id, UsageAction.DETECT_ANOMALIES)

    def available(self, organization_id: UUID) -> bool:
        return self.platform_enabled() and self.plan_allows(organization_id)

    def available_organization_ids(self) -> list[UUID]:
        """Every Organization detection may run for; none while it is off for the platform."""
        if not self.platform_enabled():
            return []
        return self.usage.allowed_organization_ids(UsageAction.DETECT_ANOMALIES)

    def on_since(self, organization_id: UUID) -> datetime | None:
        """When detection last came to the Organization, as far as that is recorded: turned
        on for the platform, or turned back on by the Organization. When its Tier came to
        include it is not recorded."""
        platform = self.platform_repository.read()
        turned_on = [
            platform.updated_at if platform.enabled else None,
            self.repository.detection_turned_back_on_at(organization_id),
        ]
        return max((at for at in turned_on if at is not None), default=None)

    def detected_organization_ids(self) -> list[UUID]:
        """Every Organization whose Agents are checked and reviewed: available, and not
        turned off by the Organization itself."""
        turned_off = self.repository.turned_off_organization_ids()
        return [
            organization_id
            for organization_id in self.available_organization_ids()
            if organization_id not in turned_off
        ]
