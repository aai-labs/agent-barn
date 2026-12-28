"""The real OpenClaw gateway sends an image to the model only when the generated config declares
that the model reads images."""

import base64
import json
import struct
import subprocess
import zlib
from pathlib import Path

import pytest
from hamcrest import assert_that, equal_to

from api.domains.agents.builders import build_openclaw_gateway_config
from api.domains.agents.builders.openclaw import declare_image_input
from api.runtime_tests.memory_helpers import selected_image

FIXTURES = Path(__file__).parent / "fixtures"
TOKEN = "gateway-contract-token"


@pytest.fixture
def openclaw_image() -> str:
    return selected_image("openclaw")


def _png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    pixels = b"".join(b"\0" + b"\xc8\x32\x32" * 64 for _ in range(64))
    header = struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")


def _images_the_model_gets(image: str, root: Path, *, image_input: bool) -> int:
    inputs, outputs = root / "in", root / "out"
    inputs.mkdir()
    outputs.mkdir()
    outputs.chmod(0o777)
    config = build_openclaw_gateway_config("litellm/openai/gpt-4o", "http://127.0.0.1:8090")
    if image_input:
        declare_image_input(config)
    # Agent Barn's own plugins are copied in at Agent start; this contract is about the model entry.
    config["plugins"] = {"slots": {"memory": "none"}}
    (inputs / "openclaw.json").write_text(json.dumps(config))
    (inputs / "ask.json").write_text(json.dumps({"png": base64.b64encode(_png()).decode(), "token": TOKEN}))
    (inputs / "check.mjs").write_text((FIXTURES / "openclaw_image_input_check.mjs").read_text())
    (inputs / "check.sh").write_text((FIXTURES / "openclaw_image_input_check.sh").read_text())
    completed = subprocess.run(
        [
            *("docker", "run", "--rm", "--network", "none", "--entrypoint", "sh"),
            *("-v", f"{inputs}:/in:ro", "-v", f"{outputs}:/out"),
            *("-e", f"OPENCLAW_GATEWAY_TOKEN={TOKEN}", "-e", "LITELLM_API_KEY=sk-contract"),
            *(image, "/in/check.sh"),
        ],
        capture_output=True,
        text=True,
        timeout=150,
        check=False,
    )
    log = outputs / "gateway.log"
    evidence = completed.stderr + (log.read_text()[-3000:] if log.exists() else "")
    assert completed.returncode == 0, evidence
    reply = json.loads((outputs / "reply.json").read_text())
    assert_that(reply["status"], equal_to(200), reply["body"] + evidence)
    messages = json.loads((outputs / "request.json").read_text())["messages"]
    parts = [part for message in messages if isinstance(message["content"], list) for part in message["content"]]
    return sum(part["type"] == "image_url" for part in parts)


@pytest.mark.parametrize(("image_input", "images"), [(True, 1), (False, 0)])
def test_openclaw_sends_an_image_only_to_a_model_declared_to_read_them(
    openclaw_image: str, tmp_path: Path, image_input: bool, images: int
) -> None:
    assert_that(_images_the_model_gets(openclaw_image, tmp_path, image_input=image_input), equal_to(images))
