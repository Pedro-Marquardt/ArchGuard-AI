"""HashiCorp Vault backend — local secrets manager (Docker, no cloud)."""
from __future__ import annotations

import os
from typing import Any, Optional
from urllib.parse import quote

import requests

from .base import SecretBackend, SecretResolutionError
from .payload import extract_secret_value

DEFAULT_TIMEOUT = 10
VAULT_MOUNT = "archguard"

# TEMP: remover após validar integração Vault — ative com VAULT_USE_DEV_FALLBACK=true no .env
def _use_vault_dev_fallback() -> bool:
    return os.getenv("VAULT_USE_DEV_FALLBACK", "true").strip().lower() in (
        "1",
        "true",
        "yes",
    )


_HTTP_SESSION: requests.Session | None = None


def _vault_addr_and_token() -> tuple[str, str]:
    """Resolve Vault URL + token (env first; dev fallback when enabled)."""
    addr = (os.getenv("VAULT_ADDR") or "").strip().rstrip("/")
    token = (os.getenv("VAULT_TOKEN") or "").strip()

    if _use_vault_dev_fallback():
        if not addr:
            addr = "http://localhost:8200"
        if not token:
            token = (os.getenv("VAULT_DEV_ROOT_TOKEN") or "dev-root-token").strip()

    return addr, token


def _http_session() -> requests.Session:
    global _HTTP_SESSION
    if _HTTP_SESSION is None:
        _HTTP_SESSION = requests.Session()
    return _HTTP_SESSION

_CREDENTIAL_FIELD_BY_PROVIDER = {
    "openai": "api_key",
    "anthropic": "api_key",
    "bedrock": "bedrock_token",
}


def is_vault_enabled() -> bool:
    """True when VAULT_ADDR and VAULT_TOKEN are configured."""
    addr, token = _vault_addr_and_token()
    return bool(addr and token)


def default_vault_path(provider: str) -> str:
    """Standard KV path for a cloud LLM provider credential."""
    return f"{VAULT_MOUNT}/{provider.strip().lower()}"


def vault_paths_for_provider(provider: str) -> list[str]:
    """Ordered Vault paths to try (primary alias first, then default)."""
    p = provider.strip().lower()
    paths = [f"{VAULT_MOUNT}/{p}/primary", default_vault_path(p)]
    seen: set[str] = set()
    ordered: list[str] = []
    for path in paths:
        if path not in seen:
            seen.add(path)
            ordered.append(path)
    return ordered


def vault_has_credential(provider: str, *, backend: VaultSecretBackend | None = None) -> bool:
    """True if any ordered Vault path exists for this provider."""
    if not is_vault_enabled():
        return False
    try:
        vault = backend or VaultSecretBackend()
        return any(vault.exists(path) for path in vault_paths_for_provider(provider))
    except SecretResolutionError:
        return False


def probe_vault_cloud_presence(
    providers: tuple[str, ...] | list[str] | None = None,
) -> dict[str, bool]:
    """Batch-check Vault paths once (single HTTP session)."""
    names = tuple(providers) if providers else ("openai", "anthropic", "bedrock")
    if not is_vault_enabled():
        return {name: False for name in names}
    try:
        backend = VaultSecretBackend()
        return {
            name: vault_has_credential(name, backend=backend)
            for name in names
        }
    except SecretResolutionError:
        return {name: False for name in names}


def get_first_vault_credential(provider: str) -> tuple[Optional[str], Optional[str]]:
    """Return (value, path) from the first ordered Vault path that resolves."""
    if not is_vault_enabled():
        return None, None
    try:
        backend = VaultSecretBackend()
        for path in vault_paths_for_provider(provider):
            if not backend.exists(path):
                continue
            value = backend.get(path)
            if value:
                return value, path
    except SecretResolutionError:
        return None, None
    return None, None


def credential_field_for_provider(provider: str) -> str:
    return _CREDENTIAL_FIELD_BY_PROVIDER.get(provider.strip().lower(), "api_key")


def store_secret(provider: str, value: str) -> None:
    """Write a provider credential to Vault (KV v2 under mount ``archguard``)."""
    field = credential_field_for_provider(provider)
    VaultSecretBackend().put(default_vault_path(provider), {field: value})


def delete_secret(provider: str) -> list[str]:
    """Permanently delete all ordered Vault paths for a provider."""
    backend = VaultSecretBackend()
    deleted: list[str] = []
    for path in vault_paths_for_provider(provider):
        if backend.exists(path):
            backend.delete(path)
            deleted.append(path)
    return deleted


