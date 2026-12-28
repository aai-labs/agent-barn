import asyncio
from contextlib import suppress
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, Mock, call, patch
from uuid import uuid4

from fastapi.responses import StreamingResponse
from redis.exceptions import RedisError
from starlette.types import Message

from api.api_app import create_app
from api.core.config import Config
from api.domains.auth.models import CurrentUserContext
from api.domains.communications.models import ApprovalRequest, CommunicationDeliveryStatus
from api.domains.conversations.models import MessageDirection
from api.domains.rbac.catalog import PermissionKey
from api.domains.web_chat.models import WebChatMessageRead, WebChatThreadRead, WebChatTurnRead, WebChatTurnStatus
from api.domains.web_chat.service import SentWebChatMessage, WebChatService
from api.infrastructure.communication_signals import (
    CommunicationSignal,
    CommunicationSignalBus,
    CommunicationSignalType,
)


def test_stream_updates_authorizes_before_returning_async_stream() -> None:
    agent_id = uuid4()
    context = cast(CurrentUserContext, SimpleNamespace(user=SimpleNamespace(id=uuid4())))
    authorization = Mock()
    authorization.require_action.return_value = SimpleNamespace(id=agent_id, organization_id=uuid4())
    connections = Mock()
    connections.get_active_by_platform_key.return_value = SimpleNamespace(id=uuid4())
    signals = Mock()
    signals.latest_cursor_async = AsyncMock(return_value="10-0")
    signals.wait_async = AsyncMock(return_value=("10-0", []))
    service = WebChatService(
        config=cast(Config, SimpleNamespace(agent_token_encryption_key="key")),
        authorization=authorization,
        connections=connections,
        web_chat_repository=Mock(),
        gateway=Mock(),
        signals=cast(CommunicationSignalBus, signals),
        usage=Mock(),
        artifacts=Mock(),
        titles=Mock(),
    )

    stream = service.stream_updates(agent_id, context, "thread-1")

    authorization.require_action.assert_called_once_with(context, agent_id, PermissionKey.ACTIVITY_READ)
    with patch.object(service, "_list_messages_for_connection", return_value=[]):

        async def read_frames() -> tuple[str, str]:
            return await stream.__anext__(), await stream.__anext__()

        assert asyncio.run(read_frames()) == (": connected\n\n", ": keep-alive\n\n")

    signals.latest_cursor_async.assert_awaited_once_with(agent_id)
    signals.wait_async.assert_awaited_once_with(agent_id, "10-0")


def test_stream_updates_does_not_create_a_connection_for_a_read() -> None:
    agent_id = uuid4()
    context = cast(CurrentUserContext, SimpleNamespace(user=SimpleNamespace(id=uuid4())))
    authorization = Mock()
    authorization.require_action.return_value = SimpleNamespace(id=agent_id, organization_id=uuid4())
    connections = Mock()
    connections.get_active_by_platform_key.return_value = None
    signals = Mock()
    signals.latest_cursor_async = AsyncMock(return_value="10-0")
    signals.wait_async = AsyncMock(return_value=("10-0", []))
    service = WebChatService(
        config=cast(Config, SimpleNamespace(agent_token_encryption_key="key")),
        authorization=authorization,
        connections=connections,
        web_chat_repository=Mock(),
        gateway=Mock(),
        signals=cast(CommunicationSignalBus, signals),
        usage=Mock(),
        artifacts=Mock(),
        titles=Mock(),
    )

    stream = service.stream_updates(agent_id, context, "thread-1")

    async def read_frames() -> tuple[str, str]:
        return await stream.__anext__(), await stream.__anext__()

    assert asyncio.run(read_frames()) == (": connected\n\n", ": keep-alive\n\n")
    connections.create.assert_not_called()


