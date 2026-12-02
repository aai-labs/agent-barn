"""One way to build a boto3 client for Garage, shared by every S3 caller."""

from typing import Any

import boto3
from botocore.config import Config as S3Config


def garage_s3_client(endpoint_url: str, access_key: str, secret_key: str, *, read_timeout: int = 30) -> Any:
    return boto3.client(
        "s3",
        endpoint_url=endpoint_url or None,
        region_name="garage",
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        config=S3Config(
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            retries={"max_attempts": 2},
            connect_timeout=5,
            read_timeout=read_timeout,
        ),
    )
