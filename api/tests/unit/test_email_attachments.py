import base64
import threading
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from api.core.config import Config
from api.domains.communications import email_attachments
from api.domains.communications.email_attachments import (
    NOT_IN_TIME,
    OVER_BUDGET,
    EmailAttachmentStore,
    _decode,
    _filename,
    _media_type,
)


def _file(filename: str, content: bytes = b"%PDF") -> dict[str, str]:
    return {
        "filename": filename,
        "content_type": "application/pdf",
        "content": base64.b64encode(content).decode("ascii"),
    }


def _store(*, endpoint: str = "http://garage.test", daily_bytes: int = 1000, used_bytes: int = 0):
    """A store over storage that keeps every file; also returns the Artifact service and bucket journal."""
    artifacts = Mock()
    artifacts.create.side_effect = lambda agent_id, scope, payload: SimpleNamespace(id=uuid4(), payload=payload)
    artifacts.publish.side_effect = lambda artifact_id, agent_id, scope, content: SimpleNamespace(
        id=artifact_id, content_type="application/pdf", filename=f"{len(content)}-bytes.pdf", size=len(content)
    )
    buckets = Mock()
    buckets.status.return_value = SimpleNamespace(state="READY")
    deliveries = Mock()
    deliveries.inbound_attachment_bytes_since.return_value = used_bytes
    store = EmailAttachmentStore(
        artifacts=artifacts,
        buckets=buckets,
        provisioner=Mock(),
        deliveries=deliveries,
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


def _stored(store: EmailAttachmentStore, files: list[dict[str, str]]):
    return store.store(uuid4(), uuid4(), uuid4(), files)


def test_files_not_stored_before_the_deadline_are_refused_and_the_rest_are_not_started(monkeypatch) -> None:
    store, artifacts, _ = _store()
    monkeypatch.setattr(email_attachments, "STORE_DEADLINE_SECONDS", 0.2)
    storage_answers = threading.Event()
    publish = artifacts.publish.side_effect
    artifacts.publish.side_effect = lambda *args: storage_answers.wait(10) and publish(*args)

    try:
        files = _stored(store, [_file("slow.pdf"), _file("next.pdf")])
    finally:
        storage_answers.set()

    assert files.stored == []
    assert files.refused == [f"slow.pdf: {NOT_IN_TIME}", f"next.pdf: {NOT_IN_TIME}"]
    assert artifacts.create.call_count == 1


def test_only_the_first_ten_files_of_an_email_are_kept() -> None:
    store, artifacts, _ = _store()

    files = _stored(store, [_file(f"{number}.pdf") for number in range(1, 12)])

    assert len(files.stored) == 10
    assert files.refused == ["11.pdf: only the first 10 files of an email are kept"]
    assert artifacts.create.call_count == 10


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


def test_a_file_over_the_artifact_limit_is_refused_with_the_limit() -> None:
    store, artifacts, _ = _store()
    artifacts.create.side_effect = HTTPException(413, "Artifact exceeds the configured file limit")

    files = _stored(store, [_file("huge.pdf")])

    assert files.refused == ["huge.pdf: it is larger than the 25 MB a single file may be"]


def test_files_past_the_connections_daily_budget_are_refused_while_smaller_ones_still_fit() -> None:
    store, _, _ = _store(daily_bytes=1000, used_bytes=900)

    files = _stored(store, [_file("a.pdf", b"x" * 60), _file("b.pdf", b"x" * 60), _file("c.pdf", b"x" * 40)])

    assert [file.size_bytes for file in files.stored] == [60, 40]
    assert files.refused == [f"b.pdf: {OVER_BUDGET}"]


def test_without_artifact_storage_files_are_refused_and_no_bucket_is_reserved() -> None:
    store, artifacts, buckets = _store(endpoint="")
    buckets.status.return_value = None

    files = _stored(store, [_file("a.pdf")])

    assert files.refused == ["a.pdf: this agent cannot receive files"]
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
