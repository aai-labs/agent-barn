import threading
from uuid import UUID

from injector import Injector

from api.core.utils import create_injector
from api.domains.web_chat.titles import WebChatTitleService

_injector_lock = threading.Lock()
_injector: Injector | None = None


def _get_injector() -> Injector:
    """The process-wide injector, built lazily so importing this module opens no engine."""
    global _injector
    if _injector is None:
        with _injector_lock:
            if _injector is None:
                _injector = create_injector()
    return _injector


def generate_title(thread_row_id: UUID, waited_seconds: int) -> None:
    _get_injector().get(WebChatTitleService).generate(thread_row_id, waited_seconds)
