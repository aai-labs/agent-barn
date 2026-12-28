"""An Agent drives workflows for the Member it is chatting with, through the ingest app.

The Agent authenticates with its ingest key and acts only with a chat grant; every call uses the chatting
Member's own authority, and a run always runs as the Agent being chatted with.
"""

from uuid import UUID, uuid4

from hamcrest import assert_that, ends_with, equal_to, has_entries, is_
from injector import InstanceProvider
from sqlmodel import Session, col, select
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
from api.domains.workflows.proposal_models import WorkflowProposal
from api.domains.workflows.repository import WorkflowRepository
from api.domains.workflows.run_models import WorkflowRunChatOrigin
from api.infrastructure.crypto import encrypt_token
from api.internal_app import create_internal_app
from api.tests.core.givenpy import given, then, when
from api.tests.helpers.workflows import draft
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
    context.ingest_client = TestClient(create_internal_app(injector=context.injector))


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


def run_started_from_chat(context, saved: dict, headers: dict | None = None, **changes) -> dict:
    """A run the Agent proposed from chat and the Owner confirmed on the web; the Agent's read of it."""
    response, _ = start_from_chat(context, saved, headers=headers, **changes)
    assert_that(response.status_code, equal_to(202), response.text)
    confirmed = confirm_on_web(context, response.json())
    assert_that(confirmed.status_code, equal_to(200), confirmed.text)
    run = context.ingest_client.get(
        url(context, f"/workflow-runs/{confirmed.json()['run_id']}"), headers=headers or chat_headers(context)
    )
    return run.json()


def origins(context) -> list[WorkflowRunChatOrigin]:
    with Session(context.postgres_delegate.engine) as session:
        return list(session.exec(select(WorkflowRunChatOrigin)))


def proposals(context) -> list[WorkflowProposal]:
    with Session(context.postgres_delegate.engine) as session:
        return list(session.exec(select(WorkflowProposal).order_by(col(WorkflowProposal.created_at))))


def confirm_on_web(context, proposal: dict, headers: dict | None = None):
    """The Member confirms a proposal on its page, signed in (the Owner unless other headers are given)."""
    return context.client.post(
        f"/api/v1/organizations/{context.organization.id}/workflow-proposals/{proposal['id']}/confirm",
        headers=headers or {"Authorization": f"Bearer {context.access_token}"},
    )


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


def test_a_workflow_proposed_from_chat_is_created_only_when_the_member_confirms_it() -> None:
    with given(GIVEN) as context:
        member = member_headers(context)
        grant(context, context.agent, AGENT_VIEWER_ROLE_ID)

        with when("the Agent proposes a draft for the Member"):
            response = context.ingest_client.post(
                url(context, "/workflows"), headers=chat_headers(context, context.member.id), json={"draft": draft()}
            )

        with then("nothing is created yet: the Agent gets a pending proposal and its page to share"):
            assert_that(response.status_code, equal_to(202), response.text)
            proposal = response.json()
            path = f"/dashboard/{context.organization.id}/workflows?workflowProposal={proposal['id']}"
            assert_that(
                proposal,
                has_entries(
                    kind="create_workflow",
                    state="PENDING",
                    name=draft()["name"],
                    workflow_id=None,
                    page_path=path,
                    page_url=ends_with(path),
                    result_url=None,
                ),
            )
            listed = context.client.get(f"/api/v1/organizations/{context.organization.id}/workflows", headers=member)
            assert_that(listed.json()["total"], equal_to(0))

        with when("the Member confirms it, signed in"):
            confirmed = confirm_on_web(context, proposal, member)

        with then("it is the Member's workflow, with this Agent as its default Agent"):
            assert_that(confirmed.status_code, equal_to(200), confirmed.text)
            assert_that(confirmed.json(), has_entries(state="CONFIRMED", confirmed_in="web"))
            workflow_id = confirmed.json()["workflow_id"]
            created = context.client.get(
                f"/api/v1/organizations/{context.organization.id}/workflows/{workflow_id}", headers=member
            ).json()
            assert_that(
                created["created_by"],
                has_entries(membership_id=str(context.member_membership.id), user_id=str(context.member.id)),
            )
            assert_that(created["default_agent_id"], equal_to(str(context.agent.id)))

        with then("the Agent reads the outcome, with the workflow's page"):
            read = context.ingest_client.get(
                url(context, f"/workflow-proposals/{proposal['id']}"), headers=chat_headers(context, context.member.id)
            ).json()
            page = f"/dashboard/{context.organization.id}/workflows?workflow={workflow_id}"
            assert_that(read, has_entries(state="CONFIRMED", result_url=ends_with(page)))
            shown = context.ingest_client.get(
                url(context, f"/workflows/{workflow_id}"), headers=chat_headers(context, context.member.id)
            )
            assert_that(shown.json(), has_entries(page_path=page, page_url=ends_with(page)))

        with then("a body naming another default Agent is rejected"):
            other = second_agent(context)
            rejected = context.ingest_client.post(
                url(context, "/workflows"),
                headers=chat_headers(context, context.member.id),
                json={"draft": draft(), "default_agent_id": str(other.id)},
            )
            assert_that(rejected.status_code, equal_to(422))


