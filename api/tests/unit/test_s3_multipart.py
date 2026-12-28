"""Streaming an archive of unknown length into one object, part by part."""

import hashlib
import threading
import time
import tracemalloc

import pytest
from hamcrest import assert_that, equal_to, has_length, less_than_or_equal_to

from api.infrastructure.s3.multipart import MIN_PART_SIZE, ByteBudgetExceeded, MultipartWriter

PART = MIN_PART_SIZE


class FakeS3:
    """Records what an upload sent, and how many parts were in flight at once."""

    def __init__(self, *, fail_part: int | None = None, part_delay: float = 0.0):
        self.parts: dict[int, bytes] = {}
        self.completed: list[dict] | None = None
        self.aborted = False
        self.fail_part = fail_part
        self.part_delay = part_delay
        self._lock = threading.Lock()
        self._active = 0
        self.max_active = 0

    def create_multipart_upload(self, **kwargs):
        return {"UploadId": "upload-1"}

    def upload_part(self, *, PartNumber, Body, **kwargs):
        with self._lock:
            self._active += 1
            self.max_active = max(self.max_active, self._active)
        try:
            time.sleep(self.part_delay)
            if PartNumber == self.fail_part:
                raise OSError("Garage went away")
            self.parts[PartNumber] = Body
            return {"ETag": f'"etag-{PartNumber}"'}
        finally:
            with self._lock:
                self._active -= 1

    def complete_multipart_upload(self, *, MultipartUpload, **kwargs):
        self.completed = MultipartUpload["Parts"]
        return {"ETag": '"final"'}

    def abort_multipart_upload(self, **kwargs):
        self.aborted = True


class DiscardedParts(dict):
    """Keeps no part's bytes, as Garage's client doesn't once a part is sent."""

    def __setitem__(self, number, body):
        super().__setitem__(number, b"")


def test_a_stream_is_uploaded_in_fixed_parts_with_a_short_last_one():
    client = FakeS3()
    data = bytes(range(256)) * ((2 * PART + 1000) // 256 + 1)

    with MultipartWriter(client, "bucket", "key", part_size=PART) as writer:
        for offset in range(0, len(data), 70_000):
            writer.write(data[offset : offset + 70_000])

    result = writer.result
    assert result is not None
    assert_that((result.size, result.sha256), equal_to((len(data), hashlib.sha256(data).hexdigest())))
    assert_that(client.completed, equal_to([{"PartNumber": n, "ETag": f'"etag-{n}"'} for n in (1, 2, 3)]))
    assert_that([len(client.parts[n]) for n in (1, 2)], equal_to([PART, PART]))
    assert_that(b"".join(client.parts[n] for n in (1, 2, 3)), equal_to(data))
    assert_that(client.aborted, equal_to(False))


def test_an_empty_stream_still_completes_with_one_part():
    client = FakeS3()

    with MultipartWriter(client, "bucket", "key", part_size=PART):
        pass

    assert_that(client.completed or [], has_length(1))
    assert_that(client.parts[1], equal_to(b""))


def test_no_more_parts_are_in_flight_than_allowed():
    client = FakeS3(part_delay=0.05)

    with MultipartWriter(client, "bucket", "key", part_size=PART, in_flight=2) as writer:
        for _ in range(6):
            writer.write(b"x" * PART)

    assert_that(client.max_active, less_than_or_equal_to(2))
    assert_that(client.completed or [], has_length(6))


def test_memory_holds_only_the_parts_in_flight_and_the_one_being_filled():
    part = 8 * PART
    client = FakeS3(part_delay=0.05)
    client.parts = DiscardedParts()
    chunk = b"x" * (1024 * 1024)

    tracemalloc.start()
    try:
        with MultipartWriter(client, "bucket", "key", part_size=part, in_flight=2) as writer:
            for _ in range(6 * part // len(chunk)):
                writer.write(chunk)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    # Two parts on their way and one being filled, plus what a growing buffer over-allocates.
    assert_that(peak, less_than_or_equal_to(int(3.5 * part)))


def test_writing_past_the_byte_budget_aborts_the_upload():
    client = FakeS3()

    with pytest.raises(ByteBudgetExceeded):
        with MultipartWriter(client, "bucket", "key", part_size=PART, max_bytes=PART + 10) as writer:
            writer.write(b"x" * PART)
            writer.write(b"x" * 11)

    assert_that(client.aborted, equal_to(True))
    assert_that(client.completed, equal_to(None))


def test_a_failed_part_aborts_the_upload():
    client = FakeS3(fail_part=2)

    with pytest.raises(OSError, match="Garage went away"):
        with MultipartWriter(client, "bucket", "key", part_size=PART) as writer:
            for _ in range(4):
                writer.write(b"x" * PART)

    assert_that(client.aborted, equal_to(True))
    assert_that(client.completed, equal_to(None))


def test_an_error_in_the_caller_aborts_the_upload():
    client = FakeS3()

    with pytest.raises(RuntimeError):
        with MultipartWriter(client, "bucket", "key", part_size=PART) as writer:
            writer.write(b"x" * 10)
            raise RuntimeError("tar failed")

    assert_that(client.aborted, equal_to(True))


def test_parts_smaller_than_s3_allows_are_refused():
    with pytest.raises(ValueError):
        MultipartWriter(FakeS3(), "bucket", "key", part_size=MIN_PART_SIZE - 1)
