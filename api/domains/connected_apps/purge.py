import logging
from datetime import UTC, datetime, timedelta

from api.core.config import Config
from api.domains.connected_apps.repository import OAuthClientRepository
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate

UNUSED_CLIENT_RETENTION = timedelta(days=7)

logger = logging.getLogger(__name__)


def purge_once(repository: OAuthClientRepository, now: datetime) -> None:
    counts = repository.purge(now, unused_clients_before=now - UNUSED_CLIENT_RETENTION)
    logger.info(
        "Purged %s OAuth authorization requests, %s Connected App tokens and %s unused OAuth clients",
        counts.authorizations,
        counts.tokens,
        counts.clients,
    )


def main() -> None:
    config = Config(
        secret_signing_key="",
        platform_admin_credentials="",
        organization_default_llm_budget_usd=0,
        agent_default_llm_budget_usd=0,
    )
    logging.basicConfig(level=logging.INFO)
    delegate = PostgresRepositoryDelegate(config)
    try:
        purge_once(OAuthClientRepository(delegate), datetime.now(UTC))
    finally:
        delegate.close()


if __name__ == "__main__":
    main()
