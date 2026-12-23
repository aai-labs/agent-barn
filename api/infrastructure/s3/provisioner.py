"""Garage control-plane access, used by API provisioning and operator cleanup."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx
from injector import inject, singleton

from api.core.config import Config


@dataclass(frozen=True)
class GarageDiskSpace:
    """Bytes on the disk partition holding Garage's data, as the node reports it."""

    available: int
    total: int


@inject
@singleton
class GarageProvisioner:
    def __init__(self, config: Config):
        self.origin = config.artifact_provisioner_url.rstrip("/")
        self.token = config.artifact_provisioner_token

    def request(
        self, operation: str, *, method: str = "POST", params: dict | None = None, body: dict | None = None
    ) -> dict[str, Any] | None:
        if not self.origin or not self.token:
            raise ValueError("Private Garage provisioning is not configured")
        with httpx.Client(timeout=15, trust_env=False, follow_redirects=False) as client:
            response = client.request(
                method,
                self.origin + "/v2/" + operation,
                params=params,
                json=body,
                headers={"Authorization": "Bearer " + self.token},
            )
        if response.status_code == 404 and method == "GET":
            return None
        if response.status_code != 200:
            raise OSError(f"Garage {operation} failed (HTTP {response.status_code})")
        return response.json()

    def key(self, access_key: str) -> dict[str, Any] | None:
        return self.request("GetKeyInfo", method="GET", params={"id": access_key, "showSecretKey": "true"})

    def import_key(self, access_key: str, secret_key: str, name: str) -> None:
        self.request("ImportKey", body={"accessKeyId": access_key, "secretAccessKey": secret_key, "name": name})

    def create_bucket(self, access_key: str, name: str) -> str:
        response = self.request(
            "CreateBucket",
            body={
                "localAlias": {
                    "accessKeyId": access_key,
                    "alias": name,
                    "allow": {"read": True, "write": True, "owner": False},
                }
            },
        )
        if response is None:
            raise ValueError("Garage returned no bucket identity")
        return response["id"]

    def bucket(self, provider_id: str) -> dict[str, Any] | None:
        return self.request("GetBucketInfo", method="GET", params={"id": provider_id})

    def delete_bucket(self, provider_id: str) -> None:
        if self.bucket(provider_id) is not None:
            self.request("DeleteBucket", params={"id": provider_id})

    def delete_key(self, access_key: str) -> None:
        if self.key(access_key) is not None:
            self.request("DeleteKey", params={"id": access_key})

    def list_keys(self) -> list[dict[str, Any]]:
        """Every key: id, name, created, expiration and whether it has expired."""
        response: Any = self.request("ListKeys", method="GET")
        return list(response or [])

    def create_key(self, name: str, expiration: datetime) -> dict[str, Any]:
        """A new key that stops working at ``expiration``, with its secret. It can reach no bucket yet."""
        response = self.request("CreateKey", body={"name": name, "expiration": expiration.isoformat()})
        if response is None:
            raise ValueError("Garage returned no key")
        return response

    def allow_bucket_key(self, provider_id: str, access_key: str) -> None:
        self.request(
            "AllowBucketKey",
            body={
                "bucketId": provider_id,
                "accessKeyId": access_key,
                "permissions": {"read": True, "write": True, "owner": False},
            },
        )

    def add_local_alias(self, provider_id: str, access_key: str, alias: str) -> None:
        """Name the bucket for one key. S3 requests address a bucket by an alias, not by its id."""
        self.request("AddBucketAlias", body={"bucketId": provider_id, "accessKeyId": access_key, "localAlias": alias})

    def set_bucket_quota(self, provider_id: str, max_size: int) -> None:
        """Garage checks this only when an upload completes, after its bytes are already on disk."""
        self.request("UpdateBucket", params={"id": provider_id}, body={"quotas": {"maxSize": max_size}})

    def disk_space(self) -> GarageDiskSpace:
        """Free space on the fullest storage node, since a write can land on any of them."""
        response = self.request("GetClusterStatus", method="GET") or {}
        partitions = [
            node["dataPartition"]
            for node in response.get("nodes", [])
            if node.get("role") and node.get("isUp") and node.get("dataPartition")
        ]
        if not partitions:
            raise OSError("Garage reported no storage node with a data partition")
        fullest = min(partitions, key=lambda partition: int(partition["available"]))
        return GarageDiskSpace(available=int(fullest["available"]), total=int(fullest["total"]))