def test_stream_updates_uses_incremental_reads_and_targeted_status_refreshes() -> None:
    agent_id = uuid4()
    connection_id = uuid4()
    user_id = uuid4()
    changed_delivery_id = uuid4()
    context = cast(CurrentUserContext, SimpleNamespace(user=SimpleNamespace(id=user_id)))
    authorization = Mock()
    authorization.require_action.return_value = SimpleNamespace(id=agent_id, organization_id=uuid4())
    connections = Mock()
    connections.get_active_by_platform_key.return_value = SimpleNamespace(id=connection_id)
    signals = Mock()
    signals.latest_cursor_async = AsyncMock(return_value="10-0")
    signals.wait_async = AsyncMock(
        side_effect=[
            (
                "11-0",
                [
                    CommunicationSignal(type=CommunicationSignalType.DELIVERY_AVAILABLE),
                    CommunicationSignal(
                        type=CommunicationSignalType.MESSAGE_CHANGED,
                        delivery_id=changed_delivery_id,
                    ),
                ],
            ),
            (
                "12-0",
                [CommunicationSignal(type=CommunicationSignalType.DELIVERY_AVAILABLE)],
            ),
        ]
    )
    occurred_at = datetime.now(UTC)
    first_new_message = WebChatMessageRead(
        id=uuid4(),
        direction=MessageDirection.INBOUND,
        content="new message",
        occurred_at=occurred_at,
        delivery_status=CommunicationDeliveryStatus.PENDING,
    )
    existing_message = WebChatMessageRead(
        id=uuid4(),
        direction=MessageDirection.INBOUND,
        content="existing message",
        occurred_at=occurred_at,
        delivery_status=CommunicationDeliveryStatus.PROCESSING,
    )
    changed_message = existing_message.model_copy(update={"delivery_status": CommunicationDeliveryStatus.SUCCEEDED})
    second_new_message = WebChatMessageRead(
        id=uuid4(),
        direction=MessageDirection.OUTBOUND,
        content="reply",
        occurred_at=occurred_at,
        delivery_status=CommunicationDeliveryStatus.SUCCEEDED,
    )
    service = WebChatService(
        config=cast(Config, SimpleNamespace(agent_token_encryption_key="key")),
        authorization=authorization,
        connections=connections,
        web_chat_repository=Mock(),
        gateway=Mock(),
        signals=cast(CommunicationSignalBus, signals),
        usage=Mock(),
        artifacts=Mock(),
        titles=Mock(),
    )

    with (
        patch.object(
            service,
            "_list_messages_for_connection",
            side_effect=[[], [first_new_message], [second_new_message]],
        ) as list_messages,
        patch.object(service, "_message_for_delivery", return_value=changed_message) as message_for_delivery,
    ):
        stream = service.stream_updates(agent_id, context, "thread-1")

        async def read_frames() -> list[str]:
            return [await stream.__anext__() for _ in range(4)]

        frames = asyncio.run(read_frames())

    assert frames == [
        ": connected\n\n",
        f"data: {first_new_message.model_dump_json()}\n\n",
        f"data: {changed_message.model_dump_json()}\n\n",
        f"data: {second_new_message.model_dump_json()}\n\n",
    ]
    assert [call.kwargs["after_id"] for call in list_messages.call_args_list] == [
        None,
        None,
        first_new_message.id,
    ]
    message_for_delivery.assert_called_once_with(
        delivery_id=changed_delivery_id,
        connection_id=connection_id,
        channel_id=str(user_id),
        thread_id="thread-1",
    )


def _service(agent_id, connection_id, signals, authorization: Mock | None = None) -> WebChatService:
    authorization = authorization or Mock()
    authorization.require_action.return_value = SimpleNamespace(id=agent_id, organization_id=uuid4())
    connections = Mock()
    connections.get_active_by_platform_key.return_value = SimpleNamespace(id=connection_id)
    return WebChatService(
        config=cast(Config, SimpleNamespace(agent_token_encryption_key="key")),
        authorization=authorization,
        connections=connections,
        web_chat_repository=Mock(),
        gateway=Mock(),
        signals=cast(CommunicationSignalBus, signals),
        usage=Mock(),
        artifacts=Mock(),
        titles=Mock(),
    )


def _message(content: str) -> WebChatMessageRead:
    return WebChatMessageRead(
        id=uuid4(),
        direction=MessageDirection.INBOUND,
        content=content,
        occurred_at=datetime.now(UTC),
        delivery_status=CommunicationDeliveryStatus.SUCCEEDED,
    )


