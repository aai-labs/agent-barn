import pytest

from api.domains.communications.email_attachments import _decode, _filename, _media_type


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
