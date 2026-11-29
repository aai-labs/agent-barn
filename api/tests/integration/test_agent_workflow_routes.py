"""An Agent drives workflows for the Member it is chatting with, through the ingest app.

The Agent authenticates with its ingest key and acts only with a chat grant; every call uses the chatting
Member's own authority, and a run always runs as the Agent being chatted with.
"""

from uuid import UUID, uuid4

from hamcrest import assert_that, ends_with, equal_to, has_entries, is_
from injector import InstanceProvider
from sqlmodel import Session, select
from starlette.testclient import TestClient

from api.domains.agents.models import Agent, AgentStatus
from api.domains.agents.repository import AgentRepository
from api.domains.auth.models import CurrentUserContext
from api.domains.chat_grants.contract import (
    CHAT_GRANT_HEADER,
    ChatGrantRejected,
    ChatGrantVerifier,
    ChatOrigin,
    ChattingMember,
)
from api.domains.rbac.catalog import AGENT_EDITOR_ROLE_ID, AGENT_VIEWER_ROLE_ID
from api.domains.users.organization_users.repository import OrganizationUserRepository
from api.domains.users.repository import UserRepository
from api.domains.workflows.models import WorkflowDraft
from api.domains.workflows.repository import WorkflowRepository
from api.domains.workflows.run_models import WorkflowRunChatOrigin
from api.infrastructure.crypto import encrypt_token
from api.ingest_app import create_ingest_app
from api.tests.core.givenpy import given, then, when
from api.tests.helpers.workflows import draft, set_authoring
from api.tests.integration.test_organization_workflow_runs import grant, second_agent
from api.tests.integration.test_workflow_approval_steps import DRAFT, REVIEW, _waiting_run
from api.tests.integration.test_workflow_runs import _RUN_GIVEN, start
from api.tests.integration.test_workflows import create, member_headers
from api.tests.steps.agent import TEST_ENCRYPTION_KEY
from api.tests.steps.communication import there_is_a_connection
from api.tests.steps.organization import there_is_an_organization

INGEST_KEY = "chat-agent-ingest-key"


class ChatGrants:
    """A stand-in verifier for these route tests (Chat grants have their own tests): each grant names a
    User and an Agent, and the User's Membership is read from current state on every call."""

    def __init__(self, injector) -> None:
        self.injector = injector
        self.grants: dict[str, tuple[UUID, UUID, ChatOrigin]] = {}

    def issue(self, user_id: UUID, agent_id: UUID, origin: ChatOrigin) -> str:
        token = f"grant-{uuid4()}"
        self.grants[token] = (user_id, agent_id, origin)
        return token

    def verify(self, agent: Agent, grant: str) -> ChattingMember:
        found = self.grants.get(grant)
        if found is None or found[1] != agent.id:
            raise ChatGrantRejected("This chat grant is not for this Agent")
        user_id, _, origin = found
        user = self.injector.get(UserRepository).get(user_id)
        memberships = {
            item.organization_id: item for item in self.injector.get(OrganizationUserRepository).get_by_user_id(user_id)
        }
        if user is None or agent.organization_id not in memberships:
            raise ChatGrantRejected("The Member no longer belongs to this Agent's Organization")
        context = CurrentUserContext(
            user=user,
            organization_ids=list(memberships),
            user_organization_map=memberships,
            current_user_organization=memberships[agent.organization_id],
        )
        return ChattingMember(agent=agent, context=context, origin=origin)


def a_chat_agent(context) -> None:
    """The context's Agent is running, has an ingest key and a Web Chat connection, and grants can be issued."""
    agent = context.agent
    agent.status = AgentStatus.RUNNING
    agent.ingest_key_encrypted = encrypt_token(INGEST_KEY, TEST_ENCRYPTION_KEY)
    context.injector.get(AgentRepository).save(agent)
    there_is_a_connection()(context)
    context.chat_grants = ChatGrants(context.injector)
    # A Protocol is not runtime-checkable, so injector cannot bind an instance to it without a provider.
    context.injector.binder.bind(ChatGrantVerifier, to=InstanceProvider(context.chat_grants))
    context.ingest_client = TestClient(create_ingest_app(injector=context.injector))


GIVEN = [*_RUN_GIVEN, a_chat_agent]


