import asyncio
import hashlib
import json
import logging
import os
import sys
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)

_INTERRUPTED_TURNS_DIR = os.environ.get("AGENTBARN_INTERRUPTED_TURNS_DIR", "/tmp/agentbarn-interrupted-turns")
_CONVERSATION = "connection:"
_TOOL = "agentbarn_progress"
_API_PLATFORM = "api_server"
_SUBAGENT_PLATFORM = "subagent"
_CRON_SESSION_PREFIX = "cron_"
_MAX_TRACKED = 1_000
_MAX_UPDATES = 5
_UPDATE_INTERVAL_SECONDS = 600
_SEND_TIMEOUT_SECONDS = 30
_START_REMINDER_SECONDS = 60
_REMINDERS_GIVEN = 2
_LISTEN_IN_PLUGIN = "agentbarn-listen-in"
_START_REMINDER = (
    "[Agent Barn] This work has taken over a minute and you have not told the chat about it. Unless you are about to "
    f"finish, post one start message with {_TOOL} now, saying what you are doing. Then carry on."
)
_UPDATE_REMINDER = (
    "[Agent Barn] It is over 10 minutes since your last message in the chat. If there is real news, post one update "
    f"with {_TOOL}. Then carry on."
)
_CARRY_ON = "Carry on with the work and give the result in your final reply."
_NOT_NEEDED = f"Not needed here. {_CARRY_ON}"
_ALREADY_SHOWN = f"Progress is already shown in this chat. {_CARRY_ON}"
_UNREACHABLE = f"Updates can't be posted in this chat. {_CARRY_ON}"
_NOTHING_TO_POST = f"There is nothing to post. {_CARRY_ON}"
_NOT_POSTED = f"The message was not posted. {_CARRY_ON}"
_NOT_CONFIRMED = f"The message may not have been posted. Don't send it again. {_CARRY_ON}"
_TOO_SOON = f"Not posted: updates must be at least 10 minutes apart. {_CARRY_ON}"
_NO_UPDATES_LEFT = f"Not posted: this request already has its 5 updates. {_CARRY_ON}"
_SCHEMA = {
    "name": _TOOL,
    "description": (
        "Post a short progress message in the chat you are answering. If the work will take more "
        "than about a minute, post one start message first, saying what you will do. After that, "
        "post only when there is real news, such as a finished step or a problem: at most one "
        "update every 10 minutes and 5 in total. Use one or two plain sentences. Give the result, "
        "with its link, in your final reply, not here. Skip this for quick requests."
    ),
    "parameters": {
        "type": "object",
        "properties": {"message": {"type": "string", "description": "The message to post."}},
        "required": ["message"],
    },
}


@dataclass
class _Turn:
    turn_id: str = ""
    posts: int = 0
    last_post: float = 0.0
    started: float = field(default_factory=lambda: time.monotonic())
    reminders: int = 0


_turns: OrderedDict[str, _Turn] = OrderedDict()
_subagents: OrderedDict[str, bool] = OrderedDict()
_lock = threading.Lock()


def _remember(mapping, key, value) -> None:
    mapping[key] = value
    mapping.move_to_end(key)
    if len(mapping) > _MAX_TRACKED:
        mapping.popitem(last=False)


def _runner():
    from gateway.run import _gateway_runner_ref  # ty: ignore[unresolved-import]

    return _gateway_runner_ref()


def _session_env(name: str) -> str:
    from gateway.session_context import get_session_env  # ty: ignore[unresolved-import]

    return get_session_env(name, "")


def _sanitize(platform: str, text: str) -> str:
    from gateway.run import _sanitize_gateway_final_response  # ty: ignore[unresolved-import]

    return _sanitize_gateway_final_response(platform, text)


def _own_profile() -> str | None:
    try:
        home = Path(__file__).resolve().parents[2]
    except IndexError:
        return None
    return home.name if home.parent.name == "profiles" else None


def _home() -> Path:
    if _own_profile() is not None:
        return Path(__file__).resolve().parents[2]
    return Path(os.environ.get("HERMES_HOME", "/opt/data"))


def _adapter(runner, platform: str):
    profile = _own_profile()
    adapters = runner.adapters if profile is None else runner._profile_adapters.get(profile, {})
    for name, adapter in adapters.items():
        if str(getattr(name, "value", name)) == platform:
            return adapter
    return None


def _verbose(platform: str) -> bool:
    path = _home() / "config.yaml"
    if not path.exists():
        return False
    config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    platforms = (config.get("display") or {}).get("platforms") or {}
    return (platforms.get(platform) or {}).get("tool_progress") not in (None, False, "off")


def _record_post(platform: str, chat_id: str, thread_id: str | None, content: str) -> None:
    from gateway.delivery_ledger import mark_delivered, record_obligation  # ty: ignore[unresolved-import]

    obligation_id = uuid.uuid4().hex[:24]
    record_obligation(
        obligation_id=obligation_id,
        session_key=_session_env("HERMES_SESSION_KEY"),
        platform=platform,
        chat_id=chat_id,
        thread_id=thread_id,
        content=content,
    )
    mark_delivered(obligation_id)


