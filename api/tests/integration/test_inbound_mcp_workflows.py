from uuid import uuid4

from hamcrest import assert_that, contains_string, equal_to, has_item, is_, not_, not_none

from api.domains.agents.models import AgentStatus
from api.domains.agents.repository import AgentRepository
from api.domains.rbac.catalog import AGENT_VIEWER_ROLE_ID
from api.domains.users.organization_users.models import OrganizationRole
from api.tests.core.givenpy import given
from api.tests.helpers.workflows import draft
from api.tests.integration.test_workflow_runs import _RUN_GIVEN, settle
from api.tests.integration.test_workflows import auth, base, create
from api.tests.steps.agent import there_is_agent_access
from api.tests.steps.mcp import call_tool, mcp_request, there_is_a_personal_api_key
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user


def _running_agent(context):
    context.agent.status = AgentStatus.RUNNING
    context.injector.get(AgentRepository).save(context.agent)


def _start(context, workflow: dict, client_request_id: str | None = None) -> dict:
    return call_tool(
        context,
        "start_workflow_run",
        {
            "workflow_id": workflow["id"],
            "agent_id": str(context.agent.id),
            "client_request_id": client_request_id or str(uuid4()),
            "inputs": {"period": "This week"},
        },
    )


def _switch_to_member(context, access_role_id=None):
    there_is_a_user(email="member@example.com", role=OrganizationRole.MEMBER)(context)
    there_is_an_access_token_for_user()(context)
    if access_role_id is not None:
        there_is_agent_access(access_role_id=access_role_id)(context)
    there_is_a_personal_api_key()(context)


def _error(result: dict) -> str:
    assert_that(result.get("isError", False), equal_to(True))
    return result["content"][0]["text"]


def test_a_run_starts_on_the_latest_version_and_a_retry_returns_the_same_run():
    with given([*_RUN_GIVEN, _running_agent, there_is_a_personal_api_key()]) as context:
        workflow = create(context)
        listed = call_tool(context, "list_workflows")["structuredContent"]["items"]
        read = call_tool(context, "get_workflow", {"workflow_id": workflow["id"]})["structuredContent"]
        request_id = str(uuid4())
        first = _start(context, workflow, request_id)["structuredContent"]
        retry = _start(context, workflow, request_id)["structuredContent"]
        runs = call_tool(context, "list_workflow_runs", {"workflow_id": workflow["id"]})["structuredContent"]

        assert_that([item["id"] for item in listed], equal_to([workflow["id"]]))
        assert_that(read["version"]["id"], equal_to(workflow["version"]["id"]))
        assert_that(first["version_id"], equal_to(workflow["version"]["id"]))
        assert_that(first["inputs"], equal_to({"period": "This week"}))
        assert_that(retry["id"], equal_to(first["id"]))
        assert_that([item["id"] for item in runs["items"]], equal_to([first["id"]]))


def test_a_settled_run_reads_as_settled():
    with given([*_RUN_GIVEN, _running_agent, there_is_a_personal_api_key()]) as context:
        run = _start(context, create(context))["structuredContent"]
        settle(context, run["id"])

        settled = call_tool(context, "get_workflow_run", {"run_id": run["id"]})["structuredContent"]

        assert_that(settled["settled_at"], is_(not_none()))


def test_a_viewer_reads_runs_but_cannot_start_one():
    with given([*_RUN_GIVEN, _running_agent, there_is_a_personal_api_key()]) as context:
        workflow = create(context)
        run = _start(context, workflow)["structuredContent"]
        _switch_to_member(context, AGENT_VIEWER_ROLE_ID)

        read = call_tool(context, "get_workflow_run", {"run_id": run["id"]})
        started = _start(context, workflow)

        assert_that(read["structuredContent"]["id"], equal_to(run["id"]))
        assert_that(_error(started), contains_string("403"))


def test_a_run_on_an_agent_the_member_cannot_read_is_not_found():
    with given([*_RUN_GIVEN, _running_agent, there_is_a_personal_api_key()]) as context:
        run = _start(context, create(context))["structuredContent"]
        _switch_to_member(context)

        assert_that(_error(call_tool(context, "get_workflow_run", {"run_id": run["id"]})), contains_string("404"))


def test_a_read_only_key_reads_workflows_but_cannot_start_a_run():
    with given([*_RUN_GIVEN, _running_agent, there_is_a_personal_api_key("READ_ONLY")]) as context:
        workflow = create(context)
        tools = [tool["name"] for tool in mcp_request(context, "tools/list").json()["result"]["tools"]]

        assert_that(tools, has_item("list_workflow_runs"))
        assert_that(tools, not_(has_item("start_workflow_run")))
        assert_that(_error(_start(context, workflow)), contains_string("read-only"))


def test_a_retry_after_a_newer_version_was_saved_returns_the_run_it_started():
    with given([*_RUN_GIVEN, _running_agent, there_is_a_personal_api_key()]) as context:
        workflow = create(context)
        request_id = str(uuid4())
        first = _start(context, workflow, request_id)["structuredContent"]
        newer = context.client.post(
            base(context) + f"/workflows/{workflow['id']}/versions",
            headers=auth(context),
            json={"expected_revision": 1, "draft": draft("Weekly report v2")},
        )
        retry = _start(context, workflow, request_id)

        assert_that(newer.status_code, equal_to(201))
        assert_that(retry.get("isError", False), equal_to(False))
        assert_that(retry["structuredContent"]["id"], equal_to(first["id"]))
        assert_that(retry["structuredContent"]["version_id"], equal_to(workflow["version"]["id"]))
