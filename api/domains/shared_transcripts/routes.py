import logging
import re
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Response, status
from fastapi_injector import Injected

from api.domains.auth.models import CurrentUserContext
from api.domains.auth.routes import get_current_user
from api.domains.shared_transcripts.models import (
    PublicSharedTranscript,
    SharedTranscriptAvailability,
    SharedTranscriptCreate,
    SharedTranscriptCreated,
    SharedTranscriptPreview,
    SharedTranscriptRead,
    SharedTranscriptUpdate,
)
from api.domains.shared_transcripts.service import SharedTranscriptService
from api.domains.web_chat.models import MAIN_THREAD_ID


class ShareLinkAccessLogFilter(logging.Filter):
    """Keep Share Link tokens out of access logs: each one is a read capability."""

    def filter(self, record: logging.LogRecord) -> bool:
        def redact(value: object) -> object:
            if isinstance(value, str):
                return re.sub(r"(/public/shared-transcripts/)[^?\s\"]+", r"\1<redacted>", value)
            return value

        if isinstance(record.args, tuple):
            record.args = tuple(redact(value) for value in record.args)
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        return True


logging.getLogger("uvicorn.access").addFilter(ShareLinkAccessLogFilter())

Service = Annotated[SharedTranscriptService, Injected(SharedTranscriptService)]

shared_transcripts_router = APIRouter(prefix="/organizations/{organization_id}", tags=["shared-transcripts"])
public_shared_transcripts_router = APIRouter(prefix="/public/shared-transcripts", tags=["shared-transcripts"])


@shared_transcripts_router.get("/shared-transcripts/availability", response_model=SharedTranscriptAvailability)
def get_shared_transcript_availability(
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Service,
) -> SharedTranscriptAvailability:
    return service.availability(context)


@shared_transcripts_router.get(
    "/agents/{agent_id}/shared-transcripts/preview",
    response_model=SharedTranscriptPreview,
)
def preview_shared_transcript(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Service,
    thread_id: Annotated[str, Query(min_length=1, max_length=128)] = MAIN_THREAD_ID,
) -> SharedTranscriptPreview:
    return service.preview_web_chat_thread(context, agent_id, thread_id)


@shared_transcripts_router.post(
    "/agents/{agent_id}/shared-transcripts",
    status_code=status.HTTP_201_CREATED,
    response_model=SharedTranscriptCreated,
)
def create_shared_transcript(
    agent_id: UUID,
    data: SharedTranscriptCreate,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Service,
) -> SharedTranscriptCreated:
    return service.share_web_chat_thread(context, agent_id, data)


@shared_transcripts_router.patch(
    "/shared-transcripts/{shared_transcript_id}",
    response_model=SharedTranscriptRead,
)
def update_shared_transcript(
    shared_transcript_id: UUID,
    data: SharedTranscriptUpdate,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Service,
) -> SharedTranscriptRead:
    return service.update(context, shared_transcript_id, data)


@shared_transcripts_router.delete(
    "/shared-transcripts/{shared_transcript_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def revoke_shared_transcript(
    shared_transcript_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Service,
) -> None:
    service.revoke(context, shared_transcript_id)


@public_shared_transcripts_router.get("/{token}", response_model=PublicSharedTranscript)
def read_public_shared_transcript(
    token: Annotated[str, Path(max_length=64)],
    service: Service,
    response: Response,
) -> PublicSharedTranscript:
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Referrer-Policy"] = "no-referrer"
    return service.read_public(token)