def origin(context, thread: str | None = "thread-7") -> ChatOrigin:
    return ChatOrigin(connection_id=context.connection.id, location="chat-42", thread=thread)


def chat_headers(context, user_id: UUID | None = None, key: str = INGEST_KEY, thread: str | None = "thread-7"):
    grant_token = context.chat_grants.issue(user_id or context.user.id, context.agent.id, origin(context, thread))
    return {"Authorization": f"Bearer {key}", CHAT_GRANT_HEADER: grant_token}


def url(context, path: str, agent=None) -> str:
    return f"/ingest/v1/agents/{(agent or context.agent).id}{path}"


def run_body(saved: dict, **changes) -> dict:
    return {
        "workflow_id": saved["id"],
        "version_id": saved["version"]["id"],
        "client_request_id": str(uuid4()),
        "inputs": {"period": "This week"},
        **changes,
    }


def start_from_chat(context, saved: dict, headers: dict | None = None, **changes):
    body = run_body(saved, **changes)
    response = context.ingest_client.post(
        url(context, "/workflow-runs"), headers=headers or chat_headers(context), json=body
    )
    return response, body


def origins(context) -> list[WorkflowRunChatOrigin]:
    with Session(context.postgres_delegate.engine) as session:
        return list(session.exec(select(WorkflowRunChatOrigin)))


# --- authentication ---


def test_without_a_chat_grant_the_agent_can_do_nothing() -> None:
    with given(GIVEN) as context:
        saved = create(context)
        key_only = {"Authorization": f"Bearer {INGEST_KEY}"}
        for method, path, body in [
            ("GET", "/workflows", None),
            ("GET", f"/workflows/{saved['id']}", None),
            ("POST", "/workflows", {"draft": draft()}),
            ("POST", "/workflow-runs", run_body(saved)),
            ("GET", "/workflow-runs", None),
            ("GET", f"/workflow-runs/{uuid4()}", None),
        ]:
            response = context.ingest_client.request(method, url(context, path), headers=key_only, json=body)
            assert_that(response.status_code, equal_to(403), path)
        assert_that(origins(context), equal_to([]))


def test_a_rejected_grant_is_forbidden_and_a_wrong_key_is_unauthenticated() -> None:
    with given(GIVEN) as context:
        with then("a grant the verifier rejects is refused with its reason"):
            headers = {"Authorization": f"Bearer {INGEST_KEY}", CHAT_GRANT_HEADER: "forged"}
            response = context.ingest_client.get(url(context, "/workflows"), headers=headers)
            assert_that(response.status_code, equal_to(403))
            assert_that(response.json()["detail"], equal_to("This chat grant is not for this Agent"))

        with then("another key for the Agent is refused before anything else"):
            response = context.ingest_client.get(url(context, "/workflows"), headers=chat_headers(context, key="wrong"))
            assert_that(response.status_code, equal_to(401))

        with then("an Agent cannot use its key and grant for another Agent"):
            other = second_agent(context)
            response = context.ingest_client.get(url(context, "/workflows", other), headers=chat_headers(context))
            assert_that(response.status_code, equal_to(401))


# --- definitions ---


def test_the_agent_lists_and_reads_the_organizations_workflows_for_the_member() -> None:
    with given(GIVEN) as context:
        saved = create(context)
        archived = create(context)
        context.client.post(
            f"/api/v1/organizations/{context.organization.id}/workflows/{archived['id']}/archive",
            headers={"Authorization": f"Bearer {context.access_token}"},
            json={"expected_revision": 1},
        )
        member_headers(context)

        with then("a Member with no Agent access sees unarchived workflows by default"):
            listed = context.ingest_client.get(
                url(context, "/workflows"), headers=chat_headers(context, context.member.id)
            )
            assert_that(listed.status_code, equal_to(200), listed.text)
            assert_that([item["id"] for item in listed.json()["items"]], equal_to([saved["id"]]))
            archived_list = context.ingest_client.get(
                url(context, "/workflows?archived=true"), headers=chat_headers(context, context.member.id)
            )
            assert_that([item["id"] for item in archived_list.json()["items"]], equal_to([archived["id"]]))

        with then("one workflow's latest version carries its steps and inputs"):
            detail = context.ingest_client.get(
                url(context, f"/workflows/{saved['id']}"), headers=chat_headers(context, context.member.id)
            )
            assert_that(detail.status_code, equal_to(200))
            assert_that(detail.json()["version"]["id"], equal_to(saved["version"]["id"]))
            assert_that([item["key"] for item in detail.json()["version"]["draft"]["inputs"]], equal_to(["period"]))


