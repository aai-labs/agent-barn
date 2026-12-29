"""An Agent's native schedules, read from its pod and kept as a snapshot for when it is stopped.

Listing needs `activity.read`; pausing, resuming and removing need `agent.update`.
"""

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import status
from hamcrest import assert_that, close_to, contains_string, equal_to, has_length, is_not, none

from api.core.config import Config
from api.domains.agent_schedules.models import AgentScheduleSnapshot
from api.domains.agents.models import AgentStatus, AgentType
from api.domains.agents.repository import AgentRepository
from api.domains.rbac.catalog import AGENT_EDITOR_ROLE_ID, AGENT_VIEWER_ROLE_ID, PERMISSION_ID_BY_KEY, PermissionKey
from api.domains.rbac.models import AgentAccessRole, AgentAccessRolePermission
from api.domains.users.organization_users.models import OrganizationRole
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.kubernetes.client import KubernetesClient
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.steps.agent import there_is_agent_access, there_is_an_agent, there_is_an_agent_in_another_org
from api.tests.steps.agent_memory import agent_memory_api_setup, signed_in_as
from api.tests.steps.cost import there_are_cost_records

_SCHEDULES = "/api/v1/organizations/{organization_id}/agents/{agent_id}/schedules"
_TRIGGER_KEY = "trigger-key"


def _auth(context) -> dict[str, str]:
    return {"Authorization": f"Bearer {context.access_token}"}


def _url(context, agent_id=None, suffix: str = "") -> str:
    return _SCHEDULES.replace("{agent_id}", str(agent_id or context.agent.id)) + suffix


def _list(context, agent_id=None):
    return context.client.get(_url(context, agent_id), headers=_auth(context))


def _change(context, schedule_id: str, action: str, agent_id=None):
    if action == "remove":
        return context.client.delete(_url(context, agent_id, f"/{schedule_id}"), headers=_auth(context))
    return context.client.post(_url(context, agent_id, f"/{schedule_id}/{action}"), headers=_auth(context))


def _job(job_id: str = "job-1", name: str = "blocker-scan", runs: list[dict] | None = None, **overrides) -> dict:
    return {
        "id": job_id,
        "name": name,
        "schedule": "0 9 * * *",
        "state": "active",
        "managed": False,
        "last_run_at": "2026-12-16T09:00:04+00:00",
        "last_status": "ok",
        "next_run_at": "2026-12-17T09:00:00+00:00",
        "runs": runs or [],
        "last_output": "Two blockers.",
        "last_output_at": "2026-12-16T09:00:04+00:00",
        **overrides,
    }


class _Pod:
    """Each trigger server in the pod, by port, answering like agent-trigger-server.py."""

    def __init__(self, jobs_by_port: dict[int, list[dict]]):
        self.jobs_by_port = jobs_by_port
        self.change_status = 204
        self.calls: list[tuple[int, str, str]] = []
        self.bodies: list[bytes] = []
        # What the trigger server answers for the skills a job can attach: OpenClaw has none (an empty list).
        self.skills: tuple[int, list[dict]] = (
            200,
            [{"name": "himalaya", "description": "Email.", "category": "email"}],
        )

    def __call__(self, service, namespace, port, path, method, body, headers):
        assert headers["Authorization"] == f"Bearer {_TRIGGER_KEY}"
        self.calls.append((port, path, method))
        self.bodies.append(body)
        if method == "GET" and path.endswith("/skills"):
            code, skills = self.skills
            return code, json.dumps({"skills": skills}).encode(), {}
        if method == "GET" and path.endswith("/tools"):
            return (
                200,
                json.dumps(
                    {"tools": [{"name": "web_search", "description": "Search the web", "group": "Web"}]}
                ).encode(),
                {},
            )
        if method == "GET":
            return 200, json.dumps({"schedules": self.jobs_by_port.get(port, [])}).encode(), {}
        return self.change_status, b"", {}

    def reads(self) -> int:
        return sum(1 for _, _, method in self.calls if method == "GET")


