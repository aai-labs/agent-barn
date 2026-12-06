import time

import pytest
from hamcrest import assert_that, equal_to

from api.domains.shared_transcripts.redaction import redact

# Built from parts so no secret scanner mistakes the fixtures for real keys.
_BODY = "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Write to jane.doe+ops@example.co.uk today", "Write to [email] today"),
        ("`git config user.email bob@corp.io`", "`git config user.email [email]`"),
        ("<jane@example.com>, (sam_o@sub.example.org).", "<[email]>, ([email])."),
        # Inside italics, run into other text, or not in ASCII.
        ("_john@example.com_ and john@example.com_backup", "[email]_ and [email]_backup"),
        ("jöhn@münchen.de", "[email]"),
        # Not addresses: a mention, a decorator, a version pin.
        ("@someone and @property and pkg@1.2.3", "@someone and @property and pkg@1.2.3"),
    ],
)
def test_email_addresses_become_a_placeholder(text: str, expected: str) -> None:
    assert_that(redact(text), equal_to(expected))


@pytest.mark.parametrize(
    "secret",
    [
        "sk-ant-api03-" + _BODY,
        "sk-proj-" + _BODY,
        "sk_" + "live_" + _BODY,
        "ghp_" + _BODY,
        "github_pat_" + _BODY,
        "glpat-" + _BODY[:24],
        "npm_" + _BODY,
        "hf_" + _BODY,
        "abk_" + _BODY,
        "agt_" + _BODY,
        "xoxb-" + "1234567890-" + _BODY,
        "https://hooks.slack.com/services/T000/B000/" + _BODY,
        "AKIA" + "IOSFODNN7EXAMPLE",
        "AIza" + _BODY[:35],
        "eyJ" + "hbGciOiJIUzI1NiJ9" + ".eyJ" + "zdWIiOiIxMjM0NTY3ODkwIn0" + "." + _BODY,
    ],
)
def test_well_known_secrets_become_a_placeholder(secret: str) -> None:
    assert_that(redact(f"key={secret} and `{secret}`"), equal_to("key=[secret] and `[secret]`"))


def test_a_private_key_block_is_replaced_whole() -> None:
    text = f"```\n-----BEGIN RSA PRIVATE KEY-----\n{_BODY}\n{_BODY}\n-----END RSA PRIVATE KEY-----\n```"

    assert_that(redact(text), equal_to("```\n[secret]\n```"))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("redis://:" + _BODY[:12] + "@cache:6379", "redis://:[secret]@cache:6379"),
        ("postgres://app:p@ss" + _BODY[:6] + "@db/app", "postgres://app:[secret]@db/app"),
    ],
)
def test_a_url_password_is_replaced_with_no_user_or_with_an_at_sign(text: str, expected: str) -> None:
    assert_that(redact(text), equal_to(expected))


@pytest.mark.parametrize(
    "text",
    ["a-" * 50_000, "0f3a-" * 20_000, "word... " * 15_000, (_BODY + "-_") * 5_000],
)
def test_long_text_is_redacted_in_linear_time(text: str) -> None:
    started = time.perf_counter()
    redact(text)
    assert_that(time.perf_counter() - started < 0.5, equal_to(True))


def test_a_bearer_value_and_a_url_password_keep_their_context() -> None:
    text = f"Authorization: Bearer {_BODY}\npostgres://admin:{_BODY[:12]}@db.example.com:5432/app"

    assert_that(
        redact(text),
        equal_to("Authorization: Bearer [secret]\npostgres://admin:[secret]@db.example.com:5432/app"),
    )


@pytest.mark.parametrize(
    "text",
    [
        "Run task-runner and ask-sk-question",
        "The bearer of bad news",
        "https://example.com/path?q=1",
        "Commit 3f1c7a2d940b and uuid 6d3a9e4c-2f71-4a1b-9c3d-0e1f2a3b4c5d",
    ],
)
def test_ordinary_text_is_left_alone(text: str) -> None:
    assert_that(redact(text), equal_to(text))
