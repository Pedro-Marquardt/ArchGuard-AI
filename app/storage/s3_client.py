"""S3-compatible object storage client (MinIO local or AWS)."""
from __future__ import annotations

from functools import lru_cache
from typing import Any

from ..config import s3_access_key, s3_endpoint_url, s3_region, s3_secret_key


@lru_cache(maxsize=1)
def get_s3_client() -> Any:
    """Return a cached boto3 S3 client (endpoint_url for MinIO)."""
    import boto3

    endpoint = s3_endpoint_url()
    if not endpoint or not s3_access_key() or not s3_secret_key():
        raise RuntimeError("S3 não configurado (S3_ENDPOINT_URL / credenciais).")

    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=s3_access_key(),
        aws_secret_access_key=s3_secret_key(),
        region_name=s3_region(),
    )


def check_s3_health() -> bool:
    """Return True if the diagrams bucket is reachable."""
    from ..config import s3_bucket_diagrams, s3_enabled

    if not s3_enabled():
        return False
    try:
        client = get_s3_client()
        client.head_bucket(Bucket=s3_bucket_diagrams())
        return True
    except Exception:  # noqa: BLE001
        return False


__all__ = ["check_s3_health", "get_s3_client"]
