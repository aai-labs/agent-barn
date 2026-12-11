"""Hermes drops a whole AGENTS.md its injection scanner flags, every other instruction
included, so the sections Agent Barn appends must pass the image's own scanner."""

import os
import subprocess
from pathlib import Path

import pytest
from hamcrest import assert_that, contains_string, equal_to, is_not

from api.domains.agents.aai_cli_artifacts import CREDENTIAL_FREE_TOOLS, build_local_tools_policy_md
from api.domains.agents.builders.hermes import HERMES_WORKSPACE_DIR
from api.domains.agents.models import SecretProvider
from api.domains.agents.runtime_policy import build_platform_policy_md
from api.domains.integrations.capabilities import ISOLATION_CAPABILITIES
from api.domains.integrations.runtime import (
    RuntimeBinding,
    RuntimeContext,
    materialize_integrations,
    select_egress_mode,
)
from api.tests.core.givenpy import given, then, when
from api.tests.helpers.integration_credentials import credential_for

_HERMES_SCAN = (
    "import sys; sys.path.insert(0, '/opt/hermes'); "
    "from agent.prompt_builder import _scan_context_content; "
    "print(_scan_context_content(open('/contract/policy.md').read(), 'AGENTS.md'))"
)
_CONTEXT = RuntimeContext(
    home_dir="/opt/data",
    gog_home_dir="/home/hermes",
    store_dir="/opt/data/.config/aai-cli",
    gateway_base_url="http://credential-gateway:8003/gateway/v1",
    gateway_tokens={p: f"gateway-{p.value}" for p in SecretProvider},
)
_SETTINGS_URL = (
    "https://agentbarn.example.com/dashboard/11111111-2222-3333-4444-555555555555/agents/"
    "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/configuration?section=keys"
)


def _bindings(isolated: bool) -> list[RuntimeBinding]:
    capable = [
        p
        for p in SecretProvider
        if (ISOLATION_CAPABILITIES[p].supports_isolated if isolated else ISOLATION_CAPABILITIES[p].supports_direct)
    ]
    return [RuntimeBinding(p, credential_for(p), select_egress_mode(p, isolated=isolated)) for p in capable]


def _platform_sections_are_written(root: Path, isolated: bool):
    def step(context) -> None:
        context.image = os.environ.get("HERMES_TEST_IMAGE")
        if not context.image:
            pytest.fail("HERMES_TEST_IMAGE must name an already-built Hermes image")
        policy = (
            materialize_integrations(_bindings(isolated), _CONTEXT).policy_md
            + build_local_tools_policy_md(CREDENTIAL_FREE_TOOLS)
            + build_platform_policy_md(
                workspace_dir=HERMES_WORKSPACE_DIR, download_links=True, settings_url=_SETTINGS_URL
            )
        )
        (root / "policy.md").write_text(policy, encoding="utf-8")
        root.chmod(0o755)
        (root / "policy.md").chmod(0o644)

    return step


@pytest.mark.parametrize("isolated", [False, True], ids=["direct", "isolated"])
def test_hermes_loads_the_platform_sections_of_agents_md(tmp_path: Path, isolated: bool):
    with given([_platform_sections_are_written(tmp_path, isolated)]) as context:
        with when("the image's context-file scanner reads them"):
            result = subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--pull=never",
                    "--network=none",
                    "--mount",
                    f"type=bind,src={tmp_path},dst=/contract,readonly",
                    "--entrypoint",
                    "python3",
                    context.image,
                    "-c",
                    _HERMES_SCAN,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=60,
                check=False,
            )

        with then("they load unchanged"):
            assert_that(result.returncode, equal_to(0), result.stderr)
            assert_that(result.stdout, is_not(contains_string("BLOCKED")))
            assert_that(result.stdout, contains_string("## Working with people"))
            assert_that(result.stdout, contains_string("If an aai-cli command fails with `rate_limited`"))
            assert_that(result.stdout, contains_string("`auth_error` or reports HTTP 401 or 403"))
