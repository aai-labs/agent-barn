import json
from unittest.mock import MagicMock, patch

import httpx
import pytest

from api.infrastructure.slack.client import (
    SlackApiError,
    SlackClient,
    SlackFetchError,
    clear_directory_cache,
)

_REQUEST = httpx.Request("GET", "https://slack.com/api/users.list")


def _resp(page: dict, *, status: int = 200, headers: dict | None = None) -> httpx.Response:
    """An httpx.Response carrying page as the JSON body."""
    return httpx.Response(status, json=page, headers=headers, request=_REQUEST)


def _mock_httpx(items: list) -> MagicMock:
    """Mock for httpx.request: each item is a Response to return or an Exception to raise."""
    return MagicMock(side_effect=list(items))


_USERS_PAGE = {
    "ok": True,
    "members": [{"id": "U1", "name": "alice", "profile": {}}],
    "response_metadata": {"next_cursor": ""},
}


@pytest.fixture(autouse=True)
def _clear_cache():
    clear_directory_cache()
    yield
    clear_directory_cache()


# --- pagination & parsing --------------------------------------------------


def test_list_users_paginates_all_pages():
    pages = [
        {
            "ok": True,
            "members": [{"id": "U1", "name": "alice", "profile": {"display_name": "Al"}}],
            "response_metadata": {"next_cursor": "next"},
        },
        {
            "ok": True,
            "members": [{"id": "U2", "name": "bob", "profile": {"display_name": "Bobby"}}],
            "response_metadata": {"next_cursor": ""},
        },
    ]
    with patch("httpx.request", _mock_httpx([_resp(p) for p in pages])):
        users = SlackClient("xoxb-token").list_users()

    assert [u["id"] for u in users] == ["U1", "U2"]


def test_list_users_extracts_display_name_and_excludes_bots_and_deleted():
    pages = [
        {
            "ok": True,
            "members": [
                {
                    "id": "U1",
                    "name": "alice",
                    "real_name": "Alice Top",
                    "profile": {"display_name": "Ally", "real_name": "Alice Smith"},
                },
                {"id": "U2", "name": "bob", "deleted": True},
                {"id": "U3", "name": "mybot", "is_bot": True},
            ],
            "response_metadata": {"next_cursor": ""},
        },
    ]
    with patch("httpx.request", _mock_httpx([_resp(p) for p in pages])):
        users = SlackClient("xoxb-token").list_users()

    assert len(users) == 1
    assert users[0] == {
        "id": "U1",
        "name": "alice",
        "real_name": "Alice Smith",
        "display_name": "Ally",
    }


def test_list_users_search_matches_display_name():
    pages = [
        {
            "ok": True,
            "members": [
                {"id": "U1", "name": "alice", "profile": {"display_name": "Wizard"}},
                {"id": "U2", "name": "bob", "profile": {"display_name": "Sorcerer"}},
            ],
            "response_metadata": {"next_cursor": ""},
        },
    ]
    with patch("httpx.request", _mock_httpx([_resp(p) for p in pages])):
        users = SlackClient("xoxb-token").list_users(search="wiz")

    assert [u["id"] for u in users] == ["U1"]


def test_list_channels_paginates_all_pages():
    pages = [
        {
            "ok": True,
            "channels": [{"id": "C1", "name": "general", "is_private": False}],
            "response_metadata": {"next_cursor": "next"},
        },
        {
            "ok": True,
            "channels": [{"id": "C2", "name": "secret", "is_private": True}],
            "response_metadata": {"next_cursor": ""},
        },
    ]
    with patch("httpx.request", _mock_httpx([_resp(p) for p in pages])):
        channels = SlackClient("xoxb-token").list_channels()

    assert [c["id"] for c in channels] == ["C1", "C2"]
    assert channels[1]["is_private"] is True


_MIXED_USERS_PAGE = {
    "ok": True,
    "members": [
        {"id": "U1", "name": "alice", "profile": {"display_name": "Ally"}},
        {"id": "U2", "name": "bob", "deleted": True},
        {"id": "U3", "name": "mybot", "is_bot": True},
    ],
    "response_metadata": {"next_cursor": ""},
}