# --- runs ---


def test_a_run_proposed_from_chat_starts_as_this_agent_once_confirmed_and_records_where_it_came_from() -> None:
    with given(GIVEN) as context:
        saved = create(context)

        with when("the Agent proposes a run for the Owner"):
            response, _ = start_from_chat(context, saved, title="Week 12")

        with then("nothing starts yet: the proposal shows the workflow, version, title and inputs"):
            assert_that(response.status_code, equal_to(202), response.text)
            proposal = response.json()
            assert_that(
                proposal,
                has_entries(
                    kind="start_run",
                    state="PENDING",
                    name="Weekly report",
                    workflow_id=saved["id"],
                    version_number=1,
                    title="Week 12",
                    run_id=None,
                ),
            )
            assert_that(
                [(item["key"], item["value"]) for item in proposal["inputs"]], equal_to([("period", "This week")])
            )
            assert_that(origins(context), equal_to([]))

        with when("the Owner confirms it, signed in"):
            confirmed = confirm_on_web(context, proposal)

        with then("it runs as the Agent being chatted with, started by the Member"):
            assert_that(confirmed.status_code, equal_to(200), confirmed.text)
            run_id = confirmed.json()["run_id"]
            run = context.ingest_client.get(url(context, f"/workflow-runs/{run_id}"), headers=chat_headers(context))
            assert_that(
                (run.json()["agent_id"], run.json()["title"], run.json()["started_from_chat"]),
                equal_to((str(context.agent.id), "Week 12", True)),
            )
            web = context.client.get(
                f"/api/v1/organizations/{context.organization.id}/workflow-runs/{run_id}",
                headers={"Authorization": f"Bearer {context.access_token}"},
            )
            assert_that(web.json()["initiating_user_id"], equal_to(str(context.user.id)))

        with then("its chat origin is the conversation it was proposed in, with the chatting Member"):
            [stored] = origins(context)
            assert_that(
                (stored.run_id, stored.connection_id, stored.location, stored.thread, stored.membership_id),
                equal_to((UUID(run_id), context.connection.id, "chat-42", "thread-7", context.organization_user.id)),
            )

        with then("a body naming an Agent is rejected"):
            other = second_agent(context)
            named, _ = start_from_chat(context, saved, agent_id=str(other.id))
            assert_that(named.status_code, equal_to(422))


def test_a_repeated_proposal_is_the_same_one_and_confirming_twice_starts_one_run() -> None:
    with given(GIVEN) as context:
        saved = create(context)
        first, body = start_from_chat(context, saved)
        retry = context.ingest_client.post(url(context, "/workflow-runs"), headers=chat_headers(context), json=body)
        assert_that((first.status_code, retry.status_code), equal_to((202, 202)))
        assert_that(retry.json()["id"], equal_to(first.json()["id"]))

        changed = context.ingest_client.post(
            url(context, "/workflow-runs"), headers=chat_headers(context), json={**body, "inputs": {"period": "Other"}}
        )
        assert_that(changed.status_code, equal_to(409))

        once = confirm_on_web(context, first.json())
        again = confirm_on_web(context, first.json())
        assert_that((once.status_code, again.status_code), equal_to((200, 200)))
        assert_that(again.json()["run_id"], equal_to(once.json()["run_id"]))
        assert_that(len(origins(context)), equal_to(1))