def _reachable(context, agent) -> None:
    agent.communication_key_encrypted = encrypt_token(
        _TRIGGER_KEY, context.injector.get(Config).agent_token_encryption_key
    )
    context.injector.get(AgentRepository).save(agent)


def the_pod_answers(jobs_by_port: dict[int, list[dict]] | None = None):
    def step(context):
        _reachable(context, context.agent)
        context.pod = _Pod(jobs_by_port if jobs_by_port is not None else {8082: [_job()]})
        k8s = context.injector.get(KubernetesClient)
        k8s.proxy_to_agent.reset_mock(side_effect=True)
        k8s.proxy_to_agent.side_effect = context.pod
        context.k8s = k8s

    return step


def _running(**overrides):
    return there_is_an_agent(agent_type=AgentType.HERMES, status=AgentStatus.RUNNING, **overrides)


def _snapshot(context, agent_id=None) -> AgentScheduleSnapshot | None:
    return context.injector.get(PostgresRepositoryDelegate).find_one(
        AgentScheduleSnapshot, agent_id=agent_id or context.agent.id
    )


def _age_snapshot(context, seconds: int, agent_id=None) -> None:
    delegate = context.injector.get(PostgresRepositoryDelegate)
    snapshot = _snapshot(context, agent_id)
    assert snapshot is not None
    snapshot.captured_at = snapshot.captured_at - timedelta(seconds=seconds)
    delegate.save(snapshot)


def _set_status(context, agent_status: AgentStatus, agent=None) -> None:
    target = agent or context.agent
    target.status = agent_status
    context.injector.get(AgentRepository).save(target)


