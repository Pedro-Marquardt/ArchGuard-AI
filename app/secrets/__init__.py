"""Pluggable secret resolution (Vault local + fallback manual/env)."""

from .resolver import resolve_secret, resolve_secret_with_meta
from .vault_secrets import (
    check_vault_health,
    default_vault_path,
    delete_secret,
    get_first_vault_credential,
    is_vault_enabled,
    store_secret,
    vault_has_credential,
    vault_paths_for_provider,
)

__all__ = [
    "check_vault_health",
    "default_vault_path",
    "delete_secret",
    "get_first_vault_credential",
    "is_vault_enabled",
    "resolve_secret",
    "resolve_secret_with_meta",
    "store_secret",
    "vault_has_credential",
    "vault_paths_for_provider",
]
