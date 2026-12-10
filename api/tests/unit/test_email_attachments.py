import base64
import threading
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from api.domains.communications import email_attachments
from api.domains.communications.email_attachments import (
    NOT_IN_TIME,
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


def _store() -> tuple[EmailAttachmentStore, Mock]:
    """A store over storage that keeps every file; the returned Mock is the Artifact service."""
    artifacts = Mock()
    artifacts.create.side_effect = lambda agent_id, scope, payload: SimpleNamespace(id=uuid4(), payload=payload)
    artifacts.publish.side_effect = lambda artifact_id, agent_id, scope, content: SimpleNamespace(
        id=artifact_id, content_type="application/pdf", filename="kept.pdf", size=len(content)
    )
    buckets = Mock()
    buckets.status.return_value = SimpleNamespace(state="READY")
    return EmailAttachmentStore(artifacts=artifacts, buckets=buckets, provisioner=Mock()), artifacts


def test_files_not_stored_before_the_deadline_are_refused_and_the_rest_are_not_started(monkeypatch) -> None:
    store, artifacts = _store()
    monkeypatch.setattr(email_attachments, "STORE_DEADLINE_SECONDS", 0.2)
    storage_answers = threading.Event()
    publish = artifacts.publish.side_effect
    artifacts.publish.side_effect = lambda *args: storage_answers.wait(10) and publish(*args)

    try:
        files = store.store(uuid4(), uuid4(), [_file("slow.pdf"), _file("next.pdf")])
    finally:
        storage_answers.set()

    assert files.stored == []
    assert files.refused == [f"slow.pdf: {NOT_IN_TIME}", f"next.pdf: {NOT_IN_TIME}"]
    assert artifacts.create.call_count == 1


@pytest.mark.parametrize(
    ("raw", "media_type", "expected"),
    [
        ("Call for tender - equipment.eml", "message/rfc822", "Call for tender - equipment.eml"),
        ("", "message/rfc822", "attachment-1.eml"),
        (None, "application/pdf", "attachment-1.pdf"),
        ("C:\\Users\\jane\\quote.pdf", "application/pdf", "quote.pdf"),
        ("../../etc/passwd", "text/plain", "passwd"),
        ("bad\x00name\u200b.txt", "text/plain", "badname.txt"),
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
