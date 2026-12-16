import json
import shutil
import subprocess
from pathlib import Path

import pytest
from hamcrest import assert_that, equal_to

_PLUGIN = Path(__file__).parents[2] / "domains" / "agents" / "scripts" / "openclaw" / "plugins" / "agentbarn-notices"
_DRIVE = """
const { default: plugin } = await import(process.argv[1]);
let hook;
plugin.register({ on: (name, handler) => { if (name === "before_agent_reply") hook = handler; } });
console.log(JSON.stringify(hook(...JSON.parse(process.argv[2])) ?? null));
"""
_RESUME = (
    "[System] Your previous turn was interrupted by a gateway restart while OpenClaw was waiting on tool/model work."
)
_WEB_CHAT = "agent:main:connection:c1:user:main"


@pytest.mark.parametrize(
    ("session_key", "run_id", "body", "handled"),
    [
        (_WEB_CHAT, "e588eff1", _RESUME, True),
        (_WEB_CHAT, "chatcmpl_1", _RESUME, False),
        (_WEB_CHAT, "e588eff1", "What happened to my report?", False),
        ("agent:main:slack:channel:c1", "e588eff1", _RESUME, False),
        (_WEB_CHAT, None, _RESUME, False),
    ],
)
def test_only_openclaws_own_resume_of_a_connection_turn_is_ended(session_key, run_id, body, handled):
    node = shutil.which("node")
    assert node is not None, "node is required to exercise the OpenClaw plugin"
    call = json.dumps([{"cleanedBody": body}, {"sessionKey": session_key, "runId": run_id}])
    result = subprocess.run(
        [node, "--input-type=module", "-e", _DRIVE, (_PLUGIN / "index.js").as_uri(), call],
        check=True,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert_that(json.loads(result.stdout), equal_to({"handled": True} if handled else None))
