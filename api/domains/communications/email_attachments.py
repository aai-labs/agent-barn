"""Keep the files an email carries as Agent Artifacts, so the Runtime can open them.

The ingress Worker forwards each attachment's bytes base64-encoded. They are only
stored after the sender has been admitted, and a file that cannot be kept is named
to the Agent with the reason instead of vanishing, so its reply stays truthful.
"""

import base64
import binascii
import hashlib
import logging
import mimetypes
import re
import time
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from injector import inject, singleton

from api.core.config import Config
from api.domains.artifacts.buckets import ArtifactBucketRepository
from api.domains.artifacts.models import ArtifactCreate
from api.domains.artifacts.provisioning import ArtifactBucketProvisioner
from api.domains.artifacts.service import ArtifactService
from api.domains.communications.delivery_repository import CommunicationDeliveryRepository
from api.domains.communications.models import CommunicationAttachment
from api.domains.rbac.policy import AuthorizationScope

logger = logging.getLogger(__name__)

MAX_EMAIL_ATTACHMENTS = 10
# Names only, so a message cannot grow the prompt without bound.
MAX_NAMED_SKIPPED = 20
FILENAME_LIMIT = 255
MEDIA_TYPE = re.compile(r"^[\w.+-]+/[\w.+-]+$")
FALLBACK_MEDIA_TYPE = "application/octet-stream"
# mimetypes has no entry for an attached email, the case this was built for.
EXTENSIONS = {"message/rfc822": ".eml"}
# Control and format characters, and the line and paragraph separators: a name is
# shown to the Agent on one line of its prompt, and none of these may start another.
UNPRINTED = frozenset({"Cc", "Cf", "Zl", "Zp"})
UNREADABLE = "the file could not be read from the email"
# The Worker waits 60 seconds for this API. Storing must give up well before that,
# or the sender's server is told to retry a message that is about to be accepted.
STORE_DEADLINE_SECONDS = 25.0
NOT_IN_TIME = "it could not be stored in time, so the sender should send it again"
UNAVAILABLE = "file storage was unavailable, so the sender should send it again later"
NOT_CONFIGURED = "this agent cannot receive files"
OVER_BUDGET = "this agent has received as many files by email as it may keep in a day"
BUDGET_WINDOW = timedelta(days=1)
# A storage call cannot be interrupted, so each runs on a worker the request stops
# waiting for at the deadline. A file that lands after it is unreferenced and expires.
_workers = ThreadPoolExecutor(max_workers=8, thread_name_prefix="email-attachment")


@dataclass
class EmailAttachments:
    stored: list[CommunicationAttachment] = field(default_factory=list)
    # "filename: reason" for each file the Agent was sent but cannot open.
    refused: list[str] = field(default_factory=list)
    # Names of images the body embeds, which the Worker leaves behind as layout.
    embedded: list[str] = field(default_factory=list)