def test_list_users_include_flags_keep_bots_and_deleted():
    with patch("httpx.request", _mock_httpx([_resp(_MIXED_USERS_PAGE)])):
        users = SlackClient("xoxb-token").list_users(include_bots=True, include_deleted=True)

    assert [u["id"] for u in users] == ["U1", "U2", "U3"]
    # The projection never leaks the internal filter flags.
    assert set(users[0]) == {"id", "name", "real_name", "display_name"}


def test_list_users_can_include_only_bots_or_only_deleted():
    with patch("httpx.request", _mock_httpx([_resp(_MIXED_USERS_PAGE)])):
        c = SlackClient("xoxb-token")
        with_bots = c.list_users(include_bots=True)  # one sweep, then cached
        with_deleted = c.list_users(include_deleted=True)

    assert [u["id"] for u in with_bots] == ["U1", "U3"]
    assert [u["id"] for u in with_deleted] == ["U1", "U2"]


def test_list_bots_returns_only_active_bots_and_shares_the_member_sweep():
    page = {
        "ok": True,
        "members": [
            {"id": "U1", "name": "alice"},
            {"id": "U2", "name": "bob", "deleted": True},
            {"id": "U3", "name": "mybot", "is_bot": True},
            {"id": "U4", "name": "oldbot", "is_bot": True, "deleted": True},
            {"id": "U5", "name": "scanner", "is_bot": True, "profile": {"real_name": "Security Scanner"}},
        ],
    }
    with patch("httpx.request", _mock_httpx([_resp(page)])) as request:
        client = SlackClient("xoxb-token")
        people = client.list_users()
        bots = client.list_bots()
        found = client.list_bots("security")

    assert [u["id"] for u in people] == ["U1"]
    assert [u["id"] for u in bots] == ["U3", "U5"]
    assert found == [{"id": "U5", "name": "scanner", "real_name": "Security Scanner", "display_name": ""}]
    assert request.call_count == 1


# --- name resolution --------------------------------------------------------


_NAME_RESOLUTION_USERS_PAGE = {
    "ok": True,
    "members": [
        {"id": "U1", "name": "alice", "real_name": "Alice Smith", "profile": {"display_name": "Ally"}},
        {"id": "U2", "name": "bob", "real_name": "Bob Jones", "profile": {}},
        {"id": "U3", "name": "carol", "profile": {}},
    ],
    "response_metadata": {"next_cursor": ""},
}

_NAME_RESOLUTION_CHANNELS_PAGE = {
    "ok": True,
    "channels": [{"id": "C1", "name": "ops-alerts", "is_private": False}],
    "response_metadata": {"next_cursor": ""},
}

_DM_CHANNELS_PAGE = {
    "ok": True,
    "channels": [{"id": "D1", "user": "U1"}],
    "response_metadata": {"next_cursor": ""},
}


# --- error semantics -------------------------------------------------------


def test_fetcher_non_ok_response_raises_and_is_not_cached():
    bad = {"ok": False, "error": "ratelimited"}
    mock = _mock_httpx([_resp(bad), _resp(_USERS_PAGE)])
    with patch("httpx.request", mock):
        c = SlackClient("xoxb-token")
        with pytest.raises(SlackFetchError):
            c.list_users()
        # The failure was not cached: the next call sweeps Slack again.
        users = c.list_users()

    assert [u["id"] for u in users] == ["U1"]
    assert mock.call_count == 2


# --- token validation ------------------------------------------------------


def test_validate_bot_token_ok():
    with patch("httpx.request", _mock_httpx([_resp({"ok": True})])):
        ok, message = SlackClient("xoxb-token").validate_bot_token()

    assert ok is True
    assert message == ""


def test_validate_bot_token_maps_known_error():
    with patch("httpx.request", _mock_httpx([_resp({"ok": False, "error": "invalid_auth"})])):
        ok, message = SlackClient("xoxb-token").validate_bot_token()

    assert ok is False
    assert "invalid" in message.lower()