def test_another_organizations_workflow_is_not_found() -> None:
    with given(GIVEN) as context:
        home = context.organization
        there_is_an_organization(name="Other Organization")(context)
        other_org, other_membership = context.organization, context.organization_user
        context.organization = home
        foreign = context.injector.get(WorkflowRepository).create(
            other_org.id, other_membership.id, WorkflowDraft.model_validate(draft()), context.user.id, None
        )
        version, _ = context.injector.get(WorkflowRepository).versions(foreign.id, other_org.id, size=1)
        saved = {"id": str(foreign.id), "version": {"id": str(version[0].id)}}

        detail = context.ingest_client.get(url(context, f"/workflows/{foreign.id}"), headers=chat_headers(context))
        assert_that(detail.status_code, equal_to(404))
        response, _ = start_from_chat(context, saved)
        assert_that(response.status_code, equal_to(404))
        listed = context.ingest_client.get(url(context, "/workflows"), headers=chat_headers(context))
        assert_that(listed.json()["total"], equal_to(0))


def test_a_workflow_created_from_chat_belongs_to_the_member_and_defaults_to_this_agent() -> None:
    with given(GIVEN) as context:
        member_headers(context)
        grant(context, context.agent, AGENT_VIEWER_ROLE_ID)

        with when("the Agent saves a draft for the Member"):
            response = context.ingest_client.post(
                url(context, "/workflows"), headers=chat_headers(context, context.member.id), json={"draft": draft()}
            )

        with then("the Member is its creator and the Agent its default Agent"):
            assert_that(response.status_code, equal_to(201), response.text)
            assert_that(
                response.json()["created_by"],
                has_entries(membership_id=str(context.member_membership.id), user_id=str(context.member.id)),
            )
            assert_that(response.json()["default_agent_id"], equal_to(str(context.agent.id)))
            assert_that(response.json()["allowed_actions"], equal_to(["save_version", "archive"]))

        with then("it carries the page to share, which reading it again gives too"):
            created = response.json()
            path = f"/dashboard/{context.organization.id}/workflows?workflow={created['id']}"
            assert_that(created, has_entries(page_path=path, page_url=ends_with(path)))
            read = context.ingest_client.get(
                url(context, f"/workflows/{created['id']}"), headers=chat_headers(context, context.member.id)
            )
            assert_that(read.json(), has_entries(page_path=path, page_url=ends_with(path)))

        with then("a body naming another default Agent is rejected"):
            other = second_agent(context)
            rejected = context.ingest_client.post(
                url(context, "/workflows"),
                headers=chat_headers(context, context.member.id),
                json={"draft": draft(), "default_agent_id": str(other.id)},
            )
            assert_that(rejected.status_code, equal_to(422))

        with then("the authoring gate applies as on the web"):
            set_authoring(context, False)
            gated = context.ingest_client.post(
                url(context, "/workflows"), headers=chat_headers(context, context.member.id), json={"draft": draft()}
            )
            assert_that(gated.status_code, equal_to(409))


# --- runs ---


def test_a_run_started_from_chat_runs_as_this_agent_and_records_where_it_came_from() -> None:
    with given(GIVEN) as context:
        saved = create(context)

        with when("the Agent starts a run for the Owner"):
            response, _ = start_from_chat(context, saved, title="Week 12")

        with then("it runs as the Agent being chatted with, started by the Member"):
            assert_that(response.status_code, equal_to(202), response.text)
            run = response.json()
            assert_that(
                (run["agent_id"], run["title"], run["state"], run["started_from_chat"], run["awaiting_decision"]),
                equal_to((str(context.agent.id), "Week 12", "QUEUED", True, False)),
            )
            assert_that(run["run_page_url"].endswith(run["run_page_path"]), is_(True))
            assert_that(
                run["run_page_path"],
                equal_to(f"/dashboard/{context.organization.id}/workflows?workflowRun={run['id']}"),
            )
            web = context.client.get(
                f"/api/v1/organizations/{context.organization.id}/workflow-runs/{run['id']}",
                headers={"Authorization": f"Bearer {context.access_token}"},
            )
            assert_that(web.json()["initiating_user_id"], equal_to(str(context.user.id)))

        with then("its chat origin is recorded with the chatting Member"):
            [stored] = origins(context)
            assert_that(
                (stored.run_id, stored.connection_id, stored.location, stored.thread, stored.membership_id),
                equal_to((UUID(run["id"]), context.connection.id, "chat-42", "thread-7", context.organization_user.id)),
            )

        with then("a body naming an Agent is rejected"):
            other = second_agent(context)
            named, _ = start_from_chat(context, saved, agent_id=str(other.id))
            assert_that(named.status_code, equal_to(422))
            assert_that(len(origins(context)), equal_to(1))


