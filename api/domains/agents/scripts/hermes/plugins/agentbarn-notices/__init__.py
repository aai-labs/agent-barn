import hashlib
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

_INTERRUPTED_TURNS_DIR = os.environ.get("AGENTBARN_INTERRUPTED_TURNS_DIR", "/tmp/agentbarn-interrupted-turns")
_CONVERSATION = "connection:"


def _on_session_end(task_id="", interrupted=False, **_):
    if not interrupted or _CONVERSATION not in (task_id or ""):
        return
    directory = Path(_INTERRUPTED_TURNS_DIR)
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        (directory / hashlib.sha256(task_id.encode()).hexdigest()).touch()
    except OSError as exc:
        logger.warning("could not record an interrupted turn: %s", exc)


def register(ctx):
    ctx.register_hook("on_session_end", _on_session_end)
