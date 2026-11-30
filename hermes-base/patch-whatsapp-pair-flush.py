"""Make the WhatsApp bridge's pairing mode wait for its credential writes before exiting.

In --pair-only mode the pinned bridge exits on a fixed 2-second timer after the phone
links. WhatsApp's first sync lands around then and rewrites creds.json, which Node
truncates before writing. process.exit does not wait for that write, so the file can
be left empty: the adapter then starts unlinked and waits on a QR code nobody sees.
This keeps the timer but chains every credential save and exits once the chain is
idle. Fail the image build on source drift so a runtime upgrade requires review.
"""

import sys
from pathlib import Path

TRACKER = """// Agent Barn: every credential save, in order, so pairing can wait for the last one.
let credsWrites = Promise.resolve();
async function credsSettled() {
  let seen;
  do {
    seen = credsWrites;
    await seen;
  } while (seen !== credsWrites);
}

"""
EDITS = (
    ("async function startSocket() {\n", TRACKER + "async function startSocket() {\n"),
    (
        "  sock.ev.on('creds.update', () => { saveCreds(); lidToPhone = buildLidMap(); });\n",
        (
            "  sock.ev.on('creds.update', () => {\n"
            "    credsWrites = credsWrites.then(() => saveCreds()).catch((err) => {\n"
            "      console.error('Could not save WhatsApp credentials:', err?.message || err);\n"
            "    });\n"
            "    lidToPhone = buildLidMap();\n"
            "  });\n"
        ),
    ),
    (
        "        setTimeout(() => process.exit(0), 2000);\n",
        "        setTimeout(() => credsSettled().finally(() => process.exit(0)), 2000);\n",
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
