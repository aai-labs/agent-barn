from dataclasses import dataclass
from uuid import UUID

from injector import inject, singleton


@inject
@singleton
@dataclass
class TemplateCheckQueue:
    def enqueue(self, check_id: UUID) -> None:
        from api.worker_app import template_check_actor

        template_check_actor.send(str(check_id))