def check_vault_health() -> bool:
    """Return True if Vault responds to /v1/sys/health."""
    addr, _ = _vault_addr_and_token()
    if not addr:
        return False
    try:
        response = _http_session().get(f"{addr}/v1/sys/health", timeout=DEFAULT_TIMEOUT)
        return response.status_code in (200, 429, 472, 473)
    except Exception:  # noqa: BLE001
        return False


class VaultSecretBackend(SecretBackend):
    """Read/write secrets via Vault HTTP API (KV v2 on ``archguard`` mount)."""

    def __init__(self, addr: str | None = None, token: str | None = None) -> None:
        env_addr, env_token = _vault_addr_and_token()
        self._addr = (addr or env_addr).rstrip("/")
        self._token = (token or env_token).strip()
        if not self._addr or not self._token:
            raise SecretResolutionError("VAULT_ADDR and VAULT_TOKEN are required for Vault backend.")

    def _headers(self) -> dict[str, str]:
        return {"X-Vault-Token": self._token}

    def _split_ref(self, ref: str) -> tuple[str, str]:
        path = ref.strip().lstrip("/")
        if not path:
            raise SecretResolutionError("Vault secret path is empty.")
        if "/" in path:
            mount, subpath = path.split("/", 1)
            return mount, subpath
        return VAULT_MOUNT, path

    def _kv2_metadata_url(self, ref: str) -> str:
        mount, subpath = self._split_ref(ref)
        return f"{self._addr}/v1/{quote(mount, safe='')}/metadata/{quote(subpath, safe='/')}"

    def _kv2_data_url(self, ref: str) -> str:
        mount, subpath = self._split_ref(ref)
        return f"{self._addr}/v1/{quote(mount, safe='')}/data/{quote(subpath, safe='/')}"

    def _read_url_candidates(self, ref: str) -> list[str]:
        mount, subpath = self._split_ref(ref)
        return [
            f"{self._addr}/v1/{quote(mount, safe='')}/data/{quote(subpath, safe='/')}",
            f"{self._addr}/v1/secret/data/{quote(f'{mount}/{subpath}', safe='/')}",
            f"{self._addr}/v1/secret/{quote(f'{mount}/{subpath}', safe='/')}",
        ]

    def _parse_response(self, payload: dict[str, Any]) -> str:
        data = payload.get("data")
        if not isinstance(data, dict):
            raise SecretResolutionError("Vault response has no data object.")
        if "data" in data and isinstance(data["data"], dict):
            return extract_secret_value(data["data"])
        return extract_secret_value(data)

    def put(self, ref: str, payload: dict[str, Any]) -> None:
        url = self._kv2_data_url(ref)
        try:
            response = _http_session().post(
                url,
                headers=self._headers(),
                json={"data": payload},
                timeout=DEFAULT_TIMEOUT,
            )
            response.raise_for_status()
        except Exception as exc:  # noqa: BLE001
            raise SecretResolutionError(f"Failed to write Vault secret '{ref}': {exc}") from exc

    def delete(self, ref: str) -> None:
        """Permanently delete a KV v2 secret and all its versions."""
        url = self._kv2_metadata_url(ref)
        try:
            response = _http_session().delete(url, headers=self._headers(), timeout=DEFAULT_TIMEOUT)
            if response.status_code not in (200, 204, 404):
                response.raise_for_status()
        except Exception as exc:  # noqa: BLE001
            raise SecretResolutionError(f"Failed to delete Vault secret '{ref}': {exc}") from exc

    def exists(self, ref: str) -> bool:
        url = self._kv2_data_url(ref)
        try:
            response = _http_session().get(url, headers=self._headers(), timeout=DEFAULT_TIMEOUT)
            return response.status_code == 200
        except Exception:  # noqa: BLE001
            return False

    def get(self, ref: str) -> str:
        last_error: Exception | None = None
        for url in self._read_url_candidates(ref):
            try:
                response = _http_session().get(url, headers=self._headers(), timeout=DEFAULT_TIMEOUT)
                if response.status_code == 404:
                    continue
                response.raise_for_status()
                return self._parse_response(response.json())
            except SecretResolutionError:
                raise
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                continue

        if last_error is not None:
            raise SecretResolutionError(f"Failed to fetch Vault secret '{ref}': {last_error}") from last_error
        raise SecretResolutionError(f"Vault secret '{ref}' not found.")