def test_lists_a_running_agents_schedules_from_its_own_trigger_server():
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        with when("the owner opens the Agent's schedules"):
            response = _list(context)

        with then("they come from the trigger server in the Agent's pod"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            body = response.json()
            (schedule,) = body["schedules"]
            assert_that(schedule["id"], equal_to("job-1"))
            assert_that(schedule["name"], equal_to("blocker-scan"))
            assert_that(schedule["agent_id"], equal_to(str(context.agent.id)))
            assert_that(schedule["state"], equal_to("active"))
            assert_that(schedule["last_output"], equal_to("Two blockers."))
            assert_that(schedule["can_manage"], equal_to(True))
            (source,) = body["sources"]
            assert_that(source["stale"], equal_to(False))
            assert_that(context.pod.calls, equal_to([(8082, "/agent-triggers/v1/schedules", "GET")]))


def test_a_read_within_fifteen_seconds_reuses_the_snapshot():
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        _list(context)
        _list(context)
        assert_that(context.pod.reads(), equal_to(1))

        _age_snapshot(context, seconds=16)
        _list(context)

        assert_that(context.pod.reads(), equal_to(2))


def test_a_stopped_agent_shows_its_last_snapshot_without_asking_the_pod():
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        _list(context)
        _set_status(context, AgentStatus.STOPPED)

        response = _list(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        body = response.json()
        assert_that(body["schedules"][0]["name"], equal_to("blocker-scan"))
        assert_that(body["schedules"][0]["can_manage"], equal_to(False))
        assert_that(body["sources"][0]["stale"], equal_to(True))
        assert_that(body["sources"][0]["captured_at"], is_not(none()))
        assert_that(context.pod.reads(), equal_to(1))


def test_an_agent_never_read_while_running_has_no_schedules_yet():
    with given(agent_memory_api_setup(there_is_an_agent(status=AgentStatus.STOPPED), the_pod_answers())) as context:
        response = _list(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(response.json()["schedules"], has_length(0))
        assert_that(response.json()["sources"][0]["captured_at"], none())
        assert_that(context.pod.calls, has_length(0))


def test_an_unreachable_pod_falls_back_to_the_snapshot():
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        _list(context)
        _age_snapshot(context, seconds=60)
        context.k8s.proxy_to_agent.side_effect = RuntimeError("no pod")

        response = _list(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(response.json()["schedules"], has_length(1))
        assert_that(response.json()["sources"][0]["stale"], equal_to(True))


def test_an_unreachable_pod_with_nothing_saved_is_unavailable():
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        context.k8s.proxy_to_agent.side_effect = RuntimeError("no pod")

        assert_that(_list(context).status_code, equal_to(status.HTTP_503_SERVICE_UNAVAILABLE))


def test_a_malformed_answer_from_the_pod_is_not_saved():
    with given(agent_memory_api_setup(_running(), the_pod_answers({8082: [{"id": "../x"}]}))) as context:
        response = _list(context)

        assert_that(response.status_code, equal_to(status.HTTP_503_SERVICE_UNAVAILABLE))
        assert_that(_snapshot(context), none())


def _parent_with_bot(context) -> None:
    parent = context.agent
    _running(name="Helper", parent_agent_id=parent.id, bot_slot=1)(context)
    context.bot = context.agent
    _reachable(context, context.bot)
    context.agent = parent


def test_a_parent_lists_its_bots_schedules_and_a_bot_only_its_own():
    with given(
        agent_memory_api_setup(
            _running(name="Parent"),
            the_pod_answers({8082: [_job("job-p", "sprint-check")], 8101: [_job("job-b", "email-check")]}),
            _parent_with_bot,
        )
    ) as context:
        with when("the parent's and the Bot's schedules are opened"):
            parent = _list(context).json()
            bot = _list(context, context.bot.id).json()

        with then("the parent shows both, each labelled with whose it is"):
            labelled = {(entry["name"], entry["agent_name"]) for entry in parent["schedules"]}
            assert_that(labelled, equal_to({("sprint-check", "Parent"), ("email-check", "Helper")}))
            assert_that([entry["name"] for entry in bot["schedules"]], equal_to(["email-check"]))
            assert_that(context.pod.reads(), equal_to(2))


@pytest.mark.parametrize(
    "action, path, method",
    [
        ("pause", "/agent-triggers/v1/schedules/job-1/pause", "POST"),
        ("resume", "/agent-triggers/v1/schedules/job-1/resume", "POST"),
        ("remove", "/agent-triggers/v1/schedules/job-1", "DELETE"),
    ],
)
def test_a_change_goes_to_the_pod_and_refreshes_the_snapshot(action, path, method):
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        _list(context)
        context.pod.jobs_by_port[8082] = [_job(state="paused")]

        response = _change(context, "job-1", action)

        assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT), response.text)
        assert_that(context.pod.calls[1], equal_to((8082, path, method)))
        assert_that(_list(context).json()["schedules"][0]["state"], equal_to("paused"))
        assert_that(context.pod.reads(), equal_to(2))


def test_a_bots_schedule_is_changed_through_the_bots_own_trigger_server():
    with given(
        agent_memory_api_setup(_running(name="Parent"), the_pod_answers({8101: [_job("job-b")]}), _parent_with_bot)
    ) as context:
        response = _change(context, "job-b", "pause", agent_id=context.bot.id)

        assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT), response.text)
        assert_that(context.pod.calls[0], equal_to((8101, "/agent-triggers/v1/schedules/job-b/pause", "POST")))


@pytest.mark.parametrize("pod_status, expected", [(404, 404), (409, 409), (503, 503)])
def test_the_pods_refusal_is_passed_on(pod_status, expected):
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        context.pod.change_status = pod_status

        assert_that(_change(context, "job-1", "pause").status_code, equal_to(expected))


def test_a_schedule_that_command_approval_keeps_paused_says_so():
    jobs = {8082: [_job(state="paused", needs_approvals_off=True), _job("job-2")]}
    with given(agent_memory_api_setup(_running(), the_pod_answers(jobs))) as context:
        listed = _list(context).json()["schedules"]
        context.pod.change_status = 423
        response = _change(context, "job-1", "resume")

        assert_that([job["needs_approvals_off"] for job in listed], equal_to([True, False]))
        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(response.json()["detail"], contains_string("Turn command approval off"))


def _edit(context, schedule_id: str, body: dict, agent_id=None):
    return context.client.patch(_url(context, agent_id, f"/{schedule_id}"), json=body, headers=_auth(context))


