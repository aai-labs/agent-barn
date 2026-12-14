import importlib.util
import subprocess
import tomllib
from pathlib import Path

SCRIPT = Path(__file__).parents[2] / "domains" / "agents" / "scripts" / "agentbarn_custom_api.py"


def _script():
    spec = importlib.util.spec_from_file_location("agentbarn_custom_api", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


START_CONFIG = """secrets_file = "/home/node/.openclaw/aai-cli/aai-secrets.enc.json"

[profiles.github]
provider = "github"

[profiles.custom-api-inventory]
provider = "custom_api"
base_url = "https://old.example.com/v1"
auth_type = "bearer_token"
token_secret = "custom-api.abc.token"
[[profiles.custom-api-inventory.headers]]
name = "X-Tenant"
value_secret = "custom-api.abc.header_0"
secret = true

[profiles.custom-api-billing]
provider = "custom_api"
base_url = "https://billing.example.com"
"""


def test_sync_replaces_a_started_profile_records_the_secret_once_and_leaves_valid_toml(tmp_path, monkeypatch):
    script = _script()
    config = tmp_path / "config.toml"
    config.write_text(START_CONFIG)
    manifest = tmp_path / "custom-api-secrets.list"
    stored = []
    monkeypatch.setattr(
        script.subprocess,
        "run",
        lambda argv, **kwargs: stored.append((argv[-1], kwargs["input"])) or subprocess.CompletedProcess(argv, 0),
    )
    data = {
        "config_path": str(config),
        "manifest_path": str(manifest),
        "connections": [
            {
                "slug": "inventory",
                "name": "Inventory",
                "base_url": "https://new.example.com/v1",
                "profile": "custom-api-inventory",
                "secret_name": "custom-api.abc.gateway",
                "token": "fixture-gateway-token",
                "profile_toml": '[profiles.custom-api-inventory]\nprovider = "custom_api"\n'
                'base_url = "https://new.example.com/v1"\nauth_type = "none"\n'
                'gateway_url = "http://gateway.test/custom-api/request"\n'
                'gateway_token_secret = "custom-api.abc.gateway"',
            }
        ],
    }

    script.install(data)
    script.install(data)

    profiles = tomllib.loads(config.read_text())["profiles"]
    assert profiles["custom-api-inventory"] == {
        "provider": "custom_api",
        "base_url": "https://new.example.com/v1",
        "auth_type": "none",
        "gateway_url": "http://gateway.test/custom-api/request",
        "gateway_token_secret": "custom-api.abc.gateway",
    }
    assert set(profiles) == {"github", "custom-api-inventory", "custom-api-billing"}
    assert manifest.read_text() == "custom-api.abc.gateway\n"
    assert stored == [("custom-api.abc.gateway", "fixture-gateway-token")] * 2
    assert "fixture-gateway-token" not in config.read_text()
