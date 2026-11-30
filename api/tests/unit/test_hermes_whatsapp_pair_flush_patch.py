import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_PATCH = Path(__file__).parents[3] / "hermes-base" / "patch-whatsapp-pair-flush.py"

# The pinned bridge's pairing exit, cut down to the lines the patch edits. The phone
# links, then WhatsApp's first sync rewrites the session around when the 2-second exit
# timer fires. Like Baileys' file store, each write truncates its file, then fills it
# 600 ms later. argv[3] picks the sync:
#   creds  one creds.json write, started 500 ms before the timer
#   twice  a second creds.json write, queued while the exit already waits on the first
#   keys   a signal key write through state.keys.set, as Baileys' key store makes it
_BRIDGE = """import { open } from 'fs/promises';
import { join } from 'path';
const SESSION_DIR = process.argv[2];
const SYNC = process.argv[3];
const PAIR_ONLY = true;
const listeners = {};
let sock = null;
let lidToPhone = null;
const buildLidMap = () => null;
const scheduleReconnect = null;

const write = async (name, text) => {
  const file = await open(join(SESSION_DIR, name), 'w');
  await new Promise((resolve) => setTimeout(resolve, 600));
  await file.write(text);
  await file.close();
};
async function useMultiFileAuthState(folder) {
  let next = 'v1';
  const saveCreds = () => {
    const value = next;
    next = 'v2';
    return write('creds.json', value);
  };
  return { state: { keys: { set: (data) => write('key.json', data) } }, saveCreds };
}

async function startSocket() {
  const { state, saveCreds } = await useMultiFileAuthState(SESSION_DIR);
  sock = { ev: { on: (name, handler) => { listeners[name] = handler; } } };

  sock.ev.on('creds.update', () => { saveCreds(); lidToPhone = buildLidMap(); });

  sock.ev.on('connection.update', () => {
      if (PAIR_ONLY) {
        // Give Baileys a moment to flush creds, then exit cleanly
        setTimeout(() => process.exit(0), 2000);
      }
  });
  listeners['connection.update']();
  if (SYNC === 'creds') setTimeout(() => listeners['creds.update'](), 1500);
  if (SYNC === 'twice') {
    setTimeout(() => listeners['creds.update'](), 1700);
    setTimeout(() => listeners['creds.update'](), 2200);
  }
  if (SYNC === 'keys') setTimeout(() => state.keys.set('signal-key'), 1700);
}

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


def _bridge(tmp_path: Path) -> Path:
    bridge = tmp_path / "bridge.mjs"
    bridge.write_text(_BRIDGE, encoding="utf-8")
    return bridge


def _pair(bridge: Path, tmp_path: Path, sync: str, written: str) -> str:
    session = tmp_path / "session"
    session.mkdir()
    subprocess.run(["node", str(bridge), str(session), sync], check=True, timeout=30)
    return (session / written).read_text()


@needs_node
def test_the_unpatched_bridge_can_exit_with_its_credentials_half_written(tmp_path: Path) -> None:
    assert _pair(_bridge(tmp_path), tmp_path, "creds", "creds.json") == ""


@needs_node
@pytest.mark.parametrize(
    ("sync", "written", "expected"),
    [("creds", "creds.json", "v1"), ("twice", "creds.json", "v2"), ("keys", "key.json", "signal-key")],
)
def test_pairing_exits_only_once_its_session_is_written(
    monkeypatch, tmp_path: Path, sync: str, written: str, expected: str
) -> None:
    bridge = _bridge(tmp_path)

    _patch(monkeypatch, bridge)

    assert _pair(bridge, tmp_path, sync, written) == expected


def test_patching_twice_changes_nothing(monkeypatch, tmp_path: Path) -> None:
    bridge = _bridge(tmp_path)
    _patch(monkeypatch, bridge)
    once = bridge.read_text(encoding="utf-8")

    _patch(monkeypatch, bridge)

    assert bridge.read_text(encoding="utf-8") == once


def test_a_changed_bridge_fails_the_image_build(monkeypatch, tmp_path: Path) -> None:
    bridge = tmp_path / "bridge.mjs"
    bridge.write_text(_BRIDGE.replace("setTimeout(() => process.exit(0), 2000);", "process.exit(0);"))

    with pytest.raises(SystemExit, match="review the pairing flush patch"):
        _patch(monkeypatch, bridge)
