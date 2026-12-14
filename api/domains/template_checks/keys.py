from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from injector import inject, singleton
from sqlalchemy import text
from sqlmodel import Session

from api.core.config import Config
from api.domains.template_checks.constants import TEMPLATE_CHECK_BUDGET_PERIOD, TEMPLATE_CHECK_BUDGET_USD
from api.domains.template_checks.models import TemplateCheckKey
from api.infrastructure.crypto import decrypt_token, encrypt_token
from api.infrastructure.litellm.client import LiteLLMClient, LiteLLMKeyNotFound
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate


@inject
@singleton
@dataclass
class TemplateCheckKeys:
    delegate: PostgresRepositoryDelegate
    litellm: LiteLLMClient
    config: Config

    def platform_key(self, models: list[str]) -> str:
        with Session(self.delegate.engine) as session:
            session.connection().execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": "template-check-key"}
            )
            stored = session.get(TemplateCheckKey, 1)
            if stored is not None:
                key = decrypt_token(stored.key_encrypted, self.config.agent_token_encryption_key)
                try:
                    self.litellm.apply_key_budget(key, TEMPLATE_CHECK_BUDGET_USD, TEMPLATE_CHECK_BUDGET_PERIOD)
                    self.litellm.set_key_models(key, models)
                    return key
                except LiteLLMKeyNotFound:
                    pass
            key = self.litellm.generate_platform_key(
                f"agentbarn-template-checks-{uuid4().hex[:8]}",
                TEMPLATE_CHECK_BUDGET_USD,
                TEMPLATE_CHECK_BUDGET_PERIOD,
                models,
            )
            try:
                session.merge(
                    TemplateCheckKey(
                        id=1,
                        key_encrypted=encrypt_token(key, self.config.agent_token_encryption_key),
                        created_at=datetime.now(UTC),
                    )
                )
                session.commit()
            except Exception:
                self.litellm.delete_key(key)
                raise
            return key
