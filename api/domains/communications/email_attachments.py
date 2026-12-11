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
import threading
import time
import unicodedata
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from injector import inject, singleton

from api.core.config import Config
from api.domains.artifacts.buckets import ArtifactBucketRepository
from api.domains.artifacts.models import ArtifactCreate
from api.domains.artifacts.service import ArtifactService
from api.domains.communications.delivery_repository import HELD_FILE_BYTES_KEY, InboundHold
from api.domains.communications.models import CommunicationAttachment, NormalizedCommunicationEnvelope
from api.domains.communications.plugins.email import (
    EMBEDDED_ATTACHMENTS_METADATA_KEY,
    REFUSED_ATTACHMENTS_METADATA_KEY,
)
from api.domains.rbac.policy import AuthorizationScope

logger = logging.getLogger(__name__)

MAX_EMAIL_ATTACHMENTS = 10
# A message cannot grow the prompt without bound: each list names this many files
# at most, and the refused list counts the rest.
MAX_NAMED_FILES = 20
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
# If this process dies while storing, the message is delivered once its hold lapses,
# with every file it was still storing named as not stored in time.
HOLD_DEADLINES = 2
# Emails whose files this process is storing at once. One whose storage call outlives
# the deadline keeps its place until the call returns, so hung storage cannot pile up threads.
MAX_STORING_EMAILS = 8
_workers = threading.BoundedSemaphore(MAX_STORING_EMAILS)


@dataclass
class _File:
    filename: str
    content: bytes = b""
    media_type: str = FALLBACK_MEDIA_TYPE
    refusal: str | None = None
    stored: CommunicationAttachment | None = None
    # Its storage call was still running at the deadline, so its bytes may yet land.
    unsettled: bool = False


@dataclass
class EmailFiles:
    """The files one email carries: which the Agent gets, which it does not and why."""

    files: list[_File] = field(default_factory=list)
    # Parts the Worker could not read, which never had bytes to store.
    unreadable: list[str] = field(default_factory=list)
    # Names of images the body embeds, which the Worker leaves behind as layout.
    embedded: list[str] = field(default_factory=list)

    @property
    def pending(self) -> list[_File]:
        return [file for file in self.files if file.stored is None and file.refusal is None]

    def reserve(self, remaining: int) -> None:
        for file in self.pending:
            if len(file.content) > remaining:
                file.refusal = OVER_BUDGET
            else:
                remaining -= len(file.content)

    @property
    def stored(self) -> list[CommunicationAttachment]:
        return [file.stored for file in self.files if file.stored is not None]

    @property
    def refused(self) -> list[str]:
        """ "filename: reason" for each file the Agent was sent but cannot open."""
        lines = [f"{name}: {UNREADABLE}" for name in self.unreadable]
        # A file still waiting is one this process never came back for.
        lines += [f"{file.filename}: {file.refusal or NOT_IN_TIME}" for file in self.files if file.stored is None]
        if len(lines) <= MAX_NAMED_FILES:
            return lines
        return [*lines[:MAX_NAMED_FILES], f"and {len(lines) - MAX_NAMED_FILES} more files were not accepted"]

    @property
    def held_bytes(self) -> int:
        """Bytes this message holds against its Connection's budget: stored, or possibly about to be."""
        return sum(len(file.content) for file in self.files if file.unsettled or file.refusal is None)

    def on(self, envelope: NormalizedCommunicationEnvelope) -> NormalizedCommunicationEnvelope:
        """The message as the Agent should get it now, with its files and what became of the rest."""
        stored, refused, embedded = self.stored, self.refused, self.embedded[:MAX_NAMED_FILES]
        if not stored and not refused and not embedded:
            return envelope
        metadata = dict(envelope.provider_metadata)
        if refused:
            metadata[REFUSED_ATTACHMENTS_METADATA_KEY] = "\n".join(refused)
        if embedded:
            metadata[EMBEDDED_ATTACHMENTS_METADATA_KEY] = "\n".join(embedded)
        if self.held_bytes:
            metadata[HELD_FILE_BYTES_KEY] = self.held_bytes
        return envelope.model_copy(update={"attachments": stored, "provider_metadata": metadata})