def test_a_listing_carries_each_jobs_prompt():
    with given(
        agent_memory_api_setup(_running(), the_pod_answers({8082: [_job(prompt="List blocked tickets.")]}))
    ) as context:
        assert_that(_list(context).json()["schedules"][0]["prompt"], equal_to("List blocked tickets."))


def test_an_edit_goes_to_the_pod_and_refreshes_the_snapshot():
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        _list(context)
        context.pod.jobs_by_port[8082] = [_job(schedule="every 2h", prompt="List blocked tickets and owners.")]

        response = _edit(context, "job-1", {"schedule": "every 2h", "prompt": "  List blocked tickets and owners. "})

        assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT), response.text)
        assert_that(context.pod.calls[1], equal_to((8082, "/agent-triggers/v1/schedules/job-1", "PATCH")))
        assert_that(
            json.loads(context.pod.bodies[1]),
            equal_to({"schedule": "every 2h", "prompt": "List blocked tickets and owners."}),
        )
        assert_that(_list(context).json()["schedules"][0]["schedule"], equal_to("every 2h"))


def test_an_edit_sends_only_what_changes():
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        assert_that(_edit(context, "job-1", {"schedule": "*/15 8-18 * * 1-5"}).status_code, equal_to(204))
        assert_that(json.loads(context.pod.bodies[0]), equal_to({"schedule": "*/15 8-18 * * 1-5"}))


@pytest.mark.parametrize("zone", ["Asia/Tokyo", "Asia/Calcutta", "Etc/GMT+5", "UTC"])
def test_an_edit_passes_the_timezone_a_cron_schedule_runs_in(zone):
    # Browsers report some zones by their older names (Asia/Calcutta), which a slim image's zone
    # database lacks; the runtime, which keeps the zone, is the one to judge it.
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        response = _edit(context, "job-1", {"schedule": "0 9 * * 1-5", "timezone": zone})

        assert_that(response.status_code, equal_to(204), response.text)
        assert_that(json.loads(context.pod.bodies[0]), equal_to({"schedule": "0 9 * * 1-5", "timezone": zone}))


def test_a_bots_schedule_is_edited_through_the_bots_own_trigger_server():
    with given(
        agent_memory_api_setup(_running(name="Parent"), the_pod_answers({8101: [_job("job-b")]}), _parent_with_bot)
    ) as context:
        response = _edit(context, "job-b", {"schedule": "every 1h"}, agent_id=context.bot.id)

        assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT), response.text)
        assert_that(context.pod.calls[0], equal_to((8101, "/agent-triggers/v1/schedules/job-b", "PATCH")))


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"schedule": None, "prompt": None},
        {"schedule": ""},
        {"schedule": "every 0m"},
        {"schedule": "every 2 weeks"},
        {"schedule": "* * *"},
        {"schedule": "60 * * * *"},
        {"schedule": "0 24 * * *"},
        {"schedule": "0 9 0 * *"},
        {"schedule": "0 9 * 13 *"},
        {"schedule": "0 9 * * 8"},
        {"schedule": "*/0 * * * *"},
        {"schedule": "5-1 * * * *"},
        {"prompt": "   "},
        {"prompt": "x" * 5_001},
        {"schedule": "every 1h", "name": "renamed"},
        {"schedule": "0 9 * * *", "timezone": "../etc/passwd"},
        {"schedule": "every 1h", "timezone": "Asia/Tokyo"},
        {"prompt": "Check email.", "timezone": "Asia/Tokyo"},
        {"skills": "himalaya"},
        {"skills": ["not a skill name!"]},
        {"skills": [f"skill-{index}" for index in range(51)]},
        {"tools": []},
        {"tools": ["not a tool name!"]},
        {"tools": [f"tool_{index}" for index in range(201)]},
        {"tools": "some"},
    ],
)
def test_an_edit_that_could_not_be_a_schedule_is_refused_before_the_pod(body):
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        response = _edit(context, "job-1", body)

        assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT), response.text)
        assert_that(context.pod.calls, has_length(0))


