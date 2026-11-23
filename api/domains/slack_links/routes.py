"""A Member's own Slack Links in an Organization: list, get a link code, unlink."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from fastapi_injector import Injected

from api.domains.auth.models import CurrentUserContext
from api.domains.auth.utils import get_current_user
from api.domains.slack_links.models import SlackLinkCodeRead, SlackLinkRead
from api.domains.slack_links.service import SlackLinkService

slack_link_router = APIRouter(prefix="/organizations/{organization_id}/slack-links", tags=["slack-links"])
Context = Annotated[CurrentUserContext, Depends(get_current_user())]
Service = Annotated[SlackLinkService, Injected(SlackLinkService)]


@slack_link_router.get("", response_model=list[SlackLinkRead])
def list_slack_links(organization_id: UUID, context: Context, service: Service):
    return service.list_links(organization_id, context)


@slack_link_router.post("/codes", response_model=SlackLinkCodeRead, status_code=status.HTTP_201_CREATED)
def issue_slack_link_code(organization_id: UUID, context: Context, service: Service):
    """A one-time code to send to any of the Organization's Agents in Slack, valid for ten minutes."""
    return service.issue_code(organization_id, context)


@slack_link_router.delete("/{link_id}", status_code=status.HTTP_204_NO_CONTENT)
def unlink_slack(organization_id: UUID, link_id: UUID, context: Context, service: Service):
    service.unlink(organization_id, link_id, context)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
