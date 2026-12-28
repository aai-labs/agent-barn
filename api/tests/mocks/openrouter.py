from collections.abc import Callable

import httpx

_BLOCKED_HOST = "openrouter.ai"


def make_openrouter_blocking_get(real_get: Callable) -> Callable:
    """OpenRouter unreachable: starting an OpenClaw Agent reads its catalogue and goes on without it."""

    def _guarded_get(*args, **kwargs):
        url = str(args[0] if args else kwargs.get("url", ""))
        if _BLOCKED_HOST in url:
            raise httpx.ConnectError(f"Tests do not call {_BLOCKED_HOST}.")
        return real_get(*args, **kwargs)

    return _guarded_get