@inject
@singleton
@dataclass
class EmailAttachmentStore:
    artifacts: ArtifactService
    buckets: ArtifactBucketRepository
    config: Config

    def receive(self, agent_id: UUID, organization_id: UUID, raw: Any, skipped: Any = None) -> EmailFiles:
        """Name every file of an email and decide which could be stored. Nothing is written yet."""
        entries = _entries(raw)
        result = EmailFiles()
        for index, entry in enumerate(_entries(skipped), start=len(entries) + 1):
            filename = _filename(entry.get("filename"), _media_type(entry.get("content_type")), index)
            (result.embedded if entry.get("reason") == "embedded" else result.unreadable).append(filename)
        unusable = self._unusable(agent_id, organization_id) if entries else None
        for index, entry in enumerate(entries, start=1):
            media_type = _media_type(entry.get("content_type"))
            file = _File(_filename(entry.get("filename"), media_type, index), media_type=media_type)
            result.files.append(file)
            if index > MAX_EMAIL_ATTACHMENTS:
                file.refusal = f"only the first {MAX_EMAIL_ATTACHMENTS} files of an email are kept"
            elif unusable:
                file.refusal = unusable
            elif (content := _decode(entry.get("content"))) is None:
                file.refusal = UNREADABLE
            else:
                file.content = content
        return result

    def hold(self, files: EmailFiles, envelope: NormalizedCommunicationEnvelope) -> InboundHold:
        """Accept the message before its files are stored, with their bytes set against the budget.

        Until `store` is done the held message names every file as not stored in
        time, which is what the Agent is told if this process never gets there.
        """

        def reserve(used: int) -> NormalizedCommunicationEnvelope:
            files.reserve(max(self.config.email_attachment_daily_bytes - used, 0))
            return files.on(envelope)

        return InboundHold(
            duration=timedelta(seconds=HOLD_DEADLINES * STORE_DEADLINE_SECONDS),
            budget_window=BUDGET_WINDOW,
            reserve=reserve,
        )

    def store(self, files: EmailFiles, agent_id: UUID, organization_id: UUID) -> None:
        """Store the files that were reserved, giving up on any not stored by the deadline."""
        pending = files.pending
        if not pending:
            return
        # Refused rather than queued: a file that waited for a worker would be late already.
        if not _workers.acquire(blocking=False):
            logger.warning("Email attachment storage is saturated; refusing files for Agent %s", agent_id)
            for file in pending:
                file.refusal = UNAVAILABLE
            return
        deadline = time.monotonic() + STORE_DEADLINE_SECONDS
        scope = AuthorizationScope(organization_id=organization_id)
        # A storage call cannot be interrupted, so the files are stored on a worker the
        # request stops waiting for at the deadline. Each email has its own, so a slow
        # one never makes another's files late.
        worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="email-attachment")
        calls: list[Future[CommunicationAttachment]] = []
        try:
            for file in pending:
                calls.append(worker.submit(self._keep, deadline, agent_id, scope, file))
        except Exception as exc:
            # The files handed over so far go on; the rest were never started.
            logger.warning("Email attachment storage could not start for Agent %s (%s)", agent_id, type(exc).__name__)
        for file in pending[len(calls) :]:
            file.refusal = UNAVAILABLE
        # The worker is given back when the last call handed to it has really ended,
        # which for a call still running at the deadline is later than this request.
        left, counting = [len(calls)], threading.Lock()

        def ended(_call: object) -> None:
            with counting:
                left[0] -= 1
                if left[0] == 0:
                    _workers.release()

        if not calls:
            _workers.release()
        for call in calls:
            call.add_done_callback(ended)
        try:
            wait(calls, timeout=STORE_DEADLINE_SECONDS)
        finally:
            # Files not started never are. The one being stored finishes on its own.
            worker.shutdown(wait=False, cancel_futures=True)
        for file, call in zip(pending, calls, strict=False):
            if call.cancelled():
                file.refusal = NOT_IN_TIME
            elif not call.done():
                file.refusal, file.unsettled = NOT_IN_TIME, True
            else:
                try:
                    file.stored = call.result()
                except TimeoutError:
                    file.refusal = NOT_IN_TIME
                except HTTPException as exc:
                    file.refusal = self._reason(exc)
                except Exception as exc:
                    logger.warning("Email attachment storage failed for Agent %s (%s)", agent_id, type(exc).__name__)
                    file.refusal = UNAVAILABLE

    def _unusable(self, agent_id: UUID, organization_id: UUID) -> str | None:
        """Why this Agent cannot be given files right now, if it cannot.

        Storage is only ever requested by an authorized Provision action
        (docs/features/rbac/IMPLEMENTATION-BRIEF.md). An email never requests it.
        """
        if not self.config.artifact_s3_endpoint_url:
            return NOT_CONFIGURED
        bucket = self.buckets.status(agent_id, organization_id)
        if bucket is None or bucket.state in {"DELETING", "DELETED"}:
            return NOT_CONFIGURED
        return None if bucket.state == "READY" else UNAVAILABLE

    def _reason(self, refusal: HTTPException) -> str:
        """Say why in the sender's terms; the Artifact API words its errors for an uploading client."""
        if refusal.status_code == 413:
            megabytes = self.config.artifact_max_bytes // (1024 * 1024)
            return f"it is larger than the {megabytes} MB a single file may be"
        return UNAVAILABLE

    def _keep(self, deadline: float, agent_id: UUID, scope: AuthorizationScope, file: _File) -> CommunicationAttachment:
        # The Agent has been told this file was not stored, so it must not be.
        if time.monotonic() >= deadline:
            raise TimeoutError
        kept = self.artifacts.create(
            agent_id,
            scope,
            ArtifactCreate(
                filename=file.filename,
                content_type=file.media_type,
                size=len(file.content),
                checksum=hashlib.sha256(file.content).hexdigest(),
            ),
        )
        # A file the Agent already holds under this name with these bytes comes back
        # READY. It needs no bytes, and one a Workflow published would refuse them.
        if kept.state != "READY":
            kept = self.artifacts.publish(kept.id, agent_id, scope, file.content)
        return CommunicationAttachment(
            id=str(kept.id),
            media_type=kept.content_type,
            filename=kept.filename,
            size_bytes=kept.size,
        )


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
