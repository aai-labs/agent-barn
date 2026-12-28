import hashlib
import re
from datetime import UTC, datetime
from email.utils import parseaddr
from typing import Any, Protocol

from pydantic import Field

from api.domains.communications.models import (
    CommunicationPolicyDisposition,
    CommunicationSender,
    ConversationLocation,
    CredentialUniquenessScope,
    NormalizedCommunicationEnvelope,
    OutboundCommunicationEnvelope,
    PlatformCapability,
)
from api.domains.communications.plugins.base import (
    GatewayDeliveryPlugin,
    InboundAdmissionResult,
    PlatformCredentials,
    PlatformSettings,
    attached_files_section,
)
from api.infrastructure.email.client import EmailClient
from api.infrastructure.email.models import Email

IDENTITY_LENGTH_LIMIT = 512
ADDRESS_LIMIT = 254
# A reply copies at most this many of the people the sender addressed, well under
# Cloudflare's 50 recipients per message.
COPY_LIMIT = 20
# One bare ASCII address: no display name, list separator or whitespace, so an
# address from the sender's headers can never add a recipient or a header.
PLAIN_ADDRESS = re.compile(
    r"^[a-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
    r"@(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$"
)
# An allowlist entry in a form a sender can match: a full address, or a whole domain
# written as @acme.com. The domain is letters, digits and hyphens in dotted labels, in
# any script, so `@*.acme.com` is refused: an entry is compared whole and never as a
# pattern. Looser than PLAIN_ADDRESS, because an entry is never written to a header.
USABLE_SENDER_ENTRY = re.compile(r"^[^@\s]*@(?:[^\W_]|-)+(?:\.(?:[^\W_]|-)+)+$")
DISPLAY_NAME_LIMIT = 255
SUBJECT_LIMIT = 998
REFERENCES_HEADER_BYTE_LIMIT = 2048
MAX_REFERENCES = 100
MAX_BODY_CHARS = 100_000
COPIES_FRAMING = "Your reply is also sent to everyone under Cc."
INBOUND_FRAMING = (
    "You have received the email below and you are replying to it directly. "
    "Write your reply to the sender as your whole response — it is sent to them "
    "verbatim as the email reply, so do not describe the email or ask what to do with it. "
    "You cannot add or remove recipients: if asked to copy someone or leave someone off, tell the sender "
    "to change who they copy on their email."
)
UNATTENDED_LOCAL_PARTS = frozenset({"mailer-daemon", "postmaster", "no-reply", "noreply", "donotreply"})
BULK_PRECEDENCE = frozenset({"bulk", "list", "junk"})
QUOTED_HISTORY_PATTERNS = (
    re.compile(r"^>"),
    re.compile(r"^On\b.*\bwrote:\s*$"),
    re.compile(r"^-{2,}\s*Original Message\s*-{2,}\s*$", re.IGNORECASE),
    re.compile(r"^_{10,}\s*$"),
)
REPLY_PREFIX = re.compile(r"^re:\s", re.IGNORECASE)
REFUSED_ATTACHMENTS_METADATA_KEY = "refused_attachments"
REFUSED_FILES_HEADER = (
    "The sender also attached these files, which could not be kept, so you cannot open them. "
    "Tell the sender which ones and why:"
)


class EmailValidationConfig(Protocol):
    @property
    def is_agent_email_enabled(self) -> bool: ...


class EmailSettings(PlatformSettings):
    sender_policy: str = Field(
        default="allowlist",
        pattern="^(open|allowlist)$",
        title="Who may email this agent",
        description=(
            "Allowlist accepts only the senders below. Open accepts mail from anyone who knows the address; "
            "a reply also copies the people the sender put on To or Cc who could email this agent themselves: "
            "everyone with Open, only allowed senders with Allowlist."
        ),
    )
    allowed_senders: list[str] = Field(
        default_factory=list,
        title="Allowed senders",
        description=(
            "Full addresses such as jane@acme.com, or a whole domain written as @acme.com. Used when Who may "
            "email this agent is Allowlist."
        ),
    )


class EmailCredentials(PlatformCredentials):
    pass


