from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import StreamingResponse
from fastapi_injector import Injected

from api.domains.agents.log_stream import log_stream_events
from api.domains.agents.sharepoint_service import SharePointService
from api.domains.auth.models import CurrentUserContext
from api.domains.auth.utils import get_current_user
from api.domains.communications.agentbarn_telegram_service import AgentBarnTelegramService
from api.domains.communications.models import (
    CommunicationConnectionCreate,
    CommunicationConnectionRead,
    CommunicationConnectionUpdate,
    CommunicationDiagnosticsRead,
    CommunicationDirection,
    CommunicationDirectoryEntryRead,
    CommunicationDirectoryPreview,
    CommunicationDirectoryPreviewRead,
    CommunicationInstallLinkRead,
    CommunicationJournalEntryRead,
    CommunicationJournalStage,
    CommunicationRetryRead,
    PlatformDescriptorRead,
    SlackWorkspaceRead,
    TelegramLinkRead,
    TelegramLinkTokenCreated,
    TelegramLinkTokenRead,
)
from api.domains.communications.service import MAX_DIAGNOSTICS_WINDOW_DAYS, CommunicationsService
from api.domains.communications.slack_messaging import SlackRecipients
from api.domains.communications.whatsapp_pairing import WhatsAppPairingService
from api.infrastructure.shared.models import PaginatedItems

communications_router = APIRouter(
    prefix="/organizations/{organization_id}",
    tags=["communications"],
)


@communications_router.get("/communication-platforms", response_model=list[PlatformDescriptorRead])
def list_communication_platforms(
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[CommunicationsService, Injected(CommunicationsService)],
):
    return service.list_platforms(context)


@communications_router.get("/slack-workspaces", response_model=list[SlackWorkspaceRead])
def list_slack_workspaces(
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    recipients: Annotated[SlackRecipients, Injected(SlackRecipients)],
):
    """Slack workspaces reached by an enabled Slack Connection of an Agent the caller can update."""
    return recipients.workspaces(context)


@communications_router.get(
    "/agents/{agent_id}/connections",
    response_model=list[CommunicationConnectionRead],
)
def list_communication_connections(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[CommunicationsService, Injected(CommunicationsService)],
):
    return service.list_connections(agent_id, context)


@communications_router.get(
    "/agents/{agent_id}/connections/{connection_id}/directory/{kind}",
    response_model=list[CommunicationDirectoryEntryRead],
)
def list_communication_connection_directory(
    agent_id: UUID,
    connection_id: UUID,
    kind: Literal["guilds", "channels", "users", "bots", "roles"],
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[CommunicationsService, Injected(CommunicationsService)],
    search: str | None = Query(default=None, max_length=255),
    guild_id: str | None = Query(default=None, max_length=64),
):
    return service.list_connection_directory(agent_id, connection_id, kind, search, guild_id, context)


@communications_router.post(
    "/agents/{agent_id}/connection-directory-preview",
    response_model=CommunicationDirectoryPreviewRead,
)
def preview_communication_connection_directory(
    agent_id: UUID,
    data: CommunicationDirectoryPreview,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[CommunicationsService, Injected(CommunicationsService)],
):
    return service.preview_connection_directory(agent_id, data, context)


@communications_router.post(
    "/agents/{agent_id}/connections",
    response_model=CommunicationConnectionRead,
    status_code=status.HTTP_201_CREATED,
)
def create_communication_connection(
    agent_id: UUID,
    data: CommunicationConnectionCreate,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[CommunicationsService, Injected(CommunicationsService)],
):
    return service.create_connection(agent_id, data, context)