def test_a_retried_start_returns_the_same_run_and_one_origin() -> None:
    with given(GIVEN) as context:
        saved = create(context)
        first, body = start_from_chat(context, saved)
        retry = context.ingest_client.post(url(context, "/workflow-runs"), headers=chat_headers(context), json=body)
        assert_that((first.status_code, retry.status_code), equal_to((202, 202)))
        assert_that(retry.json()["id"], equal_to(first.json()["id"]))
        assert_that(len(origins(context)), equal_to(1))

        changed = context.ingest_client.post(
            url(context, "/workflow-runs"), headers=chat_headers(context), json={**body, "inputs": {"period": "Other"}}
        )
        assert_that(changed.status_code, equal_to(409))


def test_starting_needs_the_members_agent_update_and_reading_their_agent_read() -> None:
    with given(GIVEN) as context:
        saved = create(context)
        web_run, _, _ = start(context, saved)
        member_headers(context)
        headers = lambda: chat_headers(context, context.member.id)

        with then("a Member who cannot see the Agent cannot start a run or see its runs"):
            assert_that(start_from_chat(context, saved, headers=headers())[0].status_code, equal_to(404))
            listed = context.ingest_client.get(url(context, "/workflow-runs"), headers=headers())
            assert_that(listed.json()["total"], equal_to(0))
            detail = context.ingest_client.get(
                url(context, f"/workflow-runs/{web_run.json()['id']}"), headers=headers()
            )
            assert_that(detail.status_code, equal_to(404))

        with then("a Viewer reads the Agent's runs but cannot start one"):
            grant(context, context.agent, AGENT_VIEWER_ROLE_ID)
            assert_that(start_from_chat(context, saved, headers=headers())[0].status_code, equal_to(403))
            listed = context.ingest_client.get(url(context, "/workflow-runs"), headers=headers())
            assert_that([item["id"] for item in listed.json()["items"]], equal_to([web_run.json()["id"]]))
            assert_that(listed.json()["items"][0]["started_from_chat"], equal_to(False))
            detail = context.ingest_client.get(
                url(context, f"/workflow-runs/{web_run.json()['id']}"), headers=headers()
            )
            assert_that(detail.status_code, equal_to(200))
            assert_that(origins(context), equal_to([]))


def test_an_editor_starts_a_run_and_the_tier_and_agent_state_still_apply() -> None:
    with given(GIVEN) as context:
        saved = create(context)
        member_headers(context)
        grant(context, context.agent, AGENT_EDITOR_ROLE_ID)

        response, _ = start_from_chat(context, saved, headers=chat_headers(context, context.member.id))
        assert_that(response.status_code, equal_to(202), response.text)
        [stored] = origins(context)
        assert_that(stored.membership_id, equal_to(context.member_membership.id))

        context.agent.status = AgentStatus.STOPPED
        context.injector.get(AgentRepository).save(context.agent)
        stopped, _ = start_from_chat(context, saved, headers=chat_headers(context, context.member.id))
        assert_that(stopped.status_code, equal_to(409))