@pytest.mark.parametrize(
    "pod_status, expected",
    [(404, 404), (409, 409), (422, 400), (400, 400), (503, 503)],
)
def test_the_pods_answer_to_an_edit_is_passed_on(pod_status, expected):
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        context.pod.change_status = pod_status

        assert_that(_edit(context, "job-1", {"prompt": "Check again."}).status_code, equal_to(expected))


@pytest.mark.parametrize(
    "pod_status, says",
    [
        (400, "This agent's skills or tools have changed. Cancel and edit the schedule again."),
        (422, "The agent refused this change. Try different wording."),
    ],
)
def test_an_edit_the_pod_refuses_says_why(pod_status, says):
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        context.pod.change_status = pod_status

        assert_that(_edit(context, "job-1", {"skills": ["gone"]}).json()["detail"], equal_to(says))


def test_a_stopped_agents_schedule_cannot_be_edited():
    with given(agent_memory_api_setup(there_is_an_agent(status=AgentStatus.STOPPED), the_pod_answers())) as context:
        assert_that(_edit(context, "job-1", {"schedule": "every 1h"}).status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(context.pod.calls, has_length(0))


def test_a_viewer_cannot_edit_a_schedule():
    with given(
        agent_memory_api_setup(
            _running(),
            the_pod_answers(),
            signed_in_as(OrganizationRole.MEMBER),
            there_is_agent_access(access_role_id=AGENT_VIEWER_ROLE_ID),
        )
    ) as context:
        assert_that(_edit(context, "job-1", {"schedule": "every 1h"}).status_code, equal_to(status.HTTP_403_FORBIDDEN))
        assert_that(context.pod.calls, has_length(0))


def test_a_schedule_id_the_runtime_could_not_have_made_is_refused_before_the_pod():
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        response = _change(context, "a.b", "pause")

        assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))
        assert_that(context.pod.calls, has_length(0))


