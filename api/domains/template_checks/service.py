import logging
from collections.abc import Mapping
from dataclasses import dataclass

from fastapi import HTTPException, status
from injector import inject, singleton

from api.core.config import Config
from api.domains.template_checks.checker import input_hash
from api.domains.template_checks.models import (
    TemplateCheck,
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
from api.domains.templates.models import PlatformTemplate, PlatformTemplateDraft
from api.domains.templates.repository import TemplateRepository

logger = logging.getLogger(__name__)

TEMPLATE_FILES = ("soul", "identity", "user", "tools", "agents", "boot", "bootstrap", "heartbeat")


def template_files(template: PlatformTemplate | PlatformTemplateDraft) -> dict[str, str]:
    return {f"{name}.md": getattr(template, f"{name}_md") for name in TEMPLATE_FILES}


@inject
@singleton
@dataclass
class TemplateCheckService:
    repository: TemplateCheckRepository
    templates: TemplateRepository
    queue: TemplateCheckQueue
    config: Config

    def check_changed_text(self, template_key: str) -> None:
        if not self._configured():
            return
        try:
            newest = self.templates.get_draft(template_key) or self.templates.get_latest_platform_template(template_key)
            if newest is not None:
                self._queue(template_key, input_hash(template_files(newest)))
            self._drop_superseded(template_key)
        except Exception:
            logger.exception("Could not queue the check of Template %s", template_key)

    def forget_discarded_draft(self, template_key: str) -> None:
        try:
            self._drop_superseded(template_key)
        except Exception:
            logger.exception("Could not remove the discarded draft's check of Template %s", template_key)

    def start(self, template_key: str, source: TemplateCheckSource) -> TemplateCheckRead:
        template = self._require(template_key, source)
        if not self._configured():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Template checks are not set up on this deployment.",
            )
        self._queue(template_key, input_hash(template_files(template)))
        return self.read(template_key, source)

    def read(self, template_key: str, source: TemplateCheckSource) -> TemplateCheckRead:
        template = self._require(template_key, source)
        check = self.repository.find(template_key, input_hash(template_files(template)))
        if check is not None:
            return _read(check)
        return TemplateCheckRead(
            status=TemplateCheckState.NOT_CHECKED if self._configured() else TemplateCheckState.UNAVAILABLE
        )

    def files_for(self, check: TemplateCheck) -> Mapping[str, str] | None:
        for template in (
            self.templates.get_draft(check.template_key),
            self.templates.get_latest_platform_template(check.template_key),
        ):
            if template is not None:
                files = template_files(template)
                if input_hash(files) == check.input_hash:
                    return files
        return None

    def _require(self, template_key: str, source: TemplateCheckSource) -> PlatformTemplate | PlatformTemplateDraft:
        if source == TemplateCheckSource.DRAFT:
            template = self.templates.get_draft(template_key)
            missing = f"No draft for {template_key}"
        else:
            template = self.templates.get_latest_platform_template(template_key)
            missing = f"Template {template_key} not found"
        if template is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=missing)
        return template

    def _queue(self, template_key: str, checked_hash: str) -> None:
        check_id = self.repository.queue(template_key, checked_hash)
        if check_id is None:
            return
        try:
            self.queue.enqueue(check_id)
        except Exception as exc:
            logger.warning("Template check %s could not be queued: %s", check_id, type(exc).__name__)
            self.repository.fail(check_id, TemplateCheckError.ENQUEUE_FAILED)

    def _drop_superseded(self, template_key: str) -> None:
        current = (
            self.templates.get_draft(template_key),
            self.templates.get_latest_platform_template(template_key),
        )
        self.repository.keep_only(
            template_key, [input_hash(template_files(template)) for template in current if template is not None]
        )

    def _configured(self) -> bool:
        return bool(self.config.litellm_base_url)


def _read(check: TemplateCheck) -> TemplateCheckRead:
    statements = {rule.id: rule.statement for rule in platform_rules()}
    shown = check.conflicts if check.status == TemplateCheckStatus.SUCCEEDED else []
    return TemplateCheckRead(
        status=TemplateCheckState(check.status.value),
        error_code=TemplateCheckError(check.error_code) if check.error_code else None,
        conflicts=[
            TemplateConflictRead(
                file=f"{conflict['file'].removesuffix('.md').upper()}.md",
                quote=conflict["quote"],
                first_line=conflict["first_line"],
                last_line=conflict["last_line"],
                rule=statements[conflict["rule_id"]],
            )
            for conflict in shown
        ],
        finished_at=check.finished_at,
    )
