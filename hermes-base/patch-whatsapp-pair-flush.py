"""Make the WhatsApp bridge's pairing mode wait for its session writes before exiting.

In --pair-only mode the pinned bridge exits on a fixed 2-second timer after the phone
links. WhatsApp's first sync lands around then and rewrites creds.json and the signal
key files, which Node truncates before writing. process.exit does not wait for those
writes, so a file can be left empty: with creds.json the adapter starts unlinked and
waits on a QR code nobody sees. This keeps the timer but chains every credential and
key write and exits once the chain is idle. Fail the image build on source drift so a
runtime upgrade requires review.
"""

import sys
from pathlib import Path

TRACKER = """// Agent Barn: every session write, in order, so pairing can wait for the last one.
let authWrites = Promise.resolve();
function trackAuthWrite(write) {
  authWrites = authWrites.then(() => write).catch((err) => {
    console.error('Could not save the WhatsApp session:', err?.message || err);
  });
  return write;
}
async function authSettled() {
  let seen;
  do {
    seen = authWrites;
    await seen;
  } while (seen !== authWrites);
}

"""
KEYS = """  const setKeys = state.keys.set.bind(state.keys);
  state.keys.set = (data) => trackAuthWrite(setKeys(data));
"""
EDITS = (
    ("async function startSocket() {\n", TRACKER + "async function startSocket() {\n"),
    (
        "  const { state, saveCreds } = await useMultiFileAuthState(SESSION_DIR);\n",
        "  const { state, saveCreds } = await useMultiFileAuthState(SESSION_DIR);\n" + KEYS,
    ),
    (
        "  sock.ev.on('creds.update', () => { saveCreds(); lidToPhone = buildLidMap(); });\n",
        "  sock.ev.on('creds.update', () => { trackAuthWrite(saveCreds()); lidToPhone = buildLidMap(); });\n",
    ),
    (
        "        setTimeout(() => process.exit(0), 2000);\n",
        "        setTimeout(() => authSettled().finally(() => process.exit(0)), 2000);\n",
    ),
)


def patched(source):
    if TRACKER in source:
        return source
    for before, after in EDITS:
        if source.count(before) != 1:
            raise SystemExit("Hermes WhatsApp bridge source changed; review the pairing flush patch")
        source = source.replace(before, after)
    return source


def main():
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/opt/hermes/scripts/whatsapp-bridge/bridge.js")
    source = target.read_text(encoding="utf-8")
    result = patched(source)
    if result != source:
        target.write_text(result, encoding="utf-8")


if __name__ == "__main__":
    main()
