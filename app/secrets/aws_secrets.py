"""AWS Secrets Manager backend — cloud secrets via boto3."""
from __future__ import annotations

from .base import SecretBackend, SecretResolutionError
from .payload import extract_secret_value


class AwsSecretsManagerBackend(SecretBackend):
    def __init__(self, region: str = "us-east-1", endpoint_url: str | None = None) -> None:
        import boto3

        self._region = region
        kwargs: dict = {"region_name": region}
        if endpoint_url:
            kwargs["endpoint_url"] = endpoint_url
        self._client = boto3.client("secretsmanager", **kwargs)

    def get(self, ref: str) -> str:
        arn = (ref or "").strip()
        if not arn:
            raise SecretResolutionError("Secret ARN is empty.")
        if not arn.startswith("arn:"):
            raise SecretResolutionError(f"Invalid secret ARN: {arn!r}")

        try:
            response = self._client.get_secret_value(SecretId=arn)
        except Exception as exc:  # noqa: BLE001 - wrap SDK errors
            raise SecretResolutionError(f"Failed to fetch secret {arn}: {exc}") from exc

        if "SecretString" in response and response["SecretString"]:
            return extract_secret_value(response["SecretString"])

        if "SecretBinary" in response and response["SecretBinary"]:
            try:
                return response["SecretBinary"].decode("utf-8").strip()
            except Exception as exc:  # noqa: BLE001
                raise SecretResolutionError(f"Secret binary is not UTF-8 text: {exc}") from exc

        raise SecretResolutionError(f"Secret {arn} has no SecretString or SecretBinary.")
