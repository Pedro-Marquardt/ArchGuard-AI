"""Resolve credentials: Vault -> manual -> env."""
from __future__ import annotations

import os
from typing import Literal, Optional

from loguru import logger

from .base import SecretResolutionError
from .vault_secrets import VaultSecretBackend, is_vault_enabled

SecretResolutionSource = Literal["vault", "manual", "env", "none"]


def resolve_secret(
    *,
    manual_value: Optional[str] = None,
    secret_ref: Optional[str] = None,
    secret_refs: Optional[list[str]] = None,
    secret_arn: Optional[str] = None,
    env_var: Optional[str] = None,
    region: Optional[str] = None,
) -> Optional[str]:
    """Return the first non-empty credential found in priority order.

    Priority: Vault path(s) -> manual sidebar value -> env var.
    ``secret_arn`` is a backward-compatible alias for ``secret_ref``.
    """
    value, _, _ = resolve_secret_with_meta(
        manual_value=manual_value,
        secret_ref=secret_ref,
        secret_refs=secret_refs,
        secret_arn=secret_arn,
        env_var=env_var,
        region=region,
    )
    return value


def resolve_secret_with_meta(
    *,
    manual_value: Optional[str] = None,
    secret_ref: Optional[str] = None,
    secret_refs: Optional[list[str]] = None,
    secret_arn: Optional[str] = None,
    env_var: Optional[str] = None,
    region: Optional[str] = None,
) -> tuple[Optional[str], SecretResolutionSource, Optional[str]]:
    """Like ``resolve_secret`` but also returns (source, vault_path_used)."""
    _ = region
    refs: list[str] = []
    single = (secret_ref or secret_arn or "").strip()
    if single:
        refs.append(single)
    for ref in secret_refs or []:
        ref = ref.strip()
        if ref and ref not in refs:
            refs.append(ref)

    if refs and is_vault_enabled():
        backend = VaultSecretBackend()
        for ref in refs:
            try:
                value = backend.get(ref)
                if value:
                    logger.debug(f"Secret resolvido via Vault (path={ref}).")
                    return value, "vault", ref
            except SecretResolutionError as exc:
                logger.warning(f"Falha ao resolver secret via Vault ({ref}): {exc}; tentando próximo.")

    manual = (manual_value or "").strip()
    if manual:
        return manual, "manual", None

    if env_var:
        env_value = (os.environ.get(env_var) or "").strip()
        if env_value:
            return env_value, "env", None

    return None, "none", None