@communications_router.get(
    "/agents/{agent_id}/connections/{connection_id}/app-package",
    response_class=Response,
    responses={200: {"content": {"application/zip": {}}}},
)
def download_communication_app_package(
    agent_id: UUID,
    connection_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[CommunicationsService, Injected(CommunicationsService)],
):
    filename, payload = service.build_app_package(agent_id, connection_id, context)
    return Response(
        content=payload,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@communications_router.get(
    "/agents/{agent_id}/connections/{connection_id}/install-link",
    response_model=CommunicationInstallLinkRead,
)
def get_communication_install_link(
    agent_id: UUID,
    connection_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[CommunicationsService, Injected(CommunicationsService)],
):
    return service.build_install_link(agent_id, connection_id, context)


@communications_router.patch(
    "/agents/{agent_id}/connections/{connection_id}",
    response_model=CommunicationConnectionRead,
)
def update_communication_connection(
    agent_id: UUID,
    connection_id: UUID,
    data: CommunicationConnectionUpdate,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[CommunicationsService, Injected(CommunicationsService)],
    sharepoint: Annotated[SharePointService, Injected(SharePointService)],
):
    sharepoint.refuse_swapping_teams_app(agent_id, connection_id, data.credentials, context)
    return service.update_connection(agent_id, connection_id, data, context)


@communications_router.delete(
    "/agents/{agent_id}/connections/{connection_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def retire_communication_connection(
    agent_id: UUID,
    connection_id: UUID,
    revision: Annotated[int, Query(ge=1)],
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[CommunicationsService, Injected(CommunicationsService)],
    sharepoint: Annotated[SharePointService, Injected(SharePointService)],
) -> Response:
    sharepoint.refuse_retiring_teams_app(agent_id, connection_id, context)
    service.retire_connection(agent_id, connection_id, revision, context)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@communications_router.get(
    "/agents/{agent_id}/connections/{connection_id}/summary",
    response_model=CommunicationDiagnosticsRead,
)
def get_communication_connection_summary(
    agent_id: UUID,
    connection_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[CommunicationsService, Injected(CommunicationsService)],
    since: datetime | None = Query(default=None),
    until: datetime | None = Query(default=None),
    window_minutes: Annotated[int | None, Query(ge=1, le=MAX_DIAGNOSTICS_WINDOW_DAYS * 24 * 60)] = None,
):
    return service.get_connection_summary(
        agent_id,
        connection_id,
        context,
        since=since,
        until=until,
        window_minutes=window_minutes,
    )


@communications_router.get(
    "/agents/{agent_id}/connections/{connection_id}/journal",
    response_model=PaginatedItems[CommunicationJournalEntryRead],
)
def list_communication_connection_journal(
    agent_id: UUID,
    connection_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[CommunicationsService, Injected(CommunicationsService)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    kind: Literal["delivery", "connection"] = "delivery",
    since: datetime | None = Query(default=None),
    until: datetime | None = Query(default=None),
    stage: CommunicationJournalStage | None = Query(default=None),
    failed_only: bool = Query(default=False),
    retryable_only: bool = Query(default=False),
    direction: CommunicationDirection | None = Query(default=None),
    delivery_id: UUID | None = Query(default=None),
    order: Literal["asc", "desc"] = "desc",
):
    return service.list_journal_entries(
        agent_id,
        connection_id,
        context,
        page=page,
        page_size=page_size,
        kind=kind,
        since=since,
        until=until,
        stage=stage,
        failed_only=failed_only,
        retryable_only=retryable_only,
        direction=direction,
        delivery_id=delivery_id,
        order=order,
    )


@communications_router.post(
    "/agents/{agent_id}/connections/{connection_id}/reconnect",
    deprecated=True,
    summary="Retired provider-session reconnect",
    description="Compatibility endpoint: authorized requests for an active Connection always return 409. "
    "Restart the Agent to recover native transport. Authentication, Agent permissions, and tenant scoping still apply.",
    response_model=None,
    status_code=status.HTTP_409_CONFLICT,
    responses={409: {"description": "Provider-session reconnect is retired; restart native Agents instead."}},
)
def reconnect_communication_connection(
    agent_id: UUID,
    connection_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[CommunicationsService, Injected(CommunicationsService)],
):
    return service.reconnect_connection(agent_id, connection_id, context)


@communications_router.post(
    "/agents/{agent_id}/connections/{connection_id}/deliveries/{delivery_id}/retry",
    response_model=CommunicationRetryRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def retry_communication_delivery(
    agent_id: UUID,
    connection_id: UUID,
    delivery_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[CommunicationsService, Injected(CommunicationsService)],
):
    return service.retry_delivery(agent_id, connection_id, delivery_id, context)


@communications_router.post(
    "/agents/{agent_id}/connections/{connection_id}/whatsapp-pairing",
    summary="Link a phone to a WhatsApp Connection",
    description="Server-sent events from one pairing attempt in the running Agent. The QR code arrives as `qr` "
    "(Hermes: render its payload) or `qr_image` (OpenClaw: a PNG data URL), and rotates; then `connected` and "
    "`linked`, or `expired` or `error`. On OpenClaw, `already_linked` reports a phone that is linked now; ask again "
    "with `replace=true` to log it out and link another. Restart a Hermes Agent after `linked`; OpenClaw starts "
    "answering by itself. A new attempt ends any earlier one for the same Agent.",
    response_class=StreamingResponse,
)
def pair_whatsapp_connection(
    agent_id: UUID,
    connection_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[WhatsAppPairingService, Injected(WhatsAppPairingService)],
    replace: Annotated[bool, Query(description="Log out a phone that is already linked (OpenClaw).")] = False,
):
    events = service.pair(agent_id, connection_id, context, replace=replace)
    return StreamingResponse(
        log_stream_events(events),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@communications_router.post(
    "/agents/{agent_id}/connections/{connection_id}/telegram-link-tokens",
    response_model=TelegramLinkTokenCreated,
    status_code=status.HTTP_201_CREATED,
)
def create_telegram_link_token(
    agent_id: UUID,
    connection_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentBarnTelegramService, Injected(AgentBarnTelegramService)],
):
    return service.create_link_token(agent_id, connection_id, context)


@communications_router.get(
    "/agents/{agent_id}/connections/{connection_id}/telegram-link-tokens/{token_id}",
    response_model=TelegramLinkTokenRead,
)
def get_telegram_link_token(
    agent_id: UUID,
    connection_id: UUID,
    token_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentBarnTelegramService, Injected(AgentBarnTelegramService)],
):
    return service.get_link_token(agent_id, connection_id, token_id, context)


@communications_router.get(
    "/agents/{agent_id}/connections/{connection_id}/telegram-links",
    response_model=list[TelegramLinkRead],
)
def list_telegram_links(
    agent_id: UUID,
    connection_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentBarnTelegramService, Injected(AgentBarnTelegramService)],
):
    return service.list_links(agent_id, connection_id, context)


@communications_router.delete(
    "/agents/{agent_id}/connections/{connection_id}/telegram-links/{link_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def unlink_telegram_account(
    agent_id: UUID,
    connection_id: UUID,
    link_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentBarnTelegramService, Injected(AgentBarnTelegramService)],
) -> Response:
    service.unlink(agent_id, connection_id, link_id, context)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
