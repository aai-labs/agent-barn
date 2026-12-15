import hashlib
import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from injector import inject, singleton

from api.core.config import Config
from api.domains.agents.authorization import AgentAuthorization
from api.domains.agents.models import AgentTemplateOverrideDraft, AgentTemplateOverrideVersion
from api.domains.agents.override_repository import AgentOverrideRepository
from api.domains.auth.models import CurrentUserContext
from api.domains.llm_providers.access import connection_slug
from api.domains.llm_providers.lookup import LlmProviderAccessLookup
from api.domains.rbac.catalog import PermissionKey
from api.domains.rbac.policy import PermissionPolicy
from api.domains.template_checks.checker import input_hash
from api.domains.template_checks.constants import TEMPLATE_CHECK_MODEL
from api.domains.template_checks.models import (
    TemplateCheck,
    TemplateCheckDismissal,
    TemplateCheckError,
    TemplateCheckRead,
    TemplateCheckSource,
    TemplateCheckState,
    TemplateCheckStatus,
    TemplateConflictRead,
    TemplateOwner,
)
from api.domains.template_checks.repository import TemplateCheckRepository
from api.domains.template_checks.rules import platform_rules
from api.domains.template_checks.transport import TemplateCheckQueue
from api.domains.templates.models import AgentTemplate, AgentTemplateDraft, PlatformTemplate, PlatformTemplateDraft
from api.domains.templates.repository import TemplateRepository

logger = logging.getLogger(__name__)

TEMPLATE_FILES = ("soul", "identity", "user", "tools", "agents", "boot", "bootstrap", "heartbeat")

type CheckedTemplate = (
    PlatformTemplate
    | PlatformTemplateDraft
    | AgentTemplate
    | AgentTemplateDraft
    | AgentTemplateOverrideDraft
    | AgentTemplateOverrideVersion
)


def template_files(template: CheckedTemplate) -> dict[str, str]:
    return {f"{name}.md": getattr(template, f"{name}_md") for name in TEMPLATE_FILES}


