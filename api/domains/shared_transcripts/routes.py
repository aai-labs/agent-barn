import logging
import re
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from fastapi.responses import HTMLResponse
from fastapi_injector import Injected

from api.domains.auth.models import CurrentUserContext
from api.domains.auth.routes import get_current_user
from api.domains.auth.utils import require_platform_admin
from api.domains.conversations.repository import MessagePosition
from api.domains.shared_transcripts.models import (
    MAX_TITLE_LENGTH,
    ConversationSource,
    PublicSharedTranscript,
    SharedTranscriptCreate,
    SharedTranscriptCreated,
    SharedTranscriptListTab,
    SharedTranscriptPage,
    SharedTranscriptPreview,
    SharedTranscriptRead,
    SharedTranscriptTakedown,
    SharedTranscriptTakenDown,
    SharedTranscriptUpdate,
)
from api.domains.shared_transcripts.page import Unavailable, new_nonce, page_headers, request_origin, share_page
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
platform_shared_transcripts_router = APIRouter(prefix="/platform/shared-transcripts", tags=["shared-transcripts"])


@shared_transcripts_router.get("/shared-transcripts", response_model=SharedTranscriptPage)
def list_shared_transcripts(
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Service,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    tab: Annotated[SharedTranscriptListTab | None, Query(alias="status")] = None,
    q: Annotated[str, Query(max_length=MAX_TITLE_LENGTH)] = "",
) -> SharedTranscriptPage:
    return service.list_shares(context, page, page_size, tab, q)


@shared_transcripts_router.get("/agents/{agent_id}/shared-transcripts", response_model=SharedTranscriptPage)
def list_agent_shared_transcripts(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Service,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
    tab: Annotated[SharedTranscriptListTab | None, Query(alias="status")] = None,
    q: Annotated[str, Query(max_length=MAX_TITLE_LENGTH)] = "",
) -> SharedTranscriptPage:
    return service.list_agent_shares(context, agent_id, page, page_size, tab, q)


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


@shared_transcripts_router.get(
    "/agents/{agent_id}/shared-transcripts/conversation-preview",
    response_model=SharedTranscriptPreview,
)
def preview_conversation_shared_transcript(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Service,
    connection_id: UUID,
    channel_id: Annotated[str, Query(min_length=1, max_length=512)],
    thread_root_id: UUID | None = None,
    before_occurred_at: datetime | None = None,
    before_id: UUID | None = None,
) -> SharedTranscriptPreview:
    """One page of a channel's or direct message's messages, or with ``thread_root_id`` one
    thread's: the latest, or with the previous page's ``next_cursor`` the page before it."""
    source = ConversationSource(connection_id=connection_id, channel_id=channel_id, thread_root_id=thread_root_id)
    if (before_occurred_at is None) != (before_id is None):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Send both parts of the cursor.")
    before = None if before_id is None or before_occurred_at is None else MessagePosition(before_occurred_at, before_id)
    return service.preview_conversation(context, agent_id, source, before)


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
    return service.share(context, agent_id, data)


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


@shared_transcripts_router.post(
    "/shared-transcripts/{shared_transcript_id}/restore",
    response_model=SharedTranscriptRead,
)
def restore_shared_transcript(
    shared_transcript_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Service,
) -> SharedTranscriptRead:
    return service.restore(context, shared_transcript_id)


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


@public_shared_transcripts_router.get("/{token}/page", response_class=HTMLResponse, include_in_schema=False)
def read_public_shared_transcript_page(token: str, request: Request, service: Service) -> HTMLResponse:
    """The `/s/{token}` page, which the web server forwards here: one read, so one view.
    A link that doesn't open still gets the page, with the status that says why."""
    result: PublicSharedTranscript | Unavailable
    status_code = status.HTTP_200_OK
    headers: dict[str, str] = {}
    try:
        result = service.read_public(token)
    except HTTPException as error:
        if error.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
            result = "busy"
            headers = dict(error.headers or {})
        elif error.status_code == status.HTTP_404_NOT_FOUND:
            result = "not-found"
        else:
            raise
        status_code = error.status_code
    nonce = new_nonce()
    origin = request_origin(
        request.headers.get("x-forwarded-proto"), request.headers.get("x-forwarded-host"), request.headers.get("host")
    )
    return HTMLResponse(
        share_page(result, nonce=nonce, origin=origin),
        status_code=status_code,
        headers={**headers, **page_headers(nonce)},
    )


@platform_shared_transcripts_router.post("/takedowns", response_model=SharedTranscriptTakenDown)
def take_down_shared_transcript(
    body: SharedTranscriptTakedown,
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Service,
) -> SharedTranscriptTakenDown:
    return service.take_down(context, body.link)
