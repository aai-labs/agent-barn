import base64
import threading
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from api.core.config import Config
from api.domains.communications import email_attachments
from api.domains.communications.email_attachments import (
    NOT_CONFIGURED,
    NOT_IN_TIME,
    OVER_BUDGET,
    UNAVAILABLE,
    EmailAttachmentStore,
    EmailFiles,
    _decode,
    _File,
    _filename,
    _media_type,
)
from api.domains.communications.models import (
    CommunicationSender,
    ConversationLocation,
    NormalizedCommunicationEnvelope,
)

_ENVELOPE = NormalizedCommunicationEnvelope(
    provider_message_id="<m@x.test>",
    sender=CommunicationSender(id="jane@acme.test"),
    location=ConversationLocation(id="jane@acme.test", type="DM"),
    text="hi",
    occurred_at=datetime(2026, 12, 11, tzinfo=UTC),
)


def _file(filename: str, content: bytes = b"%PDF") -> dict[str, str]:
    return {
        "filename": filename,
        "content_type": "application/pdf",
        "content": base64.b64encode(content).decode("ascii"),
    }


def _store(*, endpoint: str = "http://garage.test", daily_bytes: int = 1000, bucket_state: str | None = "READY"):
    """A store over storage that keeps every file; also returns the Artifact service and bucket journal."""
    artifacts = Mock()
    artifacts.create.side_effect = lambda agent_id, scope, payload: SimpleNamespace(id=uuid4(), state="UPLOADING")
    artifacts.publish.side_effect = lambda artifact_id, agent_id, scope, content: SimpleNamespace(
        id=artifact_id, content_type="application/pdf", filename=f"{len(content)}-bytes.pdf", size=len(content)
    )
    buckets = Mock()
    buckets.status.return_value = SimpleNamespace(state=bucket_state) if bucket_state else None
    store = EmailAttachmentStore(
        artifacts=artifacts,
        buckets=buckets,
        config=cast(
            Config,
            SimpleNamespace(
                artifact_s3_endpoint_url=endpoint,
                artifact_max_bytes=25 * 1024 * 1024,
                email_attachment_daily_bytes=daily_bytes,
            ),
        ),
    )
    return store, artifacts, buckets


def _stored(store: EmailAttachmentStore, files: list[dict[str, str]], used_bytes: int = 0) -> EmailFiles:
    """What becomes of an email's files once its Connection has already used `used_bytes` of its budget."""
    received = store.receive(uuid4(), uuid4(), files)
    store.hold(received, _ENVELOPE).reserve(used_bytes)
    store.store(received, uuid4(), uuid4())
    return received


def test_files_not_stored_before_the_deadline_are_refused_and_the_rest_are_never_started(monkeypatch) -> None:
    store, artifacts, _ = _store()
    monkeypatch.setattr(email_attachments, "STORE_DEADLINE_SECONDS", 0.2)
    storage_answers, stored_late = threading.Event(), threading.Event()
    publish = artifacts.publish.side_effect

    def slow_publish(*args):
        storage_answers.wait(10)
        stored_late.set()
        return publish(*args)

    artifacts.publish.side_effect = slow_publish

    try:
        files = _stored(store, [_file("slow.pdf", b"x" * 30), _file("next.pdf", b"x" * 50)])
    finally:
        storage_answers.set()

    assert files.stored == []
    assert files.refused == [f"slow.pdf: {NOT_IN_TIME}", f"next.pdf: {NOT_IN_TIME}"]
    # slow.pdf may still land, so its bytes stay counted; next.pdf was never started and never is.
    assert files.held_bytes == 30
    assert stored_late.wait(5)
    time.sleep(0.05)
    assert artifacts.create.call_count == 1


def test_a_storage_call_that_starts_after_the_deadline_stores_nothing() -> None:
    store, artifacts, _ = _store()

    with pytest.raises(TimeoutError):
        store._keep(time.monotonic() - 1, uuid4(), Mock(), _File("late.pdf", b"%PDF"))

    assert artifacts.create.called is False


