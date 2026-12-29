"""The API's own access to one Agent's restore-point bucket: check, list and delete archives.

Archives are written and read by the restore point Jobs with their own short-lived
keys. The API never moves archive bytes; it only looks after the objects.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from botocore.exceptions import ClientError

from api.infrastructure.s3.connection import garage_s3_client

ABORT_INCOMPLETE_UPLOADS_RULE = "abort-incomplete-uploads"
_DELETE_BATCH = 1000


@dataclass(frozen=True)
class StoredObject:
    key: str
    size: int
    etag: str
    last_modified: datetime


@dataclass(frozen=True)
class UnfinishedUpload:
    key: str
    upload_id: str
    initiated: datetime


class RestorePointObjects:
    def __init__(self, endpoint_url: str, bucket: str, access_key: str, secret_key: str) -> None:
        self.bucket = bucket
        self.client = garage_s3_client(endpoint_url, access_key, secret_key)

    def head(self, key: str) -> StoredObject | None:
        """The object, or None only when Garage says it does not exist. Other errors raise."""
        try:
            response = self.client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return None
            raise
        return StoredObject(key, response["ContentLength"], response["ETag"], response["LastModified"])

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def objects(self, prefix: str = "") -> Iterator[StoredObject]:
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            for item in page.get("Contents", []):
                yield StoredObject(item["Key"], item["Size"], item["ETag"], item["LastModified"])

    def unfinished_uploads(self) -> Iterator[UnfinishedUpload]:
        paginator = self.client.get_paginator("list_multipart_uploads")
        for page in paginator.paginate(Bucket=self.bucket):
            for item in page.get("Uploads", []):
                yield UnfinishedUpload(item["Key"], item["UploadId"], item["Initiated"])

    def abort(self, upload: UnfinishedUpload) -> None:
        self.client.abort_multipart_upload(Bucket=self.bucket, Key=upload.key, UploadId=upload.upload_id)

    def abort_incomplete_uploads_after(self, days: int) -> None:
        """Have Garage drop the parts of uploads a killed Job never finished."""
        self.client.put_bucket_lifecycle_configuration(
            Bucket=self.bucket,
            LifecycleConfiguration={
                "Rules": [
                    {
                        "ID": ABORT_INCOMPLETE_UPLOADS_RULE,
                        "Status": "Enabled",
                        "Filter": {"Prefix": ""},
                        "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": days},
                    }
                ]
            },
        )

    def empty(self) -> int:
        """Abort every unfinished upload and delete every object. Returns how many objects went."""
        for upload in list(self.unfinished_uploads()):
            self.abort(upload)
        deleted = 0
        batch: list[dict[str, Any]] = []
        for item in self.objects():
            batch.append({"Key": item.key})
            if len(batch) == _DELETE_BATCH:
                deleted += self._delete_batch(batch)
                batch = []
        if batch:
            deleted += self._delete_batch(batch)
        return deleted

    def _delete_batch(self, batch: list[dict[str, Any]]) -> int:
        response = self.client.delete_objects(Bucket=self.bucket, Delete={"Objects": batch, "Quiet": True})
        if response.get("Errors"):
            raise OSError(f"Garage refused to delete {len(response['Errors'])} restore point objects")
        return len(batch)
