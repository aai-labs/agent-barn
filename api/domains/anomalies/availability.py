"""Whether anomaly detection may run for an Organization, before its own setting is asked.

Two things decide it: a Platform Administrator has it on for the platform, and the
Organization's plan allows it. Unlike other plan features it is asked continuously, not
only when turned on, so detection stops while either says no and resumes when both say yes.
"""

from dataclasses import dataclass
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

    def detected_organization_ids(self) -> list[UUID]:
        """Every Organization whose Agents are checked and reviewed: available, and not
        turned off by the Organization itself."""
        turned_off = self.repository.turned_off_organization_ids()
        return [
            organization_id
            for organization_id in self.available_organization_ids()
            if organization_id not in turned_off
        ]