@inject
@singleton
@dataclass
class TemplateCheckService:
    repository: TemplateCheckRepository
    templates: TemplateRepository
    queue: TemplateCheckQueue
    llm_provider_access: LlmProviderAccessLookup
    permission_policy: PermissionPolicy
    agent_authorization: AgentAuthorization
    agent_overrides: AgentOverrideRepository
    config: Config

    def check_changed_text(
        self,
        template_key: str,
        source: TemplateCheckSource,
        organization_id: UUID | None = None,
        agent_id: UUID | None = None,
    ) -> None:
        owner = TemplateOwner(organization_id, template_key, agent_id)
        try:
            available = self.available()
            with self.repository.locked(owner):
                template = self._find(owner, source)
                if template is not None and available:
                    self._queue(owner, input_hash(template_files(template)))
                self._drop_superseded(owner)
        except Exception:
            logger.exception("Could not queue the check of Template %s", template_key)

    def forget_removed_text(self, template_key: str, organization_id: UUID | None = None) -> None:
        owner = TemplateOwner(organization_id, template_key)
        try:
            with self.repository.locked(owner):
                self._drop_superseded(owner)
        except Exception:
            logger.exception("Could not remove old checks of Template %s", template_key)

    def start(self, owner: TemplateOwner, source: TemplateCheckSource) -> TemplateCheckRead:
        self._require(owner, source)
        if not self.available():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="No model is available for checking Templates.",
            )
        with self.repository.locked(owner):
            template = self._require(owner, source)
            self._queue(owner, input_hash(template_files(template)))
        return self.read(owner, source)

    def read(self, owner: TemplateOwner, source: TemplateCheckSource) -> TemplateCheckRead:
        template = self._require(owner, source)
        check = self.repository.find(owner, input_hash(template_files(template)))
        if check is not None and check.status == TemplateCheckStatus.SUCCEEDED:
            return _read(check, self.repository.dismissals(owner))
        if not self.available():
            return TemplateCheckRead(status=TemplateCheckState.UNAVAILABLE)
        return _read(check) if check is not None else TemplateCheckRead(status=TemplateCheckState.NOT_CHECKED)

    def dismiss(
        self, owner: TemplateOwner, source: TemplateCheckSource, conflict_id: str, context: CurrentUserContext
    ) -> None:
        with self.repository.locked(owner):
            conflict = self._require_conflict(owner, source, conflict_id)
            if _matching(conflict, self.repository.dismissals(owner)):
                return
            self.repository.save_dismissal(
                TemplateCheckDismissal(
                    organization_id=owner.organization_id,
                    agent_id=owner.agent_id,
                    template_key=owner.template_key,
                    file=conflict["file"],
                    rule_id=conflict["rule_id"],
                    quote=conflict["quote"],
                    dismissed_by=context.user.id,
                )
            )

    def undo_dismissal(self, owner: TemplateOwner, source: TemplateCheckSource, conflict_id: str) -> None:
        with self.repository.locked(owner):
            conflict = self._require_conflict(owner, source, conflict_id)
            matching = _matching(conflict, self.repository.dismissals(owner))
            self.repository.delete_dismissals([dismissal.id for dismissal in matching])

    def managed_by_organization(self, template_key: str, context: CurrentUserContext) -> TemplateOwner:
        organization_id = context.require_current_user_organization().organization_id
        self.permission_policy.require_organization(context, organization_id, PermissionKey.TEMPLATE_MANAGE)
        return TemplateOwner(organization_id, template_key)

    def managed_by_agent(self, agent_id: UUID, context: CurrentUserContext) -> TemplateOwner:
        agent = self.agent_authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        draft = self.agent_overrides.get_draft(agent.id, agent.organization_id)
        if draft is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"No Override Draft for agent {agent_id}")
        return TemplateOwner(agent.organization_id, draft.source_template_key, agent.id)

    def files_for(self, check: TemplateCheck) -> Mapping[str, str] | None:
        owner = TemplateOwner(check.organization_id, check.template_key, check.agent_id)
        templates: list[CheckedTemplate | None] = [self._find(owner, source) for source in TemplateCheckSource]
        if check.organization_id is not None and check.agent_id is not None:
            templates += self.agent_overrides.get_versions(check.agent_id, check.organization_id)[:1]
        for template in templates:
            if template is not None:
                files = template_files(template)
                if input_hash(files) == check.input_hash:
                    return files
        return None

    def available(self) -> bool:
        slug = connection_slug(TEMPLATE_CHECK_MODEL)
        return bool(self.config.litellm_base_url) and any(
            connection.slug == slug and connection.platform_features
            for connection, _ in self.llm_provider_access.live_models()
        )

    def _find(self, owner: TemplateOwner, source: TemplateCheckSource) -> CheckedTemplate | None:
        drafted = source == TemplateCheckSource.DRAFT
        if owner.organization_id is None:
            if drafted:
                return self.templates.get_draft(owner.template_key)
            return self.templates.get_latest_platform_template(owner.template_key)
        if owner.agent_id is not None:
            return self.agent_overrides.get_draft(owner.agent_id, owner.organization_id) if drafted else None
        if drafted:
            return self.templates.get_org_draft(owner.organization_id, owner.template_key)
        return self.templates.get_latest_org_template(owner.organization_id, owner.template_key)

    def _require(self, owner: TemplateOwner, source: TemplateCheckSource) -> CheckedTemplate:
        template = self._find(owner, source)
        if template is None:
            missing = (
                f"No draft for {owner.template_key}"
                if source == TemplateCheckSource.DRAFT
                else f"Template {owner.template_key} not found"
            )
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=missing)
        return template

    def _require_conflict(self, owner: TemplateOwner, source: TemplateCheckSource, conflict_id: str) -> dict[str, Any]:
        template = self._require(owner, source)
        check = self.repository.find(owner, input_hash(template_files(template)))
        if check is not None and check.status == TemplateCheckStatus.SUCCEEDED:
            for conflict in check.conflicts:
                if _conflict_id(conflict) == conflict_id:
                    return conflict
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conflict not found")

    def _queue(self, owner: TemplateOwner, checked_hash: str) -> None:
        check_id = self.repository.queue(owner, checked_hash)
        if check_id is None:
            return
        try:
            self.queue.enqueue(check_id)
        except Exception as exc:
            logger.warning("Template check %s could not be queued: %s", check_id, type(exc).__name__)
            self.repository.fail(check_id, TemplateCheckError.ENQUEUE_FAILED)

    def _drop_superseded(self, owner: TemplateOwner) -> None:
        found = [self._find(owner, source) for source in TemplateCheckSource]
        current = [template_files(template) for template in found if template is not None]
        self.repository.keep_only(owner, [input_hash(files) for files in current])
        self.repository.delete_dismissals(
            [
                dismissal.id
                for dismissal in self.repository.dismissals(owner)
                if not any(_one_line(dismissal.quote) in _one_line(files[dismissal.file]) for files in current)
            ]
        )


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _conflict_id(conflict: Mapping[str, Any]) -> str:
    identity = [conflict["file"], conflict["rule_id"], _one_line(conflict["quote"])]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def _matching(
    conflict: Mapping[str, Any], dismissals: Sequence[TemplateCheckDismissal]
) -> list[TemplateCheckDismissal]:
    quote = _one_line(conflict["quote"])
    return [
        dismissal
        for dismissal in dismissals
        if (dismissal.file, dismissal.rule_id) == (conflict["file"], conflict["rule_id"])
        and (quote in _one_line(dismissal.quote) or _one_line(dismissal.quote) in quote)
    ]


def _read(check: TemplateCheck, dismissals: Sequence[TemplateCheckDismissal] = ()) -> TemplateCheckRead:
    statements = {rule.id: rule.statement for rule in platform_rules()}
    shown = check.conflicts if check.status == TemplateCheckStatus.SUCCEEDED else []
    return TemplateCheckRead(
        status=TemplateCheckState(check.status),
        error_code=TemplateCheckError(check.error_code) if check.error_code else None,
        conflicts=[
            TemplateConflictRead(
                id=_conflict_id(conflict),
                file=f"{conflict['file'].removesuffix('.md').upper()}.md",
                quote=conflict["quote"],
                first_line=conflict["first_line"],
                last_line=conflict["last_line"],
                rule=statements[conflict["rule_id"]],
                suggestion=conflict["suggestion"],
                dismissed=bool(_matching(conflict, dismissals)),
            )
            for conflict in shown
        ],
        finished_at=check.finished_at,
    )
