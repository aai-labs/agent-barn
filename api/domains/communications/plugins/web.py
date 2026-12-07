from typing import Any

from api.domains.communications.models import (
    NormalizedCommunicationEnvelope,
    OutboundCommunicationEnvelope,
    PlatformCapability,
)
from api.domains.communications.plugins.base import (
    GatewayDeliveryPlugin,
    PlatformCredentials,
    PlatformSettings,
)

ATTACHED_FILES_HEADER = (
    "Attached files. Fetch one with `/usr/local/bin/agentbarn-artifacts retrieve <id> <path>` before you use it:"
)


class WebSettings(PlatformSettings):
    pass


class WebCredentials(PlatformCredentials):
    pass


class WebPlatformPlugin(GatewayDeliveryPlugin):
    """Built-in chat channel backed by the dashboard, not an external provider.

    The Web Chat Connection is lazily provisioned when a user sends the first
    message (see WebChatService), so a user can converse with an Agent before
    connecting any real messaging platform. Read-only history and stream
    requests do not create it. There is nothing to deliver externally:
    outbound replies are already durable rows in agent_chat_message the moment
    the Runtime posts them, and the dashboard reads/streams that table
    directly, so send() is a no-op.
    """

    key = "web"
    display_name = "Web Chat"
    setup_hint = "Built into the Agent detail page. No setup required."
    capabilities = frozenset({PlatformCapability.THREADS})
    supports_live_updates = True
    settings_model = WebSettings
    credentials_model = WebCredentials

    def admits_only_chosen_people(self, raw_settings: dict[str, Any]) -> bool:
        # Only Members of the Organization chat in Web Chat.
        return True

    def runtime_prompt(self, envelope: NormalizedCommunicationEnvelope) -> str:
        if not envelope.attachments:
            return envelope.text
        files = [
            f"- {attachment.filename or 'file'} ({attachment.media_type}, {attachment.size_bytes or 0} bytes): "
            f"id {attachment.id}"
            for attachment in envelope.attachments
        ]
        return "\n".join([*([envelope.text, ""] if envelope.text else []), ATTACHED_FILES_HEADER, *files])

    def validate_external(self, settings: PlatformSettings, credentials: PlatformCredentials) -> str | None:
        return None

    def send(
        self,
        settings: PlatformSettings,
        credentials: PlatformCredentials,
        envelope: OutboundCommunicationEnvelope,
        *,
        idempotency_key: str,
    ) -> str:
        del settings, credentials, idempotency_key
        return f"web:{envelope.source_delivery_id}"
