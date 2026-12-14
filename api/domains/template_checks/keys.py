import hashlib
from dataclasses import dataclass
from uuid import UUID, uuid4

from injector import inject, singleton
from sqlalchemy import text
from sqlmodel import Session, col, select

from api.core.config import Config
from api.domains.agent_memory.models import MemoryKeyRevocation
from api.domains.organizations.lookup import OrganizationLookupService
from api.domains.template_checks.constants import TEMPLATE_CHECK_BUDGET_PERIOD, TEMPLATE_CHECK_BUDGET_USD
from api.domains.template_checks.models import TemplateCheckKey
from api.infrastructure.crypto import decrypt_token, encrypt_token
from api.infrastructure.litellm.client import LiteLLMClient, LiteLLMError, LiteLLMKeyNotFound
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate


@inject
@singleton
@dataclass
class TemplateCheckKeys:
    delegate: PostgresRepositoryDelegate
    litellm: LiteLLMClient
    organizations: OrganizationLookupService
    config: Config

    def key_for(self, organization_id: UUID | None, models: list[str]) -> str:
        with Session(self.delegate.engine) as session:
            self._lock(session, organization_id)
            stored = self._find(session, organization_id)
            if stored is not None:
                key = decrypt_token(stored.key_encrypted, self.config.agent_token_encryption_key)
                try:
                    self.litellm.apply_key_budget(key, TEMPLATE_CHECK_BUDGET_USD, TEMPLATE_CHECK_BUDGET_PERIOD)
                    self.litellm.set_key_models(key, models)
                    self._join_team(key, organization_id)
                    return key
                except LiteLLMKeyNotFound:
                    pass
            key = self._generate(organization_id, models)
            try:
                self._join_team(key, organization_id)
                stored = stored or TemplateCheckKey(organization_id=organization_id, key_encrypted="", key_hash="")
                stored.key_encrypted = encrypt_token(key, self.config.agent_token_encryption_key)
                stored.key_hash = hashlib.sha256(key.encode()).hexdigest()
                session.add(stored)
                session.commit()
            except Exception:
                if not self.litellm.delete_key(key):
                    self.litellm.block_key(key)
                raise
            return key

    def organizations_by_key_hash(self) -> dict[str, UUID]:
        with Session(self.delegate.engine) as session:
            rows = session.exec(select(TemplateCheckKey.key_hash, TemplateCheckKey.organization_id)).all()
        return {key_hash: organization_id for key_hash, organization_id in rows if organization_id is not None}

    def enqueue_deletion(self, organization_id: UUID, session: Session) -> None:
        self._lock(session, organization_id)
        stored = self._find(session, organization_id)
        if stored is not None:
            session.add(MemoryKeyRevocation(organization_id=organization_id, key_hash=stored.key_hash))

    def _generate(self, organization_id: UUID | None, models: list[str]) -> str:
        team: dict[str, str] = {}
        if organization_id is not None:
            limit = self.organizations.get_llm_limit(organization_id)
            if limit is None:
                raise LiteLLMError("The Organization no longer exists")
            team = {"team_id": str(organization_id)}
            self.litellm.ensure_team_exists(str(organization_id), limit.limit_usd, limit.window)
        return self.litellm.generate_service_key(
            f"agentbarn-template-checks-{uuid4().hex[:8]}",
            TEMPLATE_CHECK_BUDGET_USD,
            TEMPLATE_CHECK_BUDGET_PERIOD,
            models,
            **team,
        )

    def _join_team(self, key: str, organization_id: UUID | None) -> None:
        if organization_id is not None:
            self.litellm.attach_key_to_team(key, str(organization_id))

    @staticmethod
    def _lock(session: Session, organization_id: UUID | None) -> None:
        session.connection().execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"template-check-key:{organization_id or 'platform'}"},
        )

    @staticmethod
    def _find(session: Session, organization_id: UUID | None) -> TemplateCheckKey | None:
        return session.exec(
            select(TemplateCheckKey).where(col(TemplateCheckKey.organization_id) == organization_id)
        ).first()