def test_a_resumed_stream_replays_every_page_from_its_cursor() -> None:
    agent_id = uuid4()
    context = cast(CurrentUserContext, SimpleNamespace(user=SimpleNamespace(id=uuid4())))
    signals = Mock()
    signals.latest_cursor_async = AsyncMock(return_value="10-0")
    signals.wait_async = AsyncMock(return_value=("10-0", []))
    service = _service(agent_id, uuid4(), signals)
    cursor_id = uuid4()
    first, second, third = _message("first"), _message("second"), _message("third")

    with (
        patch("api.domains.web_chat.service.MESSAGE_PAGE_LIMIT", 2),
        patch.object(service, "_list_messages_for_connection", side_effect=[[first, second], [third]]) as list_messages,
    ):
        stream = service.stream_updates(agent_id, context, "thread-1", from_id=cursor_id)

        async def read_frames() -> list[str]:
            return [await stream.__anext__() for _ in range(5)]

        frames = asyncio.run(read_frames())

    assert frames == [
        ": connected\n\n",
        f"data: {first.model_dump_json()}\n\n",
        f"data: {second.model_dump_json()}\n\n",
        f"data: {third.model_dump_json()}\n\n",
        ": keep-alive\n\n",
    ]
    assert [(call.kwargs.get("from_id"), call.kwargs["after_id"]) for call in list_messages.call_args_list] == [
        (cursor_id, None),
        (None, second.id),
    ]


def test_the_thread_list_stream_sends_the_list_only_when_it_changes() -> None:
    agent_id = uuid4()
    context = cast(CurrentUserContext, SimpleNamespace(user=SimpleNamespace(id=uuid4())))
    wakeup = [CommunicationSignal(type=CommunicationSignalType.DELIVERY_AVAILABLE)]
    signals = Mock()
    signals.latest_cursor_async = AsyncMock(return_value="10-0")
    signals.wait_async = AsyncMock(side_effect=[("11-0", wakeup), ("12-0", wakeup), ("12-0", [])])
    authorization = Mock()
    service = _service(agent_id, uuid4(), signals, authorization)
    first = WebChatThreadRead(
        thread_id="a", title="A", last_message_id=uuid4(), last_occurred_at=None, last_content=None
    )
    second = first.model_copy(update={"thread_id": "b", "title": "B"})

    with patch.object(service, "_threads_for_connection", side_effect=[[first], [first], [second, first]]):
        stream = service.stream_threads(agent_id, context)
        authorization.require_action.assert_called_once_with(context, agent_id, PermissionKey.ACTIVITY_READ)

        async def read_frames() -> list[str]:
            return [await stream.__anext__() for _ in range(3)]

        frames = asyncio.run(read_frames())

    assert frames == [
        f"data: [{first.model_dump_json()}]\n\n",
        f"data: [{second.model_dump_json()},{first.model_dump_json()}]\n\n",
        ": keep-alive\n\n",
    ]


def test_the_thread_list_stream_resends_an_unchanged_list_after_a_chat_list_change() -> None:
    agent_id = uuid4()
    context = cast(CurrentUserContext, SimpleNamespace(user=SimpleNamespace(id=uuid4())))
    changed = [CommunicationSignal(type=CommunicationSignalType.THREADS_CHANGED)]
    signals = Mock()
    signals.latest_cursor_async = AsyncMock(return_value="10-0")
    signals.wait_async = AsyncMock(side_effect=[("11-0", changed), ("12-0", [])])
    service = _service(agent_id, uuid4(), signals, Mock())
    only = WebChatThreadRead(
        thread_id="a", title="A", last_message_id=uuid4(), last_occurred_at=None, last_content=None
    )

    with patch.object(service, "_threads_for_connection", side_effect=[[only], [only]]):
        stream = service.stream_threads(agent_id, context)

        async def read_frames() -> list[str]:
            return [await stream.__anext__() for _ in range(3)]

        frames = asyncio.run(read_frames())

    assert frames == [
        f"data: [{only.model_dump_json()}]\n\n",
        f"data: [{only.model_dump_json()}]\n\n",
        ": keep-alive\n\n",
    ]