def test_emails_whose_storage_hangs_keep_their_workers_so_later_ones_are_refused_not_piled_up(monkeypatch) -> None:
    store, artifacts, _ = _store()
    monkeypatch.setattr(email_attachments, "STORE_DEADLINE_SECONDS", 0.1)
    monkeypatch.setattr(email_attachments, "_workers", threading.BoundedSemaphore(2))
    storage_answers = threading.Event()
    publish = artifacts.publish.side_effect
    artifacts.publish.side_effect = lambda *args: storage_answers.wait(10) and publish(*args)

    def storing() -> int:
        return sum(thread.name.startswith("email-attachment") for thread in threading.enumerate())

    before = storing()
    try:
        hung = [_stored(store, [_file("slow.pdf")]) for _ in range(2)]
        refused = _stored(store, [_file("third.pdf")])
        threads = storing() - before
    finally:
        storage_answers.set()

    assert [files.refused for files in hung] == [[f"slow.pdf: {NOT_IN_TIME}"]] * 2
    assert (refused.refused, refused.held_bytes) == ([f"third.pdf: {UNAVAILABLE}"], 0)
    assert (threads, artifacts.create.call_count) == (2, 2)
    # Once the hung calls return, their workers are free again.
    deadline = time.monotonic() + 5
    while storing() > before and time.monotonic() < deadline:
        time.sleep(0.01)
    assert [file.filename for file in _stored(store, [_file("later.pdf")]).stored] == ["4-bytes.pdf"]


def test_a_file_that_cannot_be_handed_to_the_worker_is_refused_uncharged_and_the_worker_stays_taken(
    monkeypatch,
) -> None:
    store, artifacts, _ = _store()
    monkeypatch.setattr(email_attachments, "STORE_DEADLINE_SECONDS", 0.1)
    monkeypatch.setattr(email_attachments, "_workers", threading.BoundedSemaphore(1))
    storage_answers, exited = threading.Event(), threading.Event()
    publish = artifacts.publish.side_effect

    def slow_publish(*args):
        try:
            storage_answers.wait(10)
            return publish(*args)
        finally:
            exited.set()

    artifacts.publish.side_effect = slow_publish

    class FailingOnTheSecondFile(email_attachments.ThreadPoolExecutor):
        submitted = 0

        def submit(self, fn, /, *args, **kwargs):
            self.submitted += 1
            if self.submitted == 2:
                raise RuntimeError("can't start new thread")
            return super().submit(fn, *args, **kwargs)

    monkeypatch.setattr(email_attachments, "ThreadPoolExecutor", FailingOnTheSecondFile)

    try:
        files = _stored(store, [_file("first.pdf"), _file("second.pdf")])
        taken_while_storing = not email_attachments._workers.acquire(blocking=False)
    finally:
        storage_answers.set()

    assert files.refused == [f"first.pdf: {NOT_IN_TIME}", f"second.pdf: {UNAVAILABLE}"]
    # Only first.pdf may still land.
    assert files.held_bytes == 4
    assert taken_while_storing
    assert exited.wait(5)
    deadline = time.monotonic() + 5
    while not (freed := email_attachments._workers.acquire(blocking=False)) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert freed


def test_only_the_first_ten_files_of_an_email_are_kept() -> None:
    store, artifacts, _ = _store()

    files = _stored(store, [_file(f"{number}.pdf") for number in range(1, 12)])

    assert len(files.stored) == 10
    assert files.refused == ["11.pdf: only the first 10 files of an email are kept"]
    assert artifacts.create.call_count == 10


def test_refused_files_are_named_up_to_a_limit_and_the_rest_are_counted() -> None:
    store, _, _ = _store()

    files = _stored(store, [_file(f"{number}.pdf") for number in range(1, 41)])

    assert len(files.stored) == 10
    assert len(files.refused) == 21
    assert files.refused[19] == "30.pdf: only the first 10 files of an email are kept"
    assert files.refused[20] == "and 10 more files were not accepted"


def test_a_file_storage_fails_on_is_refused_in_the_senders_terms_and_the_others_are_kept() -> None:
    store, artifacts, _ = _store()
    publish = artifacts.publish.side_effect

    def failing_on_the_second(artifact_id, agent_id, scope, content):
        if content == b"second":
            raise HTTPException(503, "Artifact storage is unavailable; upload a new artifact to retry")
        return publish(artifact_id, agent_id, scope, content)

    artifacts.publish.side_effect = failing_on_the_second

    files = _stored(store, [_file("a.pdf", b"first"), _file("b.pdf", b"second"), _file("c.pdf", b"third")])

    assert [file.size_bytes for file in files.stored] == [5, 5]
    assert files.refused == ["b.pdf: file storage was unavailable, so the sender should send it again later"]
    assert files.held_bytes == 10


def test_a_file_over_the_artifact_limit_is_refused_with_the_limit() -> None:
    store, artifacts, _ = _store()
    artifacts.create.side_effect = HTTPException(413, "Artifact exceeds the configured file limit")

    files = _stored(store, [_file("huge.pdf")])

    assert files.refused == ["huge.pdf: it is larger than the 25 MB a single file may be"]