class EmailPlatformPlugin(GatewayDeliveryPlugin):
    key = "email"
    display_name = "Email"
    setup_hint = (
        "Address\n"
        "• Agent Barn allocates this agent its own address when the connection is created and shows it below. "
        "Hand that address to the people who should be able to reach the agent.\n"
        "• The address is never published by Agent Barn, and it is not reused if this connection is retired.\n\n"
        "Who may email this agent\n"
        "• Allowed senders starts empty, so nothing is accepted until you add an address or a domain.\n"
        "• A domain entry such as @acme.com trusts that domain's own DMARC policy. Mail failing DMARC is "
        "rejected before it reaches Agent Barn, but a domain with a weak policy is easier to spoof, so prefer "
        "full addresses where it matters.\n\n"
        "What the agent can do\n"
        "• The agent can only reply to someone who wrote to it first. It cannot start a conversation or add "
        "another recipient. Its reply also copies the people the sender put on To or Cc who could email it "
        "themselves: everyone with Open, only allowed senders with Allowlist. A forwarded email's own "
        "recipients are never copied.\n"
        "• Files attached to an email reach the agent, up to 10 per email, counting images shown in its body. A whole email may be 25 MB, which "
        "leaves about 18 MB for its files. Replies are plain text and carry no attachments."
    )
    capabilities = frozenset(
        {
            PlatformCapability.WEBHOOK_INGRESS,
            PlatformCapability.MANAGED_ADDRESS,
            PlatformCapability.THREADS,
            PlatformCapability.ATTACHMENTS,
        }
    )
    settings_model = EmailSettings
    credentials_model = EmailCredentials
    credential_uniqueness_scope = CredentialUniquenessScope.NONE
    supports_progress_updates = False

    def admits_only_chosen_people(self, raw_settings: dict[str, Any]) -> bool:
        settings = EmailSettings.model_validate(raw_settings)
        return settings.sender_policy == "allowlist"

    def __init__(self, config: EmailValidationConfig, client: EmailClient) -> None:
        self._config = config
        self._client = client

    def validate_external(self, settings: PlatformSettings, credentials: PlatformCredentials) -> str | None:
        del settings, credentials
        if not self._config.is_agent_email_enabled:
            raise ValueError(
                "Email is not configured for this environment. AGENT_EMAIL_DOMAIN and EMAIL_INBOUND_SECRET "
                "must be set alongside the Cloudflare sending credentials."
            )
        return None

    def validate_submitted_settings(self, settings: PlatformSettings) -> None:
        assert isinstance(settings, EmailSettings)
        for raw_entry in settings.allowed_senders:
            entry = raw_entry.strip()
            if entry and (len(entry) > ADDRESS_LIMIT or not USABLE_SENDER_ENTRY.fullmatch(entry)):
                raise ValueError(
                    f'Allowed senders: "{entry[:ADDRESS_LIMIT]}" is not a full address such as jane@acme.com '
                    "or a whole domain written as @acme.com. A domain entry covers that domain only, "
                    "not its subdomains."
                )

    def normalize_inbound(
        self,
        settings: PlatformSettings,
        payload: dict[str, Any],
    ) -> InboundAdmissionResult:
        assert isinstance(settings, EmailSettings)
        sender = _address(payload.get("from"))
        recipient = _address(payload.get("to"))
        message_id = str(payload.get("message_id") or "").strip()
        if not sender or not recipient or not message_id:
            return InboundAdmissionResult(CommunicationPolicyDisposition.MALFORMED_PAYLOAD)
        if len(sender) > ADDRESS_LIMIT or len(recipient) > ADDRESS_LIMIT:
            return InboundAdmissionResult(CommunicationPolicyDisposition.MALFORMED_PAYLOAD)
        # Autoresponders, bulk senders and unattended mailboxes are machine traffic,
        # so they carry the same disposition as a provider's own bot echo.
        if _is_unattended(payload, sender):
            return InboundAdmissionResult(CommunicationPolicyDisposition.BOT_IGNORED)

        references = _reference_chain(payload)
        # A runaway reference chain is a reply loop, not a malformed message.
        if len(references) > MAX_REFERENCES:
            return InboundAdmissionResult(CommunicationPolicyDisposition.EVENT_IGNORED)
        if not _sender_admitted(settings, sender):
            return InboundAdmissionResult(CommunicationPolicyDisposition.USER_DENIED)

        subject = str(payload.get("subject") or "").strip()[:SUBJECT_LIMIT]
        sender_name = str(payload.get("from_name") or "").strip()[:DISPLAY_NAME_LIMIT] or None
        thread_id = references[0] if references else (str(payload.get("in_reply_to") or "").strip() or message_id)
        metadata = {
            "message_id": message_id,
            "subject": subject,
            "references": " ".join(references),
            "recipient": recipient,
        }
        if copies := _copies(settings, _addressed(payload), sender, recipient):
            metadata["cc"] = " ".join(copies)

        return InboundAdmissionResult(
            CommunicationPolicyDisposition.ACCEPTED,
            (
                NormalizedCommunicationEnvelope(
                    provider_message_id=_bounded_identity(message_id),
                    occurred_at=_occurred_at(payload.get("received_at")),
                    location=ConversationLocation(
                        id=sender,
                        type="DM",
                        display_name=(sender_name or sender)[:DISPLAY_NAME_LIMIT],
                        thread_id=_bounded_identity(thread_id),
                    ),
                    sender=CommunicationSender(id=sender, display_name=sender_name),
                    text=_without_quoted_history(str(payload.get("text") or "")),
                    provider_metadata=metadata,
                ),
            ),
        )

    def approval_answer(self, envelope: NormalizedCommunicationEnvelope) -> str:
        """The first line written, without the punctuation or signature a mail reply comes with."""
        first = next((line.strip() for line in envelope.text.splitlines() if line.strip()), "")
        return first.rstrip(".!,")

    def runtime_prompt(self, envelope: NormalizedCommunicationEnvelope) -> str:
        message = _readable_message(
            envelope.sender.id or "",
            envelope.sender.display_name,
            str(envelope.provider_metadata.get("subject") or ""),
            envelope.text,
            str(envelope.provider_metadata.get("cc") or "").split(),
        )
        sections = [message]
        if envelope.attachments:
            sections.append(attached_files_section(envelope.attachments))
        refused = str(envelope.provider_metadata.get(REFUSED_ATTACHMENTS_METADATA_KEY) or "")
        if refused:
            sections.append("\n".join([REFUSED_FILES_HEADER, *(f"- {line}" for line in refused.split("\n"))]))
        return "\n\n".join(sections)

    def send(
        self,
        settings: PlatformSettings,
        credentials: PlatformCredentials,
        envelope: OutboundCommunicationEnvelope,
        *,
        idempotency_key: str,
    ) -> str:
        assert isinstance(settings, EmailSettings)
        del credentials
        metadata = envelope.provider_metadata
        agent_address = str(metadata.get("recipient") or "")
        if not agent_address:
            raise ValueError("Email reply is missing the agent address captured from its inbound message")

        parent_message_id = str(metadata.get("message_id") or "")
        headers = {"Auto-Submitted": "auto-generated"}
        if parent_message_id:
            headers["In-Reply-To"] = parent_message_id
        references = _outbound_references(str(metadata.get("references") or ""), parent_message_id)
        if references:
            headers["References"] = references

        # Copies are the people the sender addressed, recorded when the message was
        # admitted, never anything the reply says. They are checked again here because
        # the allowlist may have narrowed while the reply was being written.
        recipient = envelope.location.id
        copies = _copies(settings, str(metadata.get("cc") or "").split(), recipient, agent_address)
        email = Email(
            to_email=recipient,
            subject=_reply_subject(str(metadata.get("subject") or "")),
            html_part="",
            text_part=envelope.text,
            from_name=str(metadata.get("agent_name") or "").strip()[:DISPLAY_NAME_LIMIT] or None,
            from_email=agent_address,
            reply_to=agent_address,
            headers=headers,
            cc=copies,
        )
        self._client.send(email)
        # Cloudflare's send API accepts no idempotency field and returns no message
        # id, so unlike the other platforms there is nothing to pass through and
        # nothing to report back. The delivery's own key is stable across retries
        # and correlates the row, which is the only useful identity available.
        return idempotency_key


