"""A Member's own Slack Links in an Organization: list, link from a link sent in Slack, unlink."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from fastapi_injector import Injected

from api.domains.auth.models import CurrentUserContext
from api.domains.auth.utils import get_current_user
from api.domains.slack_links.models import SlackLinkRead, SlackLinkRequestRead, SlackLinkToken
from api.domains.slack_links.service import SlackLinkService

slack_link_router = APIRouter(prefix="/organizations/{organization_id}/slack-links", tags=["slack-links"])
Context = Annotated[CurrentUserContext, Depends(get_current_user())]
Service = Annotated[SlackLinkService, Injected(SlackLinkService)]


@slack_link_router.get("", response_model=list[SlackLinkRead])
def list_slack_links(organization_id: UUID, context: Context, service: Service):
    return service.list_links(organization_id, context)


@slack_link_router.post("", response_model=SlackLinkRead, status_code=status.HTTP_201_CREATED)
def link_slack(organization_id: UUID, data: SlackLinkToken, context: Context, service: Service):
    """Link the signed-in Member to the Slack user Agent Barn sent this link to after they asked in Slack."""
    return service.confirm(organization_id, data, context)


@slack_link_router.post("/requests/lookup", response_model=SlackLinkRequestRead)
def read_slack_link_request(organization_id: UUID, data: SlackLinkToken, context: Context, service: Service):
    """Who a link sent in Slack would link the signed-in Member to; the token stays out of the URL."""
    return service.read_request(organization_id, data, context)


@slack_link_router.delete("/{link_id}", status_code=status.HTTP_204_NO_CONTENT)
def unlink_slack(organization_id: UUID, link_id: UUID, context: Context, service: Service):
    service.unlink(organization_id, link_id, context)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