def test_proposing_needs_what_starting_needs_and_reading_their_agent_read() -> None:
    with given(GIVEN) as context:
        saved = create(context)
        web_run, _, _ = start(context, saved)
        member_headers(context)
        headers = lambda: chat_headers(context, context.member.id)

        with then("a Member who cannot see the Agent cannot propose a run or see its runs"):
            assert_that(start_from_chat(context, saved, headers=headers())[0].status_code, equal_to(404))
            listed = context.ingest_client.get(url(context, "/workflow-runs"), headers=headers())
            assert_that(listed.json()["total"], equal_to(0))
            detail = context.ingest_client.get(
                url(context, f"/workflow-runs/{web_run.json()['id']}"), headers=headers()
            )
            assert_that(detail.status_code, equal_to(404))

        with then("a Viewer reads the Agent's runs but cannot propose one"):
            grant(context, context.agent, AGENT_VIEWER_ROLE_ID)
            assert_that(start_from_chat(context, saved, headers=headers())[0].status_code, equal_to(403))
            listed = context.ingest_client.get(url(context, "/workflow-runs"), headers=headers())
            assert_that([item["id"] for item in listed.json()["items"]], equal_to([web_run.json()["id"]]))
            assert_that(listed.json()["items"][0]["started_from_chat"], equal_to(False))
            detail = context.ingest_client.get(
                url(context, f"/workflow-runs/{web_run.json()['id']}"), headers=headers()
            )
            assert_that(detail.status_code, equal_to(200))
            assert_that(proposals(context), equal_to([]))


def test_an_editor_s_proposal_starts_their_run_and_the_agent_state_still_applies() -> None:
    with given(GIVEN) as context:
        saved = create(context)
        member = member_headers(context)
        grant(context, context.agent, AGENT_EDITOR_ROLE_ID)

        response, _ = start_from_chat(context, saved, headers=chat_headers(context, context.member.id))
        assert_that(response.status_code, equal_to(202), response.text)
        assert_that(confirm_on_web(context, response.json(), member).status_code, equal_to(200))
        [stored] = origins(context)
        assert_that(stored.membership_id, equal_to(context.member_membership.id))

        with then("a stopped Agent refuses the proposal, and a proposal made before it stopped cannot start"):
            pending, _ = start_from_chat(context, saved, headers=chat_headers(context, context.member.id))
            context.agent.status = AgentStatus.STOPPED
            context.injector.get(AgentRepository).save(context.agent)
            stopped, _ = start_from_chat(context, saved, headers=chat_headers(context, context.member.id))
            assert_that(stopped.status_code, equal_to(409))
            refused = confirm_on_web(context, pending.json(), member)
            assert_that(refused.status_code, equal_to(409))
            assert_that([item.state for item in proposals(context)], equal_to(["CONFIRMED", "PENDING"]))

        with then("once the Agent runs again the Member can still confirm it while it lasts"):
            context.agent.status = AgentStatus.RUNNING
            context.injector.get(AgentRepository).save(context.agent)
            confirmed = confirm_on_web(context, pending.json(), member).json()
            assert_that((confirmed["state"], confirmed["run_id"] is not None), equal_to(("CONFIRMED", True)))
            assert_that(len(origins(context)), equal_to(2))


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
    context.ingest_client = TestClient(create_internal_app(injector=context.injector))


def test_a_member_s_web_chat_message_lets_the_agent_propose_a_run_they_confirm() -> None:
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

        with when("the Agent asks for a grant for that conversation and proposes the run with it"):
            granted = context.ingest_client.post(
                url(context, "/chat-grants"),
                headers={"Authorization": f"Bearer {INGEST_KEY}"},
                json={"session_key": session_key},
            )
            assert_that(granted.status_code, equal_to(200), granted.text)
            headers = {"Authorization": f"Bearer {INGEST_KEY}", CHAT_GRANT_HEADER: granted.json()["grant"]}
            response, _ = start_from_chat(context, saved, headers=headers)

        with then("Agent Barn posts the proposal into that Web Chat thread itself, linking its page"):
            assert_that(response.status_code, equal_to(202), response.text)
            proposal = response.json()
            thread = context.client.get(
                f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/web-chat/messages",
                headers={"Authorization": f"Bearer {context.access_token}"},
                params={"thread_id": "thread-a"},
            )
            assert_that(thread.status_code, equal_to(200), thread.text)
            assert_that(any(proposal["page_path"] in item["content"] for item in thread.json()), is_(True))

        with then("once the Member confirms it, the run is theirs, on this Agent, and remembers the conversation"):
            confirmed = confirm_on_web(context, proposal)
            assert_that(confirmed.status_code, equal_to(200), confirmed.text)
            [stored] = origins(context)
            assert_that(
                (stored.connection_id, stored.location, stored.thread, stored.membership_id),
                equal_to((claimed.connection_id, str(context.user.id), "thread-a", context.organization_user.id)),
            )