@inject
@singleton
@dataclass
class EmailAttachmentStore:
    artifacts: ArtifactService
    buckets: ArtifactBucketRepository
    provisioner: ArtifactBucketProvisioner
    deliveries: CommunicationDeliveryRepository
    config: Config

    def store(
        self, connection_id: UUID, agent_id: UUID, organization_id: UUID, raw: Any, skipped: Any = None
    ) -> EmailAttachments:
        entries = _entries(raw)
        result = EmailAttachments()
        for index, entry in enumerate(_entries(skipped)[:MAX_NAMED_SKIPPED], start=len(entries) + 1):
            filename = _filename(entry.get("filename"), _media_type(entry.get("content_type")), index)
            if entry.get("reason") == "embedded":
                result.embedded.append(filename)
            else:
                result.refused.append(f"{filename}: {UNREADABLE}")
        if not entries:
            return result
        deadline = time.monotonic() + STORE_DEADLINE_SECONDS
        configured = bool(self.config.artifact_s3_endpoint_url)
        if configured:
            try:
                _within(deadline, self._ensure_storage, agent_id, organization_id)
            except TimeoutError:
                pass
        budget = self._remaining_budget(connection_id) if configured else 0
        scope = AuthorizationScope(organization_id=organization_id)
        for index, entry in enumerate(entries, start=1):
            media_type = _media_type(entry.get("content_type"))
            filename = _filename(entry.get("filename"), media_type, index)
            if index > MAX_EMAIL_ATTACHMENTS:
                result.refused.append(f"{filename}: only the first {MAX_EMAIL_ATTACHMENTS} files of an email are kept")
                continue
            if not configured:
                result.refused.append(f"{filename}: {NOT_CONFIGURED}")
                continue
            content = _decode(entry.get("content"))
            if content is None:
                result.refused.append(f"{filename}: {UNREADABLE}")
                continue
            if len(content) > budget:
                result.refused.append(f"{filename}: {OVER_BUDGET}")
                continue
            try:
                result.stored.append(_within(deadline, self._keep, agent_id, scope, filename, media_type, content))
                budget -= len(content)
            except TimeoutError:
                result.refused.append(f"{filename}: {NOT_IN_TIME}")
            except HTTPException as exc:
                result.refused.append(f"{filename}: {self._reason(exc)}")
            except Exception as exc:
                logger.warning("Email attachment storage failed for Agent %s (%s)", agent_id, type(exc).__name__)
                result.refused.append(f"{filename}: {UNAVAILABLE}")
        return result

    def _remaining_budget(self, connection_id: UUID) -> int:
        used = self.deliveries.inbound_attachment_bytes_since(connection_id, datetime.now(UTC) - BUDGET_WINDOW)
        return max(self.config.email_attachment_daily_bytes - used, 0)

    def _reason(self, refusal: HTTPException) -> str:
        """Say why in the sender's terms; the Artifact API words its errors for an uploading client."""
        if refusal.status_code == 413:
            megabytes = self.config.artifact_max_bytes // (1024 * 1024)
            return f"it is larger than the {megabytes} MB a single file may be"
        return UNAVAILABLE

    def _keep(
        self, agent_id: UUID, scope: AuthorizationScope, filename: str, media_type: str, content: bytes
    ) -> CommunicationAttachment:
        created = self.artifacts.create(
            agent_id,
            scope,
            ArtifactCreate(
                filename=filename,
                content_type=media_type,
                size=len(content),
                checksum=hashlib.sha256(content).hexdigest(),
            ),
        )
        published = self.artifacts.publish(created.id, agent_id, scope, content)
        return CommunicationAttachment(
            id=str(published.id),
            media_type=published.content_type,
            filename=published.filename,
            size_bytes=published.size,
        )

    def _ensure_storage(self, agent_id: UUID, organization_id: UUID) -> None:
        """Agents created before storage was provisioned at creation have no bucket yet.

        Provisioning inline lets their first emailed file land instead of being refused.
        """
        row = self.buckets.status(agent_id, organization_id)
        if row is not None and row.state == "READY":
            return
        try:
            if row is None:
                self.buckets.reserve(agent_id, organization_id)
            self.provisioner.process_agent(agent_id, organization_id)
        except Exception as exc:
            # Each file is then refused by name, with storage reported as unavailable.
            logger.warning(
                "Email attachment storage provisioning failed for Agent %s (%s)", agent_id, type(exc).__name__
            )


def _within[T](deadline: float, call: Callable[..., T], *args: Any) -> T:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    return _workers.submit(call, *args).result(timeout=remaining)


def _entries(raw: Any) -> list[dict[str, Any]]:
    return [entry for entry in raw if isinstance(entry, dict)] if isinstance(raw, list) else []


def _decode(raw: Any) -> bytes | None:
    if not isinstance(raw, str):
        return None
    try:
        return base64.b64decode(raw, validate=True)
    except binascii.Error, ValueError:
        return None


def _media_type(raw: Any) -> str:
    value = str(raw or "").strip().lower()
    return value if len(value) <= 128 and MEDIA_TYPE.match(value) else FALLBACK_MEDIA_TYPE


def _filename(raw: Any, media_type: str, index: int) -> str:
    # Senders' clients may put a path in the name; only its last segment is a filename.
    name = re.split(r"[/\\]", str(raw or ""))[-1]
    name = "".join(c for c in name if unicodedata.category(c) not in UNPRINTED).strip()
    if name in {"", ".", ".."}:
        extension = EXTENSIONS.get(media_type) or mimetypes.guess_extension(media_type) or ""
        name = f"attachment-{index}{extension}"
    if len(name) > FILENAME_LIMIT:
        stem, dot, extension = name.rpartition(".")
        keep = extension if dot and len(extension) < 16 else ""
        name = (stem if keep else name)[: FILENAME_LIMIT - len(keep) - 1] + (f".{keep}" if keep else "")
    return name
