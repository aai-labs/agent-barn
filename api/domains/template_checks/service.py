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
)
from api.domains.template_checks.repository import TemplateCheckRepository
from api.domains.template_checks.rules import platform_rules
from api.domains.template_checks.transport import TemplateCheckQueue
from api.domains.templates.models import AgentTemplate, AgentTemplateDraft, PlatformTemplate, PlatformTemplateDraft
from api.domains.templates.repository import TemplateRepository

logger = logging.getLogger(__name__)

TEMPLATE_FILES = ("soul", "identity", "user", "tools", "agents", "boot", "bootstrap", "heartbeat")

type CheckedTemplate = PlatformTemplate | PlatformTemplateDraft | AgentTemplate | AgentTemplateDraft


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
    config: Config

    def check_changed_text(
        self, template_key: str, source: TemplateCheckSource, organization_id: UUID | None = None
    ) -> None:
        try:
            available = self.available()
            with self.repository.locked(organization_id, template_key):
                template = self._find(template_key, source, organization_id)
                if template is not None and available:
                    self._queue(organization_id, template_key, input_hash(template_files(template)))
                self._drop_superseded(organization_id, template_key)
        except Exception:
            logger.exception("Could not queue the check of Template %s", template_key)

    def forget_removed_text(self, template_key: str, organization_id: UUID | None = None) -> None:
        try:
            with self.repository.locked(organization_id, template_key):
                self._drop_superseded(organization_id, template_key)
        except Exception:
            logger.exception("Could not remove old checks of Template %s", template_key)

    def start(
        self, template_key: str, source: TemplateCheckSource, organization_id: UUID | None = None
    ) -> TemplateCheckRead:
        self._require(template_key, source, organization_id)
        if not self.available():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="No model is available for checking Templates.",
            )
        with self.repository.locked(organization_id, template_key):
            template = self._require(template_key, source, organization_id)
            self._queue(organization_id, template_key, input_hash(template_files(template)))
        return self.read(template_key, source, organization_id)

    def read(
        self, template_key: str, source: TemplateCheckSource, organization_id: UUID | None = None
    ) -> TemplateCheckRead:
        template = self._require(template_key, source, organization_id)
        check = self.repository.find(organization_id, template_key, input_hash(template_files(template)))
        if check is not None and check.status == TemplateCheckStatus.SUCCEEDED:
            return _read(check, self.repository.dismissals(organization_id, template_key))
        if not self.available():
            return TemplateCheckRead(status=TemplateCheckState.UNAVAILABLE)
        return _read(check) if check is not None else TemplateCheckRead(status=TemplateCheckState.NOT_CHECKED)

    def start_for_organization(
        self, template_key: str, source: TemplateCheckSource, context: CurrentUserContext
    ) -> TemplateCheckRead:
        return self.start(template_key, source, self._managed_organization(context))

    def read_for_organization(
        self, template_key: str, source: TemplateCheckSource, context: CurrentUserContext
    ) -> TemplateCheckRead:
        return self.read(template_key, source, self._managed_organization(context))

    def dismiss(
        self,
        template_key: str,
        source: TemplateCheckSource,
        conflict_id: str,
        context: CurrentUserContext,
        organization_id: UUID | None = None,
    ) -> None:
        with self.repository.locked(organization_id, template_key):
            conflict = self._require_conflict(template_key, source, conflict_id, organization_id)
            if _matching(conflict, self.repository.dismissals(organization_id, template_key)):
                return
            self.repository.save_dismissal(
                TemplateCheckDismissal(
                    organization_id=organization_id,
                    template_key=template_key,
                    file=conflict["file"],
                    rule_id=conflict["rule_id"],
                    quote=conflict["quote"],
                    dismissed_by=context.user.id,
                )
            )

    def undo_dismissal(
        self,
        template_key: str,
        source: TemplateCheckSource,
        conflict_id: str,
        organization_id: UUID | None = None,
    ) -> None:
        with self.repository.locked(organization_id, template_key):
            conflict = self._require_conflict(template_key, source, conflict_id, organization_id)
            matching = _matching(conflict, self.repository.dismissals(organization_id, template_key))
            self.repository.delete_dismissals([dismissal.id for dismissal in matching])

    def dismiss_for_organization(
        self, template_key: str, source: TemplateCheckSource, conflict_id: str, context: CurrentUserContext
    ) -> None:
        self.dismiss(template_key, source, conflict_id, context, self._managed_organization(context))

    def undo_dismissal_for_organization(
        self, template_key: str, source: TemplateCheckSource, conflict_id: str, context: CurrentUserContext
    ) -> None:
        self.undo_dismissal(template_key, source, conflict_id, self._managed_organization(context))

    def files_for(self, check: TemplateCheck) -> Mapping[str, str] | None:
        for source in TemplateCheckSource:
            template = self._find(check.template_key, source, check.organization_id)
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

    def _managed_organization(self, context: CurrentUserContext) -> UUID:
        organization_id = context.require_current_user_organization().organization_id
        self.permission_policy.require_organization(context, organization_id, PermissionKey.TEMPLATE_MANAGE)
        return organization_id

    def _find(
        self, template_key: str, source: TemplateCheckSource, organization_id: UUID | None
    ) -> CheckedTemplate | None:
        if organization_id is None:
            if source == TemplateCheckSource.DRAFT:
                return self.templates.get_draft(template_key)
            return self.templates.get_latest_platform_template(template_key)
        if source == TemplateCheckSource.DRAFT:
            return self.templates.get_org_draft(organization_id, template_key)
        return self.templates.get_latest_org_template(organization_id, template_key)

    def _require(self, template_key: str, source: TemplateCheckSource, organization_id: UUID | None) -> CheckedTemplate:
        template = self._find(template_key, source, organization_id)
        if template is None:
            missing = (
                f"No draft for {template_key}"
                if source == TemplateCheckSource.DRAFT
                else f"Template {template_key} not found"
            )
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=missing)
        return template

    def _require_conflict(
        self, template_key: str, source: TemplateCheckSource, conflict_id: str, organization_id: UUID | None
    ) -> dict[str, Any]:
        template = self._require(template_key, source, organization_id)
        check = self.repository.find(organization_id, template_key, input_hash(template_files(template)))
        if check is not None and check.status == TemplateCheckStatus.SUCCEEDED:
            for conflict in check.conflicts:
                if _conflict_id(conflict) == conflict_id:
                    return conflict
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conflict not found")

    def _queue(self, organization_id: UUID | None, template_key: str, checked_hash: str) -> None:
        check_id = self.repository.queue(organization_id, template_key, checked_hash)
        if check_id is None:
            return
        try:
            self.queue.enqueue(check_id)
        except Exception as exc:
            logger.warning("Template check %s could not be queued: %s", check_id, type(exc).__name__)
            self.repository.fail(check_id, TemplateCheckError.ENQUEUE_FAILED)

    def _drop_superseded(self, organization_id: UUID | None, template_key: str) -> None:
        found = [self._find(template_key, source, organization_id) for source in TemplateCheckSource]
        current = [template_files(template) for template in found if template is not None]
        self.repository.keep_only(
            organization_id,
            template_key,
            [input_hash(files) for files in current],
        )
        self.repository.delete_dismissals(
            [
                dismissal.id
                for dismissal in self.repository.dismissals(organization_id, template_key)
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