def test_only_this_agents_runs_are_reported_and_a_waiting_run_links_to_its_page() -> None:
    with given(GIVEN) as context:
        other = second_agent(context)
        elsewhere, _, _ = start(context, create(context), agent=other)
        waiting = _waiting_run(context, DRAFT, REVIEW)

        with then("a run on another Agent is not found through this Agent"):
            detail = context.ingest_client.get(
                url(context, f"/workflow-runs/{elsewhere.json()['id']}"), headers=chat_headers(context)
            )
            assert_that(detail.status_code, equal_to(404))
            listed = context.ingest_client.get(url(context, "/workflow-runs"), headers=chat_headers(context))
            assert_that([item["id"] for item in listed.json()["items"]], equal_to([waiting["id"]]))

        with then("a run waiting at an Approval step says so and gives its page, with step results"):
            detail = context.ingest_client.get(
                url(context, f"/workflow-runs/{waiting['id']}"), headers=chat_headers(context)
            ).json()
            assert_that(
                (detail["state"], detail["awaiting_decision"], detail["waiting_for"]),
                equal_to(("AWAITING_APPROVAL", True, "approval_step")),
            )
            assert_that(detail["run_page_path"], equal_to(waiting_path(context, waiting["id"])))
            assert_that(
                [(step["type"], step["state"], step["summary"]) for step in detail["steps"]],
                equal_to([("agent", "COMPLETED", "First draft"), ("approval", "WAITING", None)]),
            )
            assert_that("allowed_actions" in detail, is_(False))

        with then("waiting runs can be listed alone"):
            awaiting = context.ingest_client.get(
                url(context, "/workflow-runs?awaiting_decision=true"), headers=chat_headers(context)
            )
            assert_that([item["id"] for item in awaiting.json()["items"]], equal_to([waiting["id"]]))

        with then("no decision route exists for the Agent"):
            approval_id = waiting["step_approval"]["id"]
            decision = context.ingest_client.post(
                url(context, f"/workflow-runs/{waiting['id']}/step-approvals/{approval_id}/decision"),
                headers=chat_headers(context),
                json={"decision": "approve"},
            )
            assert_that(decision.status_code, equal_to(404))


def waiting_path(context, run_id: str) -> str:
    return f"/dashboard/{context.organization.id}/workflows?workflowRun={run_id}"


# --- end to end, with a real chat grant ---


def a_running_agent_with_an_ingest_key(context) -> None:
    """Like a_chat_agent, but grants come from the platform's own Chat Grant service."""
    agent = context.agent
    agent.status = AgentStatus.RUNNING
    agent.ingest_key_encrypted = encrypt_token(INGEST_KEY, TEST_ENCRYPTION_KEY)
    context.injector.get(AgentRepository).save(agent)
    context.ingest_client = TestClient(create_ingest_app(injector=context.injector))


def test_a_member_s_web_chat_message_lets_the_agent_start_a_run_for_them() -> None:
    from api.domains.communications.delivery_repository import CommunicationDeliveryRepository

    with given([*_RUN_GIVEN, a_running_agent_with_an_ingest_key]) as context:
        saved = create(context)

        with when("the Member writes in Web Chat and the Agent's runtime picks the message up"):
            sent = context.client.post(
                f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/web-chat/messages",
                headers={"Authorization": f"Bearer {context.access_token}"},
                json={"text": "run the weekly report", "thread_id": "thread-a"},
            )
            assert_that(sent.status_code, equal_to(202), sent.text)
            claimed = context.injector.get(CommunicationDeliveryRepository).claim_next_inbound(
                agent_id=context.agent.id
            )
            assert claimed is not None
            session_key = f"connection:{claimed.connection_id}:{context.user.id}:thread-a"

        with when("the Agent asks for a grant for that conversation and starts the run with it"):
            granted = context.ingest_client.post(
                url(context, "/chat-grants"),
                headers={"Authorization": f"Bearer {INGEST_KEY}"},
                json={"session_key": session_key},
            )
            assert_that(granted.status_code, equal_to(200), granted.text)
            headers = {"Authorization": f"Bearer {INGEST_KEY}", CHAT_GRANT_HEADER: granted.json()["grant"]}
            response, _ = start_from_chat(context, saved, headers=headers)

        with then("the run is the Member's, on this Agent, and remembers the conversation"):
            assert_that(response.status_code, equal_to(202), response.text)
            assert_that(response.json()["started_from_chat"], is_(True))
            [stored] = origins(context)
            assert_that(
                (stored.connection_id, stored.location, stored.thread, stored.membership_id),
                equal_to((claimed.connection_id, str(context.user.id), "thread-a", context.organization_user.id)),
            )
