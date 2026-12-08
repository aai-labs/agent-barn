from dataclasses import dataclass
from uuid import UUID

from injector import inject, singleton

WEB_CHAT_TITLE_QUEUE_NAME = "web_chat_titles"
WEB_CHAT_TITLE_ACTOR_NAME = "web_chat.generate_title"
WEB_CHAT_TITLE_TIME_LIMIT_MS = 2 * 60 * 1000


@inject
@singleton
@dataclass
class WebChatTitleQueue:
    """Hands a chat to the worker for its generated title. Tests replace it to run the worker inline."""

    def enqueue(self, thread_row_id: UUID, *, delay_seconds: int, waited_seconds: int) -> None:
        from api.worker_app import web_chat_title_actor

        web_chat_title_actor.send_with_options(args=(str(thread_row_id), waited_seconds), delay=delay_seconds * 1000)
