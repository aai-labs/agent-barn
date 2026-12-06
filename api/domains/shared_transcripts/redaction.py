"""Email addresses and well-known secrets in shared messages.

A Shared Transcript is public, so text that would let a reader write to someone or use
someone's account is replaced before it is copied: an email address becomes "[email]",
a credential "[secret]". Both are replaced inside code too, where a log line or a config
file is as public as prose.

Only formats that identify themselves are secrets here: a provider's key prefix (``sk-``,
``ghp_``, ``xoxb-``, ``AKIA``…), a JWT, a PEM private key, an ``Authorization: Bearer``
value and the password in a URL. Anything else (a password in prose, a random-looking
string) can't be told from ordinary text, so the share dialog warns the sharer to leave
such messages out.
"""

import re

EMAIL = "[email]"
SECRET = "[secret]"

# Not preceded by a word character or one that continues a token, so ``key=sk-…`` and
# ``"sk-…"`` are found but ``task-…`` is not.
_START = r"(?<![\w-])"

_SECRETS = [
    re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|$)"
    ),
    # Anthropic, OpenAI and similar: sk-ant-…, sk-proj-…, sk-…
    re.compile(_START + r"sk-[A-Za-z0-9_-]{20,}"),
    # Stripe secret and restricted keys.
    re.compile(_START + r"[rs]k_(?:live|test)_[A-Za-z0-9]{16,}"),
    # GitHub tokens, GitLab, npm, Hugging Face, this platform's own API keys and gateway tokens.
    re.compile(_START + r"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})"),
    re.compile(_START + r"glpat-[A-Za-z0-9_-]{20,}"),
    re.compile(_START + r"npm_[A-Za-z0-9]{30,}"),
    re.compile(_START + r"hf_[A-Za-z0-9]{30,}"),
    re.compile(_START + r"(?:abk|agt)_[A-Za-z0-9_-]{30,}"),
    # Slack tokens and incoming webhooks.
    re.compile(_START + r"xox[abprse]-[A-Za-z0-9-]{10,}"),
    re.compile(r"https://hooks\.slack\.com/services/[A-Za-z0-9/_-]+", re.IGNORECASE),
    # AWS access key ids and Google API keys.
    re.compile(r"(?<![A-Z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])"),
    re.compile(_START + r"AIza[A-Za-z0-9_-]{35}"),
    # A JWT: three base64url parts, the first two JSON objects.
    re.compile(_START + r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
]

# The value after "Bearer", whatever issued it.
_BEARER = re.compile(r"(\bBearer\s+)[A-Za-z0-9._~+/-]{16,}=*", re.IGNORECASE)
# The password in ``scheme://user:password@host``, the user possibly empty (``redis://:pw@``)
# and the password possibly holding ``@``: it runs to the last ``@`` before the path.
# A scheme starts a token and is short, so a long run of ``-`` or ``.`` costs linear time.
_URL_PASSWORD = re.compile(r"((?<![\w+.-])[a-z][a-z0-9+.-]{0,30}://[^\s:/@]*:)[^\s/?#]*(@)", re.IGNORECASE)

# Letters in any script. An address may sit inside ``_…_`` (italics), so ``_`` ends one.
_EMAIL = re.compile(r"(?<![\w.%+-])[\w.%+-]+@(?:[^\W_](?:[\w-]*[^\W_])?\.)+[^\W\d_]{2,}(?![^\W_]|-)")


def redact(text: str) -> str:
    """``text`` with every email address and well-known secret replaced."""
    for pattern in _SECRETS:
        text = pattern.sub(SECRET, text)
    text = _BEARER.sub(rf"\1{SECRET}", text)
    text = _URL_PASSWORD.sub(rf"\1{SECRET}\2", text)
    return _EMAIL.sub(EMAIL, text)
