"""Stream bytes of unknown length into one S3 object, without spooling them to disk."""

import hashlib
import logging
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Self

from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)

# S3's own ceiling on parts in one upload.
MAX_PARTS = 10_000
# 64 MiB parts reach 625 GiB before MAX_PARTS. Every part but the last must be at least 5 MiB.
DEFAULT_PART_SIZE = 64 * 1024 * 1024
MIN_PART_SIZE = 5 * 1024 * 1024


class ByteBudgetExceeded(Exception):
    """More bytes were written than the upload was allowed to store."""


@dataclass(frozen=True)
class UploadedObject:
    size: int
    sha256: str
    etag: str


class MultipartWriter:
    """A write-only file object that uploads what it is given in parts.

    Parts are uploaded on ``in_flight`` worker threads while the caller keeps
    writing, so memory holds at most ``in_flight`` parts being sent plus the one
    being filled. Use it as a context manager: leaving the block normally completes
    the upload, and leaving it with an exception aborts it, so Garage keeps none of
    the parts. ``max_bytes`` is checked on every write, because Garage checks a
    bucket quota only when the upload completes, after every byte is on disk.
    """

    def __init__(
        self,
        client: Any,
        bucket: str,
        key: str,
        *,
        max_bytes: int | None = None,
        part_size: int = DEFAULT_PART_SIZE,
        in_flight: int = 2,
        metadata: dict[str, str] | None = None,
    ) -> None:
        if part_size < MIN_PART_SIZE:
            raise ValueError(f"Parts must be at least {MIN_PART_SIZE} bytes")
        if in_flight < 1:
            raise ValueError("At least one part must be allowed in flight")
        self.client = client
        self.bucket = bucket
        self.key = key
        self.max_bytes = max_bytes
        self.part_size = part_size
        self.in_flight = in_flight
        self.metadata = metadata or {}
        self.size = 0
        self.result: UploadedObject | None = None
        self._digest = hashlib.sha256()
        self._buffer = bytearray()
        self._pending: deque[Future[dict[str, Any]]] = deque()
        self._parts: list[dict[str, Any]] = []
        self._next_part = 1
        self._upload_id: str | None = None
        self._executor: ThreadPoolExecutor | None = None
        self._closed = False

    def __enter__(self) -> Self:
        self._upload_id = self.client.create_multipart_upload(Bucket=self.bucket, Key=self.key, Metadata=self.metadata)[
            "UploadId"
        ]
        self._executor = ThreadPoolExecutor(max_workers=self.in_flight, thread_name_prefix="s3-part")
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if exc_type is None:
            if self.result is not None:
                return
            try:
                self.complete()
            except BaseException:
                self._abort_quietly()
                raise
        else:
            self._abort_quietly()

    def writable(self) -> bool:
        return True

    def write(self, data: bytes | bytearray | memoryview) -> int:
        if self._closed or self._upload_id is None:
            raise ValueError("The upload is not open")
        length = len(data)
        if self.max_bytes is not None and self.size + length > self.max_bytes:
            raise ByteBudgetExceeded(f"The object would be larger than {self.max_bytes} bytes")
        self.size += length
        self._digest.update(data)
        self._buffer += data
        while len(self._buffer) >= self.part_size:
            # Before the copy, or it would be one more part in memory than promised.
            self._wait_for_room()
            with memoryview(self._buffer) as buffered:
                part = bytes(buffered[: self.part_size])
            del self._buffer[: self.part_size]
            self._submit(part)
        return length

    def flush(self) -> None:
        """Parts go out once full; there is nothing to flush early."""

    def complete(self) -> UploadedObject:
        if self._closed or self._upload_id is None:
            raise ValueError("The upload is not open")
        # The last part may be short, and an upload of nothing still needs one part.
        if self._buffer or (not self._parts and not self._pending):
            self._submit(bytes(self._buffer))
            self._buffer.clear()
        while self._pending:
            self._parts.append(self._pending.popleft().result())
        response = self.client.complete_multipart_upload(
            Bucket=self.bucket,
            Key=self.key,
            UploadId=self._upload_id,
            MultipartUpload={"Parts": self._parts},
        )
        self._close()
        self.result = UploadedObject(size=self.size, sha256=self._digest.hexdigest(), etag=response["ETag"])
        return self.result

    def abort(self) -> None:
        if self._closed:
            return
        for future in self._pending:
            future.cancel()
        self._close()
        if self._upload_id is None:
            return
        try:
            self.client.abort_multipart_upload(Bucket=self.bucket, Key=self.key, UploadId=self._upload_id)
        except ClientError as exc:
            # Garage drops an upload it refused to complete (over quota, say), so there
            # may be nothing left to abort.
            if exc.response.get("Error", {}).get("Code") != "NoSuchUpload":
                raise

    def _abort_quietly(self) -> None:
        """Abort while another error is already on its way out; that error is the one to see."""
        try:
            self.abort()
        except Exception as exc:
            logger.warning("Could not abort the upload of %s (%s)", self.key, type(exc).__name__)

    def _submit(self, part: bytes) -> None:
        if self._next_part > MAX_PARTS:
            raise ByteBudgetExceeded(f"The object needs more than {MAX_PARTS} parts of {self.part_size} bytes")
        if self._executor is None:
            raise ValueError("The upload is not open")
        self._wait_for_room()
        self._pending.append(self._executor.submit(self._upload_part, self._next_part, part))
        self._next_part += 1

    def _wait_for_room(self) -> None:
        """Wait for the oldest part before another is sent, so memory stays bounded."""
        while len(self._pending) >= self.in_flight:
            self._parts.append(self._pending.popleft().result())

    def _upload_part(self, number: int, body: bytes) -> dict[str, Any]:
        response = self.client.upload_part(
            Bucket=self.bucket, Key=self.key, UploadId=self._upload_id, PartNumber=number, Body=body
        )
        return {"PartNumber": number, "ETag": response["ETag"]}

    def _close(self) -> None:
        self._closed = True
        self._buffer.clear()
        if self._executor is not None:
            self._executor.shutdown(wait=True, cancel_futures=True)
