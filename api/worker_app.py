from typing import Any
from uuid import UUID

import dramatiq

from api.core.config import get_config
from api.domains.events import worker as events_worker
from api.domains.events.constants import (
    EVENT_DELIVERY_MAX_BACKOFF_MS,
    EVENT_DELIVERY_MAX_RETRIES,
    EVENT_DELIVERY_MIN_BACKOFF_MS,
    EVENT_DELIVERY_QUEUE_NAME,
    EVENT_DELIVERY_REDIS_NAMESPACE,
)
from api.domains.events.transport import safe_transport_metadata
from api.domains.playbooks import worker as playbooks_worker
from api.domains.playbooks.constants import (
    PLAYBOOK_EXTRACTION_ACTOR_NAME,
    PLAYBOOK_EXTRACTION_MAX_RETRIES,
    PLAYBOOK_EXTRACTION_QUEUE_NAME,
    PLAYBOOK_EXTRACTION_TIME_LIMIT_MS,
)
from api.domains.template_checks import worker as template_checks_worker
from api.domains.template_checks.constants import (
    TEMPLATE_CHECK_ACTOR_NAME,
    TEMPLATE_CHECK_MAX_RETRIES,
    TEMPLATE_CHECK_QUEUE_NAME,
    TEMPLATE_CHECK_TIME_LIMIT_MS,
)
from api.domains.web_chat import worker as web_chat_worker
from api.domains.web_chat.transport import (
    WEB_CHAT_TITLE_ACTOR_NAME,
    WEB_CHAT_TITLE_QUEUE_NAME,
    WEB_CHAT_TITLE_TIME_LIMIT_MS,
)
from api.infrastructure.dramatiq import build_redis_broker

_config = get_config()
dramatiq.set_broker(build_redis_broker(url=_config.redis_url, namespace=EVENT_DELIVERY_REDIS_NAMESPACE))


@dramatiq.actor(
    actor_name="event_delivery.process",
    queue_name=EVENT_DELIVERY_QUEUE_NAME,
    max_retries=EVENT_DELIVERY_MAX_RETRIES,
    min_backoff=EVENT_DELIVERY_MIN_BACKOFF_MS,
    max_backoff=EVENT_DELIVERY_MAX_BACKOFF_MS,
    on_retry_exhausted="event_delivery_retry_exhausted",
)
def event_delivery_actor(delivery_id: str, metadata: dict[str, Any] | None = None) -> None:
    safe_transport_metadata(metadata)
    events_worker.process_event_delivery(UUID(delivery_id))


@dramatiq.actor(actor_name="event_delivery_retry_exhausted", queue_name=EVENT_DELIVERY_QUEUE_NAME, max_retries=0)
def event_delivery_retry_exhausted(message: dict[str, Any], metadata: dict[str, Any] | None = None) -> None:
    retries = metadata.get("retries") if isinstance(metadata, dict) else None
    events_worker.handle_retry_exhausted(message, retries=retries)


@dramatiq.actor(
    actor_name=PLAYBOOK_EXTRACTION_ACTOR_NAME,
    queue_name=PLAYBOOK_EXTRACTION_QUEUE_NAME,
    max_retries=PLAYBOOK_EXTRACTION_MAX_RETRIES,
    time_limit=PLAYBOOK_EXTRACTION_TIME_LIMIT_MS,
)
def playbook_extraction_actor(extraction_id: str) -> None:
    playbooks_worker.process_playbook_extraction(UUID(extraction_id))


@dramatiq.actor(
    actor_name=TEMPLATE_CHECK_ACTOR_NAME,
    queue_name=TEMPLATE_CHECK_QUEUE_NAME,
    max_retries=TEMPLATE_CHECK_MAX_RETRIES,
    time_limit=TEMPLATE_CHECK_TIME_LIMIT_MS,
)
def template_check_actor(check_id: str) -> None:
    template_checks_worker.process_template_check(UUID(check_id))


@dramatiq.actor(
    actor_name=WEB_CHAT_TITLE_ACTOR_NAME,
    queue_name=WEB_CHAT_TITLE_QUEUE_NAME,
    max_retries=0,
    time_limit=WEB_CHAT_TITLE_TIME_LIMIT_MS,
)
def web_chat_title_actor(thread_row_id: str, waited_seconds: int = 0) -> None:
    web_chat_worker.generate_title(UUID(thread_row_id), waited_seconds)
