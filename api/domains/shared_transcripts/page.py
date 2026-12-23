"""The public Share Link page as the API sends it.

A web app served as static files can't answer a link with its own status, or with a
card naming the share for the apps that preview links (they run no script). The API can
send this short page instead: the status, the card, and what it read, for a script of
the web app (served at `ENTRY_SCRIPT`) to draw. Message text is only ever data here.
The Next page at `/s/{token}` does not use it; the static web app that replaces Next will.
"""

import json
import re
import secrets
from html import escape
from typing import Literal

from api.domains.shared_transcripts.models import PublicSharedTranscript

Unavailable = Literal["not-found", "busy", "down"]

# Built by the web app under this fixed name, since the API can't know a hashed one.
ENTRY_SCRIPT = "/share/entry.js"
CARD_IMAGE = "/share-card.png"

_UNAVAILABLE_TITLES: dict[Unavailable, str] = {"not-found": "Not found", "busy": "Busy", "down": "Unavailable"}
_HOST = re.compile(r"[A-Za-z0-9.\-]+(:\d+)?|\[[0-9A-Fa-f:.]+\](:\d+)?")
# Characters that could end the data block or a script line early.
_JSON_ESCAPES = {"<": "\\u003c", ">": "\\u003e", "&": "\\u0026", "\u2028": "\\u2028", "\u2029": "\\u2029"}


def new_nonce() -> str:
    return secrets.token_urlsafe(16)


def page_headers(nonce: str) -> dict[str, str]:
    """Message text is written outside the Organization and shows on the dashboard's own
    origin: only the app's own files load, nothing is fetched, framed or submitted, and
    the token is never sent to a site a link points to."""
    policy = (
        "default-src 'none'; script-src 'self'; "
        f"style-src 'self' 'nonce-{nonce}'; "
        "img-src 'self' data:; font-src 'self'; connect-src 'none'; manifest-src 'self'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'; object-src 'none'"
    )
    return {
        "Content-Security-Policy": policy,
        "X-Frame-Options": "DENY",
        "X-Robots-Tag": "noindex, nofollow",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
    }


def request_origin(forwarded_proto: str | None, forwarded_host: str | None, host: str | None) -> str:
    """The origin the reader used, for the card image's absolute URL. Responses are never
    stored, so a forged Host only reaches the client that sent it."""
    name = (forwarded_host or host or "localhost").split(",")[0].strip()
    protocol = (forwarded_proto or "http").split(",")[0].strip()
    if _HOST.fullmatch(name) is None:
        name = "localhost"
    return f"{'https' if protocol == 'https' else 'http'}://{name}"


def share_page(result: PublicSharedTranscript | Unavailable, *, nonce: str, origin: str) -> str:
    if isinstance(result, PublicSharedTranscript):
        title = f"{result.title} · Agent Barn"
        card = _card(result, origin)
        data: dict = {"kind": "found", "transcript": result.model_dump(mode="json")}
    else:
        title = f"{_UNAVAILABLE_TITLES[result]} · Agent Barn"
        card = ""
        data = {"kind": result}
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="color-scheme" content="light dark">'
        f"<title>{escape(title)}</title>"
        '<meta name="robots" content="noindex, nofollow, nocache">'
        '<meta name="referrer" content="no-referrer">'
        '<link rel="icon" href="/favicon.ico" sizes="any">'
        '<link rel="icon" href="/icon.svg" type="image/svg+xml">'
        f"{card}</head><body>"
        '<div id="root"></div>'
        "<noscript>This page needs JavaScript to show the chat.</noscript>"
        f'<script type="application/json" id="share-data" nonce="{escape(nonce)}">{_json(data)}</script>'
        f'<script type="module" src="{ENTRY_SCRIPT}"></script>'
        "</body></html>"
    )


def _card(transcript: PublicSharedTranscript, origin: str) -> str:
    """What link previews show: the title and the Agent's name, never message text."""
    description = f"A conversation with {transcript.agent_name}, shared from Agent Barn."
    image = f"{origin}{CARD_IMAGE}"
    tags = [
        ("name", "description", description),
        ("property", "og:title", transcript.title),
        ("property", "og:description", description),
        ("property", "og:site_name", "Agent Barn"),
        ("property", "og:type", "article"),
        ("property", "og:image", image),
        ("property", "og:image:width", "1200"),
        ("property", "og:image:height", "630"),
        ("property", "og:image:alt", "A conversation shared from Agent Barn"),
        ("name", "twitter:card", "summary_large_image"),
        ("name", "twitter:title", transcript.title),
        ("name", "twitter:description", description),
        ("name", "twitter:image", image),
    ]
    return "".join(f'<meta {kind}="{key}" content="{escape(value)}">' for kind, key, value in tags)


def _json(data: dict) -> str:
    text = json.dumps(data, ensure_ascii=False)
    return "".join(_JSON_ESCAPES.get(character, character) for character in text)