def _address(raw: Any) -> str:
    _, address = parseaddr(str(raw or ""))
    return address.strip().lower()


def _bounded_identity(value: str) -> str:
    if len(value) <= IDENTITY_LENGTH_LIMIT:
        return value
    return f"sha256:{hashlib.sha256(value.encode('utf-8')).hexdigest()}"


def _reference_chain(payload: dict[str, Any]) -> list[str]:
    raw = payload.get("references")
    if isinstance(raw, str):
        raw = raw.split()
    if not isinstance(raw, list):
        return []
    return [entry for entry in (str(item).strip() for item in raw) if entry]


def _is_unattended(payload: dict[str, Any], sender: str) -> bool:
    auto_submitted = str(payload.get("auto_submitted") or "").strip().lower()
    if auto_submitted and auto_submitted != "no":
        return True
    if str(payload.get("precedence") or "").strip().lower() in BULK_PRECEDENCE:
        return True
    if str(payload.get("list_id") or "").strip():
        return True
    return sender.split("@", 1)[0] in UNATTENDED_LOCAL_PARTS


def _addressed(payload: dict[str, Any]) -> list[str]:
    addressed: list[str] = []
    for key in ("header_to", "cc"):
        raw = payload.get(key)
        if isinstance(raw, list):
            addressed.extend(str(entry) for entry in raw)
    return addressed