def test_validate_bot_token_falls_back_for_unknown_error():
    with patch("httpx.request", _mock_httpx([_resp({"ok": False, "error": "weird"})])):
        ok, message = SlackClient("xoxb-token").validate_bot_token()

    assert ok is False
    assert "weird" in message


def test_validate_app_token_ok_uses_app_token():
    mock = _mock_httpx([_resp({"ok": True})])
    with patch("httpx.request", mock):
        ok, message = SlackClient("xoxb-token", app_token="xapp-token").validate_app_token()

    assert ok is True
    assert message == ""
    # The app token (not the bot token) authenticates the app-level call.
    assert mock.call_args.kwargs["headers"]["Authorization"] == "Bearer xapp-token"


def test_validate_app_token_missing_returns_error_without_request():
    mock = _mock_httpx([])  # must not be called
    with patch("httpx.request", mock):
        ok, message = SlackClient("xoxb-token").validate_app_token()

    assert ok is False
    assert message
    assert mock.call_count == 0


def test_validate_bot_token_unreachable_slack_returns_error():
    # A transport error is retried to the budget, then surfaces as a clean message.
    errors = [httpx.ConnectError("down", request=_REQUEST)] * 3
    with patch("httpx.request", _mock_httpx(errors)), patch("api.infrastructure.slack.transport.time.sleep"):
        ok, message = SlackClient("xoxb-token").validate_bot_token()

    assert ok is False
    assert "Could not reach Slack" in message


# --- get_bot_info ----------------------------------------------------------


def test_get_bot_info_returns_fields_on_success():
    payload = {
        "ok": True,
        "app_id": "ATEST123",
        "user_id": "UBOT123",
        "user": "my-bot",
        "team": "My Workspace",
    }
    with patch("httpx.request", _mock_httpx([_resp(payload)])):
        info = SlackClient("xoxb-token").get_bot_info()

    assert info == {"app_id": "ATEST123", "user_id": "UBOT123", "bot_name": "my-bot", "team": "My Workspace"}


def test_get_bot_info_returns_empty_dict_on_non_ok():
    with patch("httpx.request", _mock_httpx([_resp({"ok": False, "error": "invalid_auth"})])):
        info = SlackClient("xoxb-token").get_bot_info()

    assert info == {}


def test_get_bot_info_returns_empty_dict_on_network_error():
    errors = [httpx.ConnectError("down", request=_REQUEST)] * 3
    with patch("httpx.request", _mock_httpx(errors)), patch("api.infrastructure.slack.transport.time.sleep"):
        info = SlackClient("xoxb-token").get_bot_info()

    assert info == {}


# --- workspace and users -----------------------------------------------------


@pytest.mark.parametrize("call", ["get_workspace", "get_user", "recent_messages", "get_message"])
def test_an_unreachable_slack_is_a_fetch_error_for_slack_reads(call: str):
    # Callers answer "could not reach Slack" for a SlackFetchError; anything else would be a 500.
    errors = [httpx.ConnectError("down", request=_REQUEST)] * 3
    with patch("httpx.request", _mock_httpx(errors)), patch("api.infrastructure.slack.transport.time.sleep"):
        client = SlackClient("xoxb-token")
        with pytest.raises(SlackFetchError):
            {
                "get_workspace": client.get_workspace,
                "get_user": lambda: client.get_user("U1"),
                "recent_messages": lambda: client.recent_messages("C1", "1.0"),
                "get_message": lambda: client.get_message("C1", "1.0", "0.5"),
            }[call]()


# --- Custom Slack server -----------------------------------------------------


def _resolves_to(address: str):
    import socket

    rows = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))]
    return patch("api.infrastructure.public_http.socket.getaddrinfo", return_value=rows)


def test_custom_server_calls_go_to_its_api_pinned_to_the_checked_address():
    request = _mock_httpx([_resp({"ok": True, "user_id": "U204", "team": "Chatty"})])
    with _resolves_to("93.184.216.34"), patch("httpx.Client.request", request):
        ok, _ = SlackClient("xoxb-t", api_url="https://chat.example.com/slack/api/").validate_bot_token()

    assert ok
    _, url = request.call_args.args
    kwargs = request.call_args.kwargs
    assert url == "https://93.184.216.34/slack/api/auth.test"
    assert kwargs["headers"]["Host"] == "chat.example.com"
    assert kwargs["extensions"] == {"sni_hostname": "chat.example.com"}


