import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_PATCH = Path(__file__).parents[3] / "hermes-base" / "patch-whatsapp-pair-flush.py"
_CREDS = '{"me":{"id":"15551234567:3@s.whatsapp.net"}}'

# The pinned bridge's pairing exit, cut down to the lines the patch edits. The phone
# links, and WhatsApp's first sync rewrites creds.json just before the 2-second exit
# timer fires. Like Node's writeFile, the save truncates the file before writing it.
_BRIDGE = f"""import {{ open }} from 'fs/promises';
const CREDS_FILE = process.argv[2];
const PAIR_ONLY = true;
const listeners = {{}};
let sock = null;
let lidToPhone = null;
const buildLidMap = () => null;
const scheduleReconnect = null;

async function startSocket() {{
  const saveCreds = async () => {{
    const file = await open(CREDS_FILE, 'w');
    await new Promise((resolve) => setTimeout(resolve, 400));
    await file.write('{_CREDS}');
    await file.close();
  }};
  sock = {{ ev: {{ on: (name, handler) => {{ listeners[name] = handler; }} }} }};

  sock.ev.on('creds.update', () => {{ saveCreds(); lidToPhone = buildLidMap(); }});

  sock.ev.on('connection.update', () => {{
      if (PAIR_ONLY) {{
        // Give Baileys a moment to flush creds, then exit cleanly
        setTimeout(() => process.exit(0), 2000);
      }}
  }});
  listeners['connection.update']();
  setTimeout(() => listeners['creds.update'](), 1800);
}}

startSocket();
"""

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node, as in the Hermes image")


def _load_patch():
    spec = importlib.util.spec_from_file_location("patch_whatsapp_pair_flush", _PATCH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _patch(monkeypatch, target: Path) -> None:
    monkeypatch.setattr(sys, "argv", ["patch", str(target)])
    _load_patch().main()


def _pair(bridge: Path, tmp_path: Path) -> str:
    creds = tmp_path / "creds.json"
    subprocess.run(["node", str(bridge), str(creds)], check=True, timeout=30)
    return creds.read_text()


@needs_node
def test_the_unpatched_bridge_can_exit_with_its_credentials_half_written(tmp_path: Path) -> None:
    bridge = tmp_path / "bridge.mjs"
    bridge.write_text(_BRIDGE, encoding="utf-8")

    assert _pair(bridge, tmp_path) == ""


@needs_node
def test_pairing_exits_only_once_its_credentials_are_written(monkeypatch, tmp_path: Path) -> None:
    bridge = tmp_path / "bridge.mjs"
    bridge.write_text(_BRIDGE, encoding="utf-8")

    _patch(monkeypatch, bridge)

    assert _pair(bridge, tmp_path) == _CREDS


def test_patching_twice_changes_nothing(monkeypatch, tmp_path: Path) -> None:
    bridge = tmp_path / "bridge.mjs"
    bridge.write_text(_BRIDGE, encoding="utf-8")
    _patch(monkeypatch, bridge)
    once = bridge.read_text(encoding="utf-8")

    _patch(monkeypatch, bridge)

    assert bridge.read_text(encoding="utf-8") == once


def test_a_changed_bridge_fails_the_image_build(monkeypatch, tmp_path: Path) -> None:
    bridge = tmp_path / "bridge.mjs"
    bridge.write_text(_BRIDGE.replace("setTimeout(() => process.exit(0), 2000);", "process.exit(0);"))

    with pytest.raises(SystemExit, match="review the pairing flush patch"):
        _patch(monkeypatch, bridge)