def _copies(settings: EmailSettings, addresses: list[str], *excluded: str) -> list[str]:
    """The addresses a reply copies: plain ones that could email the agent, once each.

    Who may be copied follows Who may email this agent, so an Open Connection copies
    everyone the sender addressed and an Allowlist copies only allowed senders.
    """
    skip = {address.strip().lower() for address in excluded}
    copies: list[str] = []
    for raw in addresses:
        address = raw.strip().lower()
        if address in skip or address in copies:
            continue
        if len(address) > ADDRESS_LIMIT or not PLAIN_ADDRESS.fullmatch(address):
            continue
        if _sender_admitted(settings, address):
            copies.append(address)
    return copies[:COPY_LIMIT]


def _sender_admitted(settings: EmailSettings, sender: str) -> bool:
    if settings.sender_policy == "open":
        return True
    domain = sender.split("@", 1)[-1]
    for raw_entry in settings.allowed_senders:
        entry = raw_entry.strip().lower()
        if not entry:
            continue
        if entry.startswith("@"):
            if domain == entry[1:]:
                return True
        elif entry == sender:
            return True
    return False


def _occurred_at(raw: Any) -> datetime:
    if isinstance(raw, str) and raw:
        try:
            return datetime.fromisoformat(raw).astimezone(UTC)
        except ValueError:
            pass
    return datetime.now(UTC)


def _readable_message(sender: str, sender_name: str | None, subject: str, body: str, copies: list[str]) -> str:
    """Frame the message as addressed to the Agent, not as a document handed to it.

    A bare `From:`/`Subject:` block reads to a model like a forwarded artifact, and
    Agents answered by summarising the mail back and asking what to do with it. The
    Agent also cannot otherwise know its whole response is delivered verbatim.
    """
    origin = f"{sender_name} <{sender}>" if sender_name else sender
    if not copies:
        return f"{INBOUND_FRAMING}\n\nFrom: {origin}\nSubject: {subject}\n\n{body}"
    return (
        f"{INBOUND_FRAMING} {COPIES_FRAMING}\n\nFrom: {origin}\nCc: {', '.join(copies)}\nSubject: {subject}\n\n{body}"
    )


def _without_quoted_history(body: str) -> str:
    kept: list[str] = []
    for line in body.replace("\r\n", "\n").split("\n"):
        if any(pattern.match(line.strip()) for pattern in QUOTED_HISTORY_PATTERNS):
            break
        kept.append(line)
    return "\n".join(kept).strip()[:MAX_BODY_CHARS]


def _reply_subject(subject: str) -> str:
    if not subject:
        return "Re:"
    replied = subject if REPLY_PREFIX.match(subject) else f"Re: {subject}"
    return replied[:SUBJECT_LIMIT]


def _outbound_references(stored: str, parent_message_id: str) -> str:
    chain = [entry for entry in stored.split() if entry]
    if parent_message_id and parent_message_id not in chain:
        chain.append(parent_message_id)
    if not chain:
        return ""

    while len(" ".join(chain).encode("utf-8")) > REFERENCES_HEADER_BYTE_LIMIT and len(chain) > 2:
        del chain[1]
    return " ".join(chain)