def test_a_stopped_agents_schedules_cannot_be_changed():
    with given(agent_memory_api_setup(there_is_an_agent(status=AgentStatus.STOPPED), the_pod_answers())) as context:
        assert_that(_change(context, "job-1", "pause").status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(context.pod.calls, has_length(0))


@pytest.mark.parametrize(
    "role_id, listed, paused",
    [(AGENT_VIEWER_ROLE_ID, 200, 403), (AGENT_EDITOR_ROLE_ID, 200, 204)],
    ids=["viewer", "editor"],
)
def test_agent_access_decides_who_may_change_a_schedule(role_id, listed, paused):
    with given(
        agent_memory_api_setup(
            _running(),
            the_pod_answers(),
            signed_in_as(OrganizationRole.MEMBER),
            there_is_agent_access(access_role_id=role_id),
        )
    ) as context:
        list_response = _list(context)
        pause_response = _change(context, "job-1", "pause")

        assert_that((list_response.status_code, pause_response.status_code), equal_to((listed, paused)))
        assert_that(list_response.json()["schedules"][0]["can_manage"], equal_to(paused == 204))


def _a_role_with(*keys: PermissionKey):
    def step(context):
        delegate = context.injector.get(PostgresRepositoryDelegate)
        role = AgentAccessRole(organization_id=context.organization.id, name="Custom", is_system=False)
        delegate.save(role)
        for key in keys:
            delegate.save(AgentAccessRolePermission(role_id=role.id, permission_id=PERMISSION_ID_BY_KEY[key]))
        there_is_agent_access(access_role_id=role.id)(context)

    return step


def test_listing_needs_activity_read():
    with given(
        agent_memory_api_setup(
            _running(),
            the_pod_answers(),
            signed_in_as(OrganizationRole.MEMBER),
            _a_role_with(PermissionKey.AGENT_READ, PermissionKey.AGENT_UPDATE),
        )
    ) as context:
        assert_that(_list(context).status_code, equal_to(status.HTTP_403_FORBIDDEN))
        assert_that(context.pod.calls, has_length(0))


def test_a_member_without_access_cannot_see_the_agent():
    with given(agent_memory_api_setup(_running(), the_pod_answers(), signed_in_as(OrganizationRole.MEMBER))) as context:
        assert_that(_list(context).status_code, equal_to(status.HTTP_404_NOT_FOUND))
        assert_that(_change(context, "job-1", "pause").status_code, equal_to(status.HTTP_404_NOT_FOUND))
        assert_that(context.pod.calls, has_length(0))


def test_another_organizations_agent_is_not_found():
    with given(agent_memory_api_setup(there_is_an_agent_in_another_org(), the_pod_answers())) as context:
        assert_that(_list(context).status_code, equal_to(status.HTTP_404_NOT_FOUND))
        assert_that(context.pod.calls, has_length(0))


def _hourly_runs(count: int, useful: int, failed: int = 0) -> list[dict]:
    """The newest `useful` runs said something, the oldest `failed` failed, the rest said nothing."""
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    return [
        {"at": (now - timedelta(hours=hour + 1)).isoformat(), "useful": hour < useful, "failed": hour >= count - failed}
        for hour in range(count)
    ]


def _background_wakes_at_runs(count: int):
    """One background model call a minute after each hourly run."""

    def step(context):
        now = datetime.now(UTC).replace(second=0, microsecond=0)
        for hour in range(count):
            there_are_cost_records(spend="0.25", occurred_at=now - timedelta(hours=hour + 1) + timedelta(minutes=1))(
                context
            )

    return step


def test_a_schedule_that_mostly_says_nothing_is_flagged_with_the_wakes_it_caused():
    with given(
        agent_memory_api_setup(
            _running(),
            the_pod_answers({8082: [_job(runs=_hourly_runs(count=6, useful=1))]}),
            _background_wakes_at_runs(count=6),
        )
    ) as context:
        (schedule,) = _list(context).json()["schedules"]

        assert_that(schedule["noisy"], equal_to(True))
        assert_that(schedule["recent_runs"], equal_to(6))
        assert_that(schedule["silent_runs"], equal_to(5))
        assert_that(schedule["background_wakes"], equal_to(6))
        assert_that(schedule["background_spend"], close_to(1.5, 0.001))


def test_failed_runs_are_counted_apart_from_runs_that_said_nothing():
    with given(
        agent_memory_api_setup(
            _running(), the_pod_answers({8082: [_job(runs=_hourly_runs(count=8, useful=1, failed=6))]})
        )
    ) as context:
        (schedule,) = _list(context).json()["schedules"]

        assert_that(schedule["recent_runs"], equal_to(8))
        assert_that(schedule["failed_runs"], equal_to(6))
        assert_that(schedule["silent_runs"], equal_to(1))
        assert_that(schedule["noisy"], equal_to(False))


def test_failures_do_not_hide_a_schedule_whose_finished_runs_said_nothing():
    with given(
        agent_memory_api_setup(
            _running(), the_pod_answers({8082: [_job(runs=_hourly_runs(count=10, useful=0, failed=4))]})
        )
    ) as context:
        (schedule,) = _list(context).json()["schedules"]

        assert_that(schedule["silent_runs"], equal_to(6))
        assert_that(schedule["noisy"], equal_to(True))


def test_a_snapshot_from_before_failures_were_recorded_counts_none():
    old_runs = [
        {key: value for key, value in run.items() if key != "failed"} for run in _hourly_runs(count=6, useful=1)
    ]
    with given(agent_memory_api_setup(_running(), the_pod_answers({8082: [_job(runs=old_runs)]}))) as context:
        (schedule,) = _list(context).json()["schedules"]

        assert_that(schedule["failed_runs"], equal_to(0))
        assert_that(schedule["silent_runs"], equal_to(5))


@pytest.mark.parametrize(
    "runs", [_hourly_runs(count=6, useful=3), _hourly_runs(count=4, useful=0)], ids=["useful", "few"]
)
def test_a_schedule_that_reports_or_rarely_runs_is_not_flagged(runs):
    with given(agent_memory_api_setup(_running(), the_pod_answers({8082: [_job(runs=runs)]}))) as context:
        (schedule,) = _list(context).json()["schedules"]

        assert_that(schedule["noisy"], equal_to(False))


def test_spend_is_withheld_from_a_reader_without_cost_read():
    with given(
        agent_memory_api_setup(
            _running(),
            the_pod_answers({8082: [_job(runs=_hourly_runs(count=6, useful=0))]}),
            _background_wakes_at_runs(count=6),
            signed_in_as(OrganizationRole.MEMBER),
            _a_role_with(PermissionKey.AGENT_READ, PermissionKey.ACTIVITY_READ),
        )
    ) as context:
        (schedule,) = _list(context).json()["schedules"]

        assert_that(schedule["background_wakes"], equal_to(6))
        assert_that(schedule["background_spend"], none())


def test_a_listing_carries_a_jobs_skills_and_tool_limit():
    with given(
        agent_memory_api_setup(
            _running(),
            the_pod_answers({8082: [_job(skills=["himalaya"]), _job("job-2", "inbox", tools=["web_search"])]}),
        )
    ) as context:
        schedules = {entry["id"]: entry for entry in _list(context).json()["schedules"]}

        assert_that((schedules["job-1"]["skills"], schedules["job-1"]["tools"]), equal_to((["himalaya"], None)))
        assert_that((schedules["job-2"]["skills"], schedules["job-2"]["tools"]), equal_to((None, ["web_search"])))


@pytest.mark.parametrize(
    "body",
    [
        {"skills": ["himalaya", "github-auth"]},
        {"skills": []},
        {"tools": ["web_search", "agentbarn_task"]},
        {"tools": "all"},
    ],
)
def test_an_edit_passes_skills_and_tools_to_the_pod(body):
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        response = _edit(context, "job-1", body)

        assert_that(response.status_code, equal_to(204), response.text)
        assert_that(json.loads(context.pod.bodies[0]), equal_to(body))


def _skills(context, agent_id=None):
    return context.client.get(_url(context, agent_id, "/skills"), headers=_auth(context))


def test_the_skills_a_job_can_attach_are_read_from_the_pod():
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        response = _skills(context)

        assert_that(response.status_code, equal_to(200), response.text)
        assert_that(
            response.json(), equal_to({"skills": [{"name": "himalaya", "description": "Email.", "category": "email"}]})
        )
        assert_that(context.pod.calls, equal_to([(8082, "/agent-triggers/v1/skills", "GET")]))


def test_an_agent_without_skills_to_attach_lists_none():
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        context.pod.skills = (200, [])

        assert_that(_skills(context).json(), equal_to({"skills": []}))


def test_an_agent_whose_trigger_server_predates_the_lists_is_asked_to_restart():
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        context.pod.skills = (404, [])

        response = _skills(context)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(
            response.json()["detail"], equal_to("Restart the agent to choose skills or tools for its schedules.")
        )


def test_an_unreachable_agent_cannot_list_skills():
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        context.pod.skills = (503, [])

        assert_that(_skills(context).status_code, equal_to(status.HTTP_503_SERVICE_UNAVAILABLE))


def test_a_stopped_agent_lists_no_skills_to_attach():
    with given(agent_memory_api_setup(there_is_an_agent(status=AgentStatus.STOPPED), the_pod_answers())) as context:
        assert_that(_skills(context).status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(context.pod.calls, has_length(0))


def test_a_viewer_cannot_list_skills_to_attach():
    with given(
        agent_memory_api_setup(
            _running(),
            the_pod_answers(),
            signed_in_as(OrganizationRole.MEMBER),
            there_is_agent_access(access_role_id=AGENT_VIEWER_ROLE_ID),
        )
    ) as context:
        assert_that(_skills(context).status_code, equal_to(status.HTTP_403_FORBIDDEN))
        assert_that(context.pod.calls, has_length(0))


def test_the_tools_a_job_can_be_limited_to_are_read_from_the_pod():
    with given(agent_memory_api_setup(_running(), the_pod_answers())) as context:
        response = context.client.get(_url(context, None, "/tools"), headers=_auth(context))

        assert_that(response.status_code, equal_to(200), response.text)
        assert_that(
            response.json(),
            equal_to({"tools": [{"name": "web_search", "description": "Search the web", "group": "Web"}]}),
        )
        assert_that(context.pod.calls, equal_to([(8082, "/agent-triggers/v1/tools", "GET")]))
