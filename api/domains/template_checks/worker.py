import threading
from uuid import UUID

from injector import Injector

from api.core.utils import create_injector
from api.domains.template_checks.processor import TemplateCheckProcessor

_injector_lock = threading.Lock()
_injector: Injector | None = None


def _get_injector() -> Injector:
    global _injector
    if _injector is None:
        with _injector_lock:
            if _injector is None:
                _injector = create_injector()
    return _injector


def process_template_check(check_id: UUID) -> None:
    _get_injector().get(TemplateCheckProcessor).process(check_id)