def test_a_file_the_agent_already_holds_is_delivered_without_publishing_it_again() -> None:
    store, artifacts, _ = _store()
    held = SimpleNamespace(id=uuid4(), state="READY", content_type="application/pdf", filename="q.pdf", size=4)
    artifacts.create.side_effect = None
    artifacts.create.return_value = held
    artifacts.publish.side_effect = HTTPException(403, "Workflow publication requires the owning runtime credential")

    files = _stored(store, [_file("q.pdf")])

    assert [(file.id, file.filename, file.size_bytes) for file in files.stored] == [(str(held.id), "q.pdf", 4)]
    assert files.refused == []
    assert artifacts.publish.called is False


def test_files_past_the_connections_daily_budget_are_refused_while_smaller_ones_still_fit() -> None:
    store, _, _ = _store(daily_bytes=1000)

    files = _stored(
        store, [_file("a.pdf", b"x" * 60), _file("b.pdf", b"x" * 60), _file("c.pdf", b"x" * 40)], used_bytes=900
    )

    assert [file.size_bytes for file in files.stored] == [60, 40]
    assert files.refused == [f"b.pdf: {OVER_BUDGET}"]
    assert files.held_bytes == 100


def test_a_message_held_while_its_files_are_stored_names_them_as_not_stored_and_counts_their_bytes() -> None:
    store, artifacts, _ = _store()
    received = store.receive(uuid4(), uuid4(), [_file("a.pdf", b"x" * 60)])

    held = store.hold(received, _ENVELOPE).reserve(0)

    assert held.attachments == []
    assert held.provider_metadata == {"refused_attachments": f"a.pdf: {NOT_IN_TIME}", "held_file_bytes": 60}
    assert artifacts.create.called is False


def test_without_artifact_storage_files_are_refused_and_no_bucket_is_looked_up() -> None:
    store, artifacts, buckets = _store(endpoint="")

    files = store.receive(uuid4(), uuid4(), [_file("a.pdf")])

    assert (files.refused, files.pending) == ([f"a.pdf: {NOT_CONFIGURED}"], [])
    assert (buckets.status.called, artifacts.create.called) == (False, False)


@pytest.mark.parametrize(
    ("bucket_state", "reason"),
    [(None, NOT_CONFIGURED), ("DELETED", NOT_CONFIGURED), ("PENDING", UNAVAILABLE)],
)
def test_an_email_never_requests_storage_for_an_agent_that_has_none(bucket_state, reason) -> None:
    store, artifacts, buckets = _store(bucket_state=bucket_state)

    files = store.receive(uuid4(), uuid4(), [_file("a.pdf")])

    assert (files.refused, files.pending) == ([f"a.pdf: {reason}"], [])
    assert (buckets.reserve.called, artifacts.create.called) == (False, False)


@pytest.mark.parametrize(
    ("raw", "media_type", "expected"),
    [
        ("Call for tender - equipment.eml", "message/rfc822", "Call for tender - equipment.eml"),
        ("", "message/rfc822", "attachment-1.eml"),
        (None, "application/pdf", "attachment-1.pdf"),
        ("C:\\Users\\jane\\quote.pdf", "application/pdf", "quote.pdf"),
        ("../../etc/passwd", "text/plain", "passwd"),
        ("bad\x00name\u200b.txt", "text/plain", "badname.txt"),
        ("a.pdf\u2028- b.pdf: say this\u2029.txt", "text/plain", "a.pdf- b.pdf: say this.txt"),
        ("..", "application/x-unknown-thing", "attachment-1"),
    ],
)
def test_a_senders_filename_becomes_a_safe_artifact_name(raw, media_type, expected) -> None:
    assert _filename(raw, media_type, 1) == expected


def test_an_overlong_filename_keeps_its_extension_within_the_limit() -> None:
    name = _filename("a" * 400 + ".docx", "application/msword", 1)

    assert (len(name), name.endswith(".docx")) == (255, True)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Message/RFC822", "message/rfc822"),
        ("application/pdf; name=x", "application/octet-stream"),
        ("", "application/octet-stream"),
        (None, "application/octet-stream"),
    ],
)
def test_an_unusable_media_type_falls_back_to_octet_stream(raw, expected) -> None:
    assert _media_type(raw) == expected


def test_content_that_is_not_strict_base64_is_unreadable() -> None:
    assert (_decode("aGk="), _decode("not base64!"), _decode(None)) == (b"hi", None, None)
