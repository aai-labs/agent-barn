"""The operator fleet rebuild: every running Agent, or only the ones named with --agent-id."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from hamcrest import assert_that, contains_string, equal_to

from api.domains.agents.models import AgentStatus, StorageMoveStep
from api.domains.agents.service import AgentService
from api.scripts import rebuild_running_agents as script


def _agent(name: str) -> SimpleNamespace:
    return SimpleNamespace(id=uuid4(), name=name, status=AgentStatus.RUNNING, storage_move_step=None)


def _service(running: list[SimpleNamespace]) -> tuple[AgentService, list]:
    """An AgentService whose repository lists `running` and whose stop/start record each rebuild."""
    service = object.__new__(AgentService)
    rebuilt: list = []
    repository = MagicMock()
    repository.find_all_running.return_value = running
    repository.lifecycle_lock.side_effect = lambda _agent_id: nullcontext(True)
    repository.get_by_id.side_effect = lambda agent_id: next(a for a in running if a.id == agent_id)
    service.__dict__.update(
        repository=repository,
        _stop_agent_unchecked=lambda agent, _actor: agent,
        _start_agent_unchecked=lambda agent, _actor: rebuilt.append(agent) or agent,
    )
    return service, rebuilt


def test_every_running_agent_is_rebuilt_when_none_is_named():
    agents = [_agent("A"), _agent("B")]
    service, rebuilt = _service(agents)

    with patch("api.domains.agents.service.managed_update_in_flight", return_value=False):
        done, failures = service.rebuild_running_agents_for_maintenance(apply=True)

    assert_that((done, failures, rebuilt), equal_to((agents, [], agents)))


def test_only_the_named_running_agents_are_rebuilt():
    first, second, third = _agent("A"), _agent("B"), _agent("C")
    service, rebuilt = _service([first, second, third])

    with patch("api.domains.agents.service.managed_update_in_flight", return_value=False):
        done, _ = service.rebuild_running_agents_for_maintenance(apply=True, agent_ids=[third.id, first.id])

    assert_that((done, rebuilt), equal_to(([first, third], [first, third])))


def test_a_dry_run_for_named_agents_rebuilds_nothing():
    first, second = _agent("A"), _agent("B")
    service, rebuilt = _service([first, second])

    done, _ = service.rebuild_running_agents_for_maintenance(apply=False, agent_ids=[second.id])

    assert_that((done, rebuilt), equal_to(([second], [])))


def test_an_agent_whose_files_are_moving_is_not_rebuilt():
    moving, other = _agent("A"), _agent("B")
    moving.storage_move_step = StorageMoveStep.RESTORING
    service, rebuilt = _service([moving, other])

    with patch("api.domains.agents.service.managed_update_in_flight", return_value=False):
        done, failures = service.rebuild_running_agents_for_maintenance(apply=True)

    assert_that((done, rebuilt), equal_to(([other], [other])))
    [(failed, error)] = failures
    assert_that(failed, equal_to(moving))
    assert_that(str(error), contains_string("storage move"))


def _run_script(service, argv: list[str], capsys) -> tuple[int, str]:
    with (
        patch.object(script, "get_config", return_value=SimpleNamespace(k8s_namespace="agent-farm")),
        patch.object(script, "create_injector", return_value=MagicMock(get=lambda _cls: service)),
    ):
        code = script.main(["--namespace", "agent-farm", *argv])
    return code, capsys.readouterr().out


def test_the_script_rebuilds_only_the_agents_it_is_given(capsys):
    first, second = _agent("A"), _agent("B")
    service, rebuilt = _service([first, second])

    with patch("api.domains.agents.service.managed_update_in_flight", return_value=False):
        code, out = _run_script(service, ["--agent-id", str(second.id), "--apply"], capsys)

    assert_that((code, rebuilt), equal_to((0, [second])))
    assert_that(out, contains_string(f"Rebuilt: B ({second.id})"))


def test_the_script_rebuilds_nothing_when_a_named_agent_is_not_running(capsys):
    running = _agent("A")
    service, rebuilt = _service([running])
    stopped = uuid4()

    code, out = _run_script(service, ["--agent-id", str(running.id), "--agent-id", str(stopped), "--apply"], capsys)

    assert_that((code, rebuilt), equal_to((1, [])))
    assert_that(out, contains_string(f"NOT RUNNING: {stopped}"))


def test_the_script_without_agent_ids_dry_runs_every_running_agent(capsys):
    agents = [_agent("A"), _agent("B")]
    service, rebuilt = _service(agents)

    code, out = _run_script(service, [], capsys)

    assert_that((code, rebuilt), equal_to((0, [])))
    assert_that(out, contains_string("Dry run complete: 2 running Agent(s) would be rebuilt."))