def test_custom_server_on_a_private_address_is_refused_without_a_request():
    request = _mock_httpx([])
    with _resolves_to("10.0.0.5"), patch("httpx.request", request), patch("httpx.Client.request", request):
        ok, reason = SlackClient("xoxb-t", api_url="https://chat.internal/slack/api").validate_bot_token()

    assert not ok
    assert "Private" in reason
    request.assert_not_called()


def test_slack_itself_is_not_pinned():
    request = _mock_httpx([_resp({"ok": True})])
    with patch("httpx.request", request):
        SlackClient("xoxb-t").validate_bot_token()

    assert request.call_args.args[1] == "https://slack.com/api/auth.test"
    assert "extensions" not in request.call_args.kwargs


def test_directory_cache_is_kept_apart_per_server():
    page = {"ok": True, "members": [{"id": "U1", "name": "a", "profile": {}}], "response_metadata": {}}
    other = {"ok": True, "members": [{"id": "U2", "name": "b", "profile": {}}], "response_metadata": {}}
    with (
        _resolves_to("93.184.216.34"),
        patch("httpx.request", _mock_httpx([_resp(page)])),
        patch("httpx.Client.request", _mock_httpx([_resp(other)])),
    ):
        slack = SlackClient("xoxb-same").list_users()
        custom = SlackClient("xoxb-same", api_url="https://chat.example.com/slack/api/").list_users()

    assert [u["id"] for u in slack] == ["U1"]
    assert [u["id"] for u in custom] == ["U2"]


# --- messages and workspace --------------------------------------------------------


def test_post_message_sends_blocks_without_unfurling_and_returns_its_ts():
    request = _mock_httpx([_resp({"ok": True, "ts": "1780000000.000100"})])
    with patch("httpx.request", request):
        ts = SlackClient("xoxb-token").post_message("D1", "fallback", blocks=[{"type": "divider"}])

    sent = json.loads(request.call_args.kwargs["content"])
    assert ts == "1780000000.000100"
    assert sent == {
        "channel": "D1",
        "text": "fallback",
        "unfurl_links": False,
        "unfurl_media": False,
        "blocks": [{"type": "divider"}],
    }


def test_update_message_replaces_the_blocks_even_when_none_remain():
    request = _mock_httpx([_resp({"ok": True, "ts": "1"})])
    with patch("httpx.request", request):
        SlackClient("xoxb-token").update_message("D1", "1", "settled")

    assert json.loads(request.call_args.kwargs["content"]) == {
        "channel": "D1",
        "ts": "1",
        "text": "settled",
        "blocks": [],
    }


@pytest.mark.parametrize("call", ["post", "update", "workspace", "open_dm"])
def test_a_slack_refusal_carries_its_code(call):
    with patch("httpx.request", _mock_httpx([_resp({"ok": False, "error": "user_not_found"})])):
        client = SlackClient("xoxb-token")
        with pytest.raises(SlackApiError) as raised:
            {
                "post": lambda: client.post_message("D1", "x"),
                "update": lambda: client.update_message("D1", "1", "x"),
                "workspace": client.get_workspace,
                "open_dm": lambda: client.open_dm("U1"),
            }[call]()

    assert raised.value.code == "user_not_found"


def test_an_unreachable_slack_is_a_fetch_error_not_a_refusal():
    with patch("httpx.request", _mock_httpx([httpx.ConnectError("down")] * 5)), patch("time.sleep"):
        with pytest.raises(SlackFetchError) as raised:
            SlackClient("xoxb-token").post_message("D1", "x")

    assert not isinstance(raised.value, SlackApiError)


def test_get_workspace_reads_the_team_from_auth_test():
    body = {"ok": True, "team_id": "T1", "team": "Acme", "enterprise_id": ""}
    with patch("httpx.request", _mock_httpx([_resp(body)])):
        assert SlackClient("xoxb-token").get_workspace() == {"team_id": "T1", "team": "Acme", "enterprise_id": None}