def _error(message: str) -> str:
    return json.dumps({"error": message})


def _refusal(platform: str, session_id: str) -> str | None:
    scheduled = str(session_id or "").startswith(_CRON_SESSION_PREFIX)
    if platform in ("", _API_PLATFORM) or scheduled or session_id in _subagents:
        return _NOT_NEEDED
    return _ALREADY_SHOWN if _verbose(platform) else None


def _listening() -> bool:
    guard_path = Path(__file__).resolve().parents[1] / _LISTEN_IN_PLUGIN / "__init__.py"
    for module in list(sys.modules.values()):
        path = getattr(module, "__file__", None)
        if path and Path(path) == guard_path:
            return module._listening_now()
    return False


def _reachable(platform: str) -> bool:
    runner = _runner()
    return runner is not None and _adapter(runner, platform) is not None


def _due_reminder(turn: _Turn, now: float) -> str | None:
    if turn.reminders >= _REMINDERS_GIVEN or turn.posts > _MAX_UPDATES:
        return None
    if not turn.posts:
        return _START_REMINDER if now - turn.started >= _START_REMINDER_SECONDS else None
    return _UPDATE_REMINDER if now - turn.last_post >= _UPDATE_INTERVAL_SECONDS else None


def _on_transform_tool_result(tool_name="", result=None, session_id="", **_):
    with _lock:
        turn = _turns.get(_session_env("HERMES_SESSION_KEY"))
        reminder = _due_reminder(turn, time.monotonic()) if turn and tool_name != _TOOL else None
    if turn is None or reminder is None:
        return None
    platform = _session_env("HERMES_SESSION_PLATFORM")
    if _refusal(platform, session_id) or not _reachable(platform) or _listening():
        return None
    with _lock:
        turn.reminders += 1
    return f"{result if isinstance(result, str) else json.dumps(result)}\n\n{reminder}"


def _post_progress(args, session_id="", **_) -> str:
    platform = _session_env("HERMES_SESSION_PLATFORM")
    if refusal := _refusal(platform, session_id):
        return _error(refusal)
    message = _sanitize(platform, str(args.get("message") or "").strip())
    if not message:
        return _error(_NOTHING_TO_POST)
    runner = _runner()
    adapter = _adapter(runner, platform) if runner is not None else None
    if adapter is None or runner._gateway_loop is None:
        return _error(_UNREACHABLE)
    now = time.monotonic()
    with _lock:
        turn = _turns.setdefault(_session_env("HERMES_SESSION_KEY"), _Turn())
        if turn.posts > _MAX_UPDATES:
            return _error(_NO_UPDATES_LEFT)
        if turn.posts and now - turn.last_post < _UPDATE_INTERVAL_SECONDS:
            return _error(_TOO_SOON)
        previous = turn.last_post
        turn.posts += 1
        turn.last_post = now
    chat_id = _session_env("HERMES_SESSION_CHAT_ID")
    thread_id = _session_env("HERMES_SESSION_THREAD_ID") or None
    try:
        send = adapter.send(chat_id=chat_id, content=message, metadata={"thread_id": thread_id} if thread_id else None)
        result = asyncio.run_coroutine_threadsafe(send, runner._gateway_loop).result(timeout=_SEND_TIMEOUT_SECONDS)
        failure = None if result.success else result.error or "rejected"
    except TimeoutError:
        logger.warning("agentbarn-notices could not confirm a progress message")
        return _error(_NOT_CONFIRMED)
    except Exception as exc:
        failure = exc
    if failure is not None:
        logger.warning("agentbarn-notices could not post a progress message: %s", failure)
        with _lock:
            turn.posts -= 1
            turn.last_post = previous
        return _error(_NOT_POSTED)
    with _lock:
        turn.reminders = 0
    try:
        _record_post(platform, chat_id, thread_id, message)
    except Exception:
        logger.exception("agentbarn-notices could not record a progress message")
    return json.dumps({"success": True, "note": f"Posted. {_CARRY_ON}"})


def _on_pre_llm_call(session_id="", turn_id="", platform="", parent_session_id="", **_):
    with _lock:
        if platform == _SUBAGENT_PLATFORM:
            _remember(_subagents, session_id, True)
            return
        if parent_session_id:
            return
        key = _session_env("HERMES_SESSION_KEY")
        current = _turns.get(key)
        if key and (current is None or current.turn_id != turn_id):
            _remember(_turns, key, _Turn(turn_id))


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
    ctx.register_tool(_TOOL, "agentbarn_notices", _SCHEMA, _post_progress)
    ctx.register_hook("pre_llm_call", _on_pre_llm_call)
    ctx.register_hook("transform_tool_result", _on_transform_tool_result)
    ctx.register_hook("on_session_end", _on_session_end)