def test_a_failed_title_request_does_not_fail_a_restore_or_its_wakeup() -> None:
    agent_id, connection_id = uuid4(), uuid4()
    context = cast(CurrentUserContext, SimpleNamespace(user=SimpleNamespace(id=uuid4())))
    signals = Mock()
    service = _service(agent_id, connection_id, signals)
    cast(Mock, service.titles).request.side_effect = RuntimeError("database unavailable")

    service.restore_thread(agent_id, "a", context)

    cast(Mock, service.web_chat_repository).restore_thread_if_deleted.assert_called_once()
    assert signals.publish.call_args_list == [
        call(agent_id, CommunicationSignal(type=CommunicationSignalType.THREADS_CHANGED))
    ]


def test_renaming_archiving_and_restoring_a_chat_wake_the_chat_lists() -> None:
    agent_id, connection_id = uuid4(), uuid4()
    context = cast(CurrentUserContext, SimpleNamespace(user=SimpleNamespace(id=uuid4())))
    signals = Mock()
    signals.publish.side_effect = [None, None, RedisError("down")]
    service = _service(agent_id, connection_id, signals)
    repository = cast(Mock, service.web_chat_repository)
    repository.list_threads.return_value = []
    repository.list_thread_metadata.return_value = {}

    service.rename_thread(agent_id, "a", "Renamed", context)
    service.delete_thread(agent_id, "a", context)
    service.restore_thread(agent_id, "a", context)

    assert (
        signals.publish.call_args_list
        == [call(agent_id, CommunicationSignal(type=CommunicationSignalType.THREADS_CHANGED))] * 3
    )
    cast(Mock, service.titles).request.assert_called_once_with(
        connection_id=connection_id, channel_id=str(context.user.id), thread_id="a"
    )


def _sent(status: CommunicationDeliveryStatus = CommunicationDeliveryStatus.PROCESSING) -> WebChatMessageRead:
    return _message("question").model_copy(update={"delivery_status": status})


def _reply(approval: ApprovalRequest | None = None) -> WebChatMessageRead:
    return _message("answer").model_copy(update={"direction": MessageDirection.OUTBOUND, "approval": approval})


def _await_turn(
    turns: list[tuple[WebChatMessageRead, list[WebChatMessageRead]]],
    *,
    timeout_seconds: float = 5,
) -> tuple[WebChatTurnRead, Mock]:
    """Follow a turn whose stored state is each of `turns` in order: one at the start, then one per wakeup."""
    agent_id = uuid4()
    context = cast(CurrentUserContext, SimpleNamespace(user=SimpleNamespace(id=uuid4())))
    wakeup = [CommunicationSignal(type=CommunicationSignalType.MESSAGE_CHANGED, delivery_id=uuid4())]
    wakeups = iter([("11-0", wakeup)] * (len(turns) - 1))

    async def wait(*_args, **_kwargs):
        for woken in wakeups:
            return woken
        await asyncio.sleep(60)
        return "11-0", []

    signals = Mock()
    signals.latest_cursor_async = AsyncMock(return_value="10-0")
    signals.wait_async = AsyncMock(side_effect=wait)
    service = _service(agent_id, uuid4(), signals)
    sent = SentWebChatMessage(message=turns[0][0], delivery_id=uuid4())
    with patch.object(service, "_read_turn", side_effect=turns):
        turn = asyncio.run(service.await_reply(agent_id, context, "chat-1", sent, timeout_seconds))
    return turn, signals.wait_async


def test_await_reply_completes_when_the_turn_succeeds() -> None:
    sent, reply = _sent(), _reply()

    turn, _ = _await_turn(
        [(sent, []), (sent.model_copy(update={"delivery_status": CommunicationDeliveryStatus.SUCCEEDED}), [reply])]
    )

    assert turn.status == WebChatTurnStatus.COMPLETED
    assert turn.chat_id == "chat-1"
    assert [message.id for message in turn.replies] == [reply.id]


def test_await_reply_returns_a_turn_that_finished_before_the_wait_began() -> None:
    reply = _reply()

    turn, wait = _await_turn([(_sent(CommunicationDeliveryStatus.SUCCEEDED), [reply])])

    assert turn.status == WebChatTurnStatus.COMPLETED
    assert [message.id for message in turn.replies] == [reply.id]
    wait.assert_not_called()


