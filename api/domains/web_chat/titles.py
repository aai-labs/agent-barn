import logging
from dataclasses import dataclass
from uuid import UUID

from cryptography.fernet import InvalidToken
from injector import inject, singleton
from redis.exceptions import RedisError

from api.core.config import Config
from api.domains.agent_settings.lookup import AgentSettingsLookupService
from api.domains.agents.key_models import runtime_model_name
from api.domains.agents.repository import AgentRepository
from api.domains.web_chat.repository import TitleSource, WebChatRepository
from api.domains.web_chat.transport import WebChatTitleQueue
from api.infrastructure.communication_signals import (
    CommunicationSignal,
    CommunicationSignalBus,
    CommunicationSignalType,
)
from api.infrastructure.crypto import decrypt_token
from api.infrastructure.litellm.completions import CompletionError, LiteLLMCompletionClient

logger = logging.getLogger(__name__)

TITLE_MAX_LENGTH = 80
TITLE_MAX_TOKENS = 400
TITLE_EXCERPT_LENGTH = 1_500
TITLE_INSTRUCTIONS = (
    "Write a title for this chat in at most six words, in the language of the user's message. "
    "Reply with the title only: no quotes, no trailing punctuation."
)


def title_messages(source: TitleSource) -> list[dict[str, str]]:
    question = source.question[:TITLE_EXCERPT_LENGTH] or "(attached files only)"
    return [
        {"role": "system", "content": TITLE_INSTRUCTIONS},
        {"role": "user", "content": f"User:\n{question}\n\nAssistant:\n{source.reply[:TITLE_EXCERPT_LENGTH]}"},
    ]


def clean_title(content: str) -> str | None:
    line = next((line for line in content.splitlines() if line.strip()), "")
    title = " ".join(line.split()).strip("\"'`*#“”‘’ ")
    if title.lower().startswith("title:"):
        title = title[len("title:") :].strip("\"'`*#“”‘’ ")
    title = title.rstrip(".").strip()
    if len(title) > TITLE_MAX_LENGTH:
        title = title[:TITLE_MAX_LENGTH].rstrip() + "…"
    return title or None


@inject
@singleton
@dataclass
class WebChatTitleService:
    """Names new chats from their first message and reply, on the Agent's model and billed to its key."""

    config: Config
    repository: WebChatRepository
    agents: AgentRepository
    agent_settings: AgentSettingsLookupService
    completions: LiteLLMCompletionClient
    queue: WebChatTitleQueue
    signals: CommunicationSignalBus

    def request(self, *, connection_id: UUID, channel_id: str, thread_ids: list[str]) -> None:
        claimed = self.repository.claim_title_requests(
            connection_id=connection_id, channel_id=channel_id, thread_ids=thread_ids
        )
        for thread_row_id in claimed:
            try:
                self.queue.enqueue(thread_row_id)
            except Exception:
                logger.exception("Could not queue a title for Web Chat thread %s", thread_row_id)
                self.repository.release_title_request(thread_row_id)

    def generate(self, thread_row_id: UUID) -> None:
        source = self.repository.title_source(thread_row_id)
        if source is None:
            return
        agent = self.agents.get_by_id(source.agent_id)
        if agent is None or not agent.litellm_key_encrypted or not self.config.litellm_base_url:
            return
        try:
            api_key = decrypt_token(agent.litellm_key_encrypted, self.config.agent_token_encryption_key)
        except InvalidToken, ValueError:
            logger.warning("Could not read the model key of Agent %s for a Web Chat title", agent.id)
            return
        model = runtime_model_name(
            agent.running_model or agent.model or self.agent_settings.resolve_default_model(agent.organization_id)
        )
        try:
            result = self.completions.complete(api_key, model, title_messages(source), max_tokens=TITLE_MAX_TOKENS)
        except CompletionError as exc:
            logger.info("Web Chat title for thread %s failed: %s", thread_row_id, exc.failure.value)
            return
        title = clean_title(result.content)
        if title is None or not self.repository.set_generated_title(thread_row_id, title):
            return
        try:
            self.signals.publish(agent.id, CommunicationSignal(type=CommunicationSignalType.MESSAGE_CHANGED))
        except RedisError:
            logger.warning("Could not signal Web Chat about the title of thread %s", thread_row_id)