def test_await_reply_returns_when_the_agent_asks_for_approval() -> None:
    approval = ApprovalRequest(approval_id="run_1:1", command="rm -rf build", choices=["once", "deny"])
    sent = _sent()

    turn, _ = _await_turn([(sent, []), (sent, [_reply(approval)])])

    assert turn.status == WebChatTurnStatus.AWAITING_APPROVAL


def test_await_reply_reports_a_failed_turn() -> None:
    sent = _sent()

    turn, _ = _await_turn(
        [(sent, []), (sent.model_copy(update={"delivery_status": CommunicationDeliveryStatus.DEAD_LETTERED}), [])]
    )

    assert turn.status == WebChatTurnStatus.FAILED


def test_await_reply_reports_a_cancelled_turn() -> None:
    sent = _sent()

    turn, _ = _await_turn(
        [(sent, []), (sent.model_copy(update={"delivery_status": CommunicationDeliveryStatus.CANCELLED}), [])]
    )

    assert turn.status == WebChatTurnStatus.CANCELLED


def test_await_reply_stays_pending_at_the_timeout_with_the_replies_so_far() -> None:
    sent, reply = _sent(), _reply()

    turn, _ = _await_turn([(sent, []), (sent, [reply])], timeout_seconds=0.2)

    assert turn.status == WebChatTurnStatus.PENDING
    assert [message.id for message in turn.replies] == [reply.id]


def test_a_turn_is_read_as_its_message_and_the_replies_to_its_delivery() -> None:
    connection_id, delivery_id, reply_delivery_id = uuid4(), uuid4(), uuid4()
    service = _service(uuid4(), connection_id, Mock())
    sent, reply = _sent(), _reply()
    cast(Mock, service.web_chat_repository).reply_delivery_ids.return_value = [reply_delivery_id]
    stored = {delivery_id: sent, reply_delivery_id: reply}

    with patch.object(service, "_message_for_delivery", side_effect=lambda **kwargs: stored[kwargs["delivery_id"]]):
        message, replies = service._read_turn(
            delivery_id=delivery_id, connection_id=connection_id, channel_id="user", thread_id="chat-1"
        )

    assert message == sent
    assert replies == [reply]
    cast(Mock, service.web_chat_repository).reply_delivery_ids.assert_called_once_with(
        source_delivery_id=delivery_id, connection_id=connection_id
    )


def test_an_idle_message_stream_answers_before_its_first_wakeup_wait_ends() -> None:
    # The composed API's GZip middleware holds the response headers until the
    # first body chunk, so a chat with nothing to replay must not wait for the
    # first keep-alive (15 s) before the browser sees the stream open.
    agent_id = uuid4()
    context = cast(CurrentUserContext, SimpleNamespace(user=SimpleNamespace(id=uuid4())))

    async def never_wakes(*_: object, **__: object) -> tuple[str, list[CommunicationSignal]]:
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    signals = Mock()
    signals.latest_cursor_async = AsyncMock(return_value="10-0")
    signals.wait_async = never_wakes
    service = _service(agent_id, uuid4(), signals)
    app = create_app()
    app.add_api_route(
        "/probe-web-chat-stream",
        lambda: StreamingResponse(
            service.stream_updates(agent_id, context, "thread-1"), media_type="text/event-stream"
        ),
    )
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/probe-web-chat-stream",
        "raw_path": b"/probe-web-chat-stream",
        "root_path": "",
        "query_string": b"",
        "headers": [(b"host", b"test"), (b"accept-encoding", b"gzip")],
        "client": ("test", 1),
        "server": ("test", 80),
    }

    async def first_messages() -> list[Message]:
        sent: list[Message] = []
        body_started = asyncio.Event()

        async def receive() -> Message:
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

        async def send(message: Message) -> None:
            sent.append(message)
            if message["type"] == "http.response.body":
                body_started.set()

        with patch.object(service, "_list_messages_for_connection", return_value=[]):
            request = asyncio.create_task(app(scope, receive, send))
            try:
                await asyncio.wait_for(body_started.wait(), timeout=2)
            finally:
                request.cancel()
                with suppress(asyncio.CancelledError):
                    await request
        return sent

    sent = asyncio.run(first_messages())

    assert [message["type"] for message in sent[:2]] == ["http.response.start", "http.response.body"]
    assert sent[0]["status"] == 200
    assert sent[1]["body"].startswith(b":")
