"""Shared helpers for provider configuration dialogs."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Callable, Literal, Mapping, Optional

import streamlit as st
from loguru import logger

from ..config import is_local
from ..secrets import default_vault_path, is_vault_enabled, resolve_secret_with_meta, vault_paths_for_provider
from ..secrets.base import SecretResolutionError
from ..secrets.vault_secrets import (
    VaultSecretBackend,
    check_vault_health,
    credential_field_for_provider,
    delete_secret,
    probe_vault_cloud_presence,
    store_secret,
)

SecretSource = Literal["manual", "vault"]
CredentialSource = Literal["vault", "manual", "env", "local", "none"]
CredentialStatusLevel = Literal["ok", "warn", "neutral"]


@dataclass(frozen=True)
class CredentialStatus:
    source: CredentialSource
    label: str
    configured: bool
    level: CredentialStatusLevel


def _session_manual_token(kind: Literal["llm", "embedding"], provider: str) -> Optional[str]:
    if provider in LOCAL_PROVIDERS or provider == "local":
        return None
    if kind == "llm":
        raw = st.session_state.get(f"llm_{provider}_token")
    elif provider == "openai":
        raw = st.session_state.get("emb_openai_token")
    else:
        return None
    if not raw:
        return None
    text = str(raw).strip()
    return text or None


@dataclass(frozen=True)
class ResolvedCredential:
    value: Optional[str]
    source: CredentialSource
    vault_path: Optional[str] = None
    caption: str = ""

    @property
    def configured(self) -> bool:
        return bool(self.value)


def mark_credential_verified(
    *,
    kind: Literal["llm", "embedding"],
    provider: str,
    source: CredentialSource,
) -> None:
    st.session_state[f"credential_source_{kind}_{provider}"] = source
    st.session_state[f"credential_verified_{kind}_{provider}"] = True


def clear_provider_credential_state(
    *,
    kind: Literal["llm", "embedding"],
    provider: str,
) -> None:
    """Drop session flags and manual token fields for a provider."""
    for suffix in (
        f"credential_source_{kind}_{provider}",
        f"credential_verified_{kind}_{provider}",
        f"conn_status_{kind}_{provider}",
    ):
        st.session_state.pop(suffix, None)
    if kind == "llm" and provider in CLOUD_PROVIDERS:
        st.session_state.pop(f"llm_{provider}_token", None)
    if kind == "embedding" and provider == "openai":
        st.session_state.pop("emb_openai_token", None)


def _credential_source_label(source: CredentialSource, *, vault_path: Optional[str] = None) -> str:
    if source == "vault" and vault_path:
        return f"**Vault** (`{vault_path}`)"
    if source == "manual":
        return "**campo manual** (sessão)"
    if source == "env":
        return "**`.env`**"
    return ""


def _source_caption_short(
    source: CredentialSource,
    *,
    vault_path: Optional[str] = None,
    env_var: Optional[str] = None,
) -> str:
    """Human label for a credential source (no leading 'Credencial:')."""
    if source == "vault" and vault_path:
        return f"chave do Vault (`{vault_path}`)"
    if source == "manual":
        return "chave do campo manual (sessão)"
    if source == "env" and env_var:
        return f"chave de `{env_var}` no `.env`"
    if env_var:
        return f"variável `{env_var}` no `.env` (não configurada)"
    return "credencial não configurada"


def resolve_cloud_credential(
    provider: str,
    *,
    manual_key: Optional[str] = None,
    kind: Literal["llm", "embedding"] = "llm",
) -> ResolvedCredential:
    """Unified Vault-first resolution: Vault paths (ordered) → manual → env."""
    if provider == "local":
        return ResolvedCredential(value=None, source="local", caption="Modo local")

    if provider in LOCAL_PROVIDERS:
        host_key = f"llm_{provider}_host" if kind == "llm" else f"emb_{provider}_host"
        host = str(st.session_state.get(host_key, "")).strip()
        if host:
            return ResolvedCredential(
                value=host,
                source="local",
                caption=f"Endpoint `{host}`",
            )
        return ResolvedCredential(value=None, source="none", caption="Endpoint não configurado")

    env_var = _PROVIDER_ENV_KEYS.get(provider, f"{provider.upper()}_API_KEY")
    vault_paths = vault_paths_for_provider(provider) if provider in CLOUD_PROVIDERS else []
    value, source, vault_path = resolve_secret_with_meta(
        manual_value=manual_key,
        secret_refs=vault_paths,
        env_var=env_var,
    )

    if source == "vault" and vault_path:
        caption = f"Credencial: Vault (`{vault_path}`)"
    elif source == "manual":
        caption = "Credencial: campo manual (sessão)"
    elif source == "env":
        caption = f"Credencial: `.env` (`{env_var}`)"
    else:
        caption = "Credencial não configurada"

    cred_source: CredentialSource = source if source in ("vault", "manual", "env") else "none"
    return ResolvedCredential(value=value, source=cred_source, vault_path=vault_path, caption=caption)


def resolve_cloud_credential_for_test_priority(
    provider: str,
    *,
    manual_key: Optional[str] = None,
    kind: Literal["llm", "embedding"] = "llm",
) -> ResolvedCredential:
    """Resolve credential for connection tests: manual → Vault → .env."""
    if provider == "local":
        return ResolvedCredential(value=None, source="local", caption="modelo sentence-transformers local")

    if provider in LOCAL_PROVIDERS:
        host_key = f"llm_{provider}_host" if kind == "llm" else f"emb_{provider}_host"
        host = str(st.session_state.get(host_key, "")).strip()
        if host:
            return ResolvedCredential(
                value=host,
                source="local",
                caption=f"endpoint `{host}`",
            )
        return ResolvedCredential(value=None, source="none", caption="endpoint não configurado")

    env_var = _PROVIDER_ENV_KEYS.get(provider, f"{provider.upper()}_API_KEY")
    manual = (manual_key or "").strip()
    if manual:
        return ResolvedCredential(
            value=manual,
            source="manual",
            caption=_source_caption_short("manual"),
        )

    vault_paths = vault_paths_for_provider(provider) if provider in CLOUD_PROVIDERS else []
    value, source, vault_path = resolve_secret_with_meta(
        manual_value=None,
        secret_refs=vault_paths,
        env_var=env_var,
    )
    cred_source: CredentialSource = source if source in ("vault", "manual", "env") else "none"
    caption = _source_caption_short(cred_source, vault_path=vault_path, env_var=env_var)
    return ResolvedCredential(value=value, source=cred_source, vault_path=vault_path, caption=caption)


def describe_runtime_credential(
    *,
    kind: Literal["llm", "embedding"],
    provider: str,
) -> CredentialStatus:
    """Effective credential via unified resolver (Vault-first)."""
    configure_hint = "Configurar LLM" if kind == "llm" else "Configurar Embeddings"

    if provider == "local":
        return CredentialStatus(
            source="local",
            label="Modo local — sem chave de API",
            configured=True,
            level="neutral",
        )

    if provider in LOCAL_PROVIDERS:
        resolved = resolve_cloud_credential(provider, kind=kind)
        if resolved.configured:
            return CredentialStatus(
                source="local",
                label=f"Endpoint ativo: `{resolved.value}`",
                configured=True,
                level="ok",
            )
        return CredentialStatus(
            source="none",
            label=f"Endpoint não configurado — abra **{configure_hint}**",
            configured=False,
            level="warn",
        )

    manual = _session_manual_token(kind, provider)
    resolved = resolve_cloud_credential(provider, manual_key=manual, kind=kind)
    conn = st.session_state.get(f"conn_status_{kind}_{provider}")
    conn_ok = isinstance(conn, dict) and conn.get("ok")
    conn_failed = isinstance(conn, dict) and conn.get("ok") is False

    if not resolved.configured:
        return CredentialStatus(
            source="none",
            label=f"Credencial não configurada — abra **{configure_hint}**",
            configured=False,
            level="warn",
        )

    src_label = _credential_source_label(resolved.source, vault_path=resolved.vault_path)
    if conn_ok:
        label = f"Credencial ativa: {src_label} — teste de conexão OK"
        level: CredentialStatusLevel = "ok"
    elif conn_failed:
        msg = str(conn.get("message", "falhou"))[:120]
        label = f"Credencial em {src_label} — teste de conexão falhou ({msg})"
        level = "warn"
    else:
        label = f"Credencial configurada: {src_label} (não testada nesta sessão)"
        level = "ok"

    return CredentialStatus(
        source=resolved.source,
        label=label,
        configured=True,
        level=level,
    )


def render_credential_status(
    *,
    kind: Literal["llm", "embedding"],
    provider: str,
    sidebar: bool = False,
) -> CredentialStatus:
    """Show credential source summary outside the modal."""
    status = describe_runtime_credential(kind=kind, provider=provider)
    conn = st.session_state.get(f"conn_status_{kind}_{provider}")
    if status.configured and provider not in LOCAL_PROVIDERS and provider != "local":
        if not isinstance(conn, dict):
            return status

    target = st.sidebar if sidebar else st
    icons = {
        "vault": "🔐",
        "manual": "✏️",
        "env": "📄",
        "local": "🖥️",
        "none": "⚠️",
    }
    line = f"{icons.get(status.source, '')} {status.label}".strip()
    if status.level == "warn":
        target.warning(line)
    elif status.level == "ok":
        target.success(line)
    else:
        target.info(line)
    return status


CLOUD_PROVIDERS = frozenset({"openai", "anthropic", "bedrock"})
LOCAL_PROVIDERS = frozenset({"ollama", "lmstudio"})

# Stable scan order (alphabetical); any configured cloud provider is accepted.
_LLM_VAULT_CANDIDATES: tuple[str, ...] = tuple(sorted(CLOUD_PROVIDERS))
_EMBEDDING_SYNC_CANDIDATES: tuple[str, ...] = ("openai", "ollama", "lmstudio")
_VAULT_PRESENCE_CACHE_KEY = "_vault_cloud_presence_cache"
_VAULT_PRESENCE_WARMED_KEY = "_vault_presence_cache_warmed"
_VAULT_PRESENCE_TTL_SEC = 30.0

_PROVIDER_ENV_KEYS = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "bedrock": "AWS_BEARER_TOKEN_BEDROCK",
}


def invalidate_vault_provider_cache() -> None:
    st.session_state.pop(_VAULT_PRESENCE_CACHE_KEY, None)
    st.session_state.pop(_VAULT_PRESENCE_WARMED_KEY, None)


def get_vault_cloud_presence(*, force: bool = False) -> dict[str, bool]:
    """Cached Vault presence map — one batch probe per TTL to avoid HTTP storms."""
    if not force and not st.session_state.get(_VAULT_PRESENCE_WARMED_KEY):
        force = True
        st.session_state[_VAULT_PRESENCE_WARMED_KEY] = True

    if not force:
        cached = st.session_state.get(_VAULT_PRESENCE_CACHE_KEY)
        if isinstance(cached, dict):
            age = time.monotonic() - float(cached.get("at", 0))
            if age < _VAULT_PRESENCE_TTL_SEC:
                return dict(cached["data"])

    data = probe_vault_cloud_presence(sorted(CLOUD_PROVIDERS))
    st.session_state[_VAULT_PRESENCE_CACHE_KEY] = {"at": time.monotonic(), "data": data}
    return data


def first_vault_configured_provider(candidates: tuple[str, ...] | list[str]) -> Optional[str]:
    """Return the first candidate that has a credential in Vault."""
    if not is_vault_enabled():
        return None
    presence = get_vault_cloud_presence()
    for provider in candidates:
        if presence.get(provider):
            return provider
    return None


def _cloud_llm_configured(provider: str) -> bool:
    """Vault, `.env` or manual session token for a cloud LLM provider."""
    if provider not in CLOUD_PROVIDERS:
        return False
    if get_vault_cloud_presence().get(provider):
        return True
    env_var = _PROVIDER_ENV_KEYS.get(provider)
    if env_var and (os.environ.get(env_var) or "").strip():
        return True
    manual = st.session_state.get(f"llm_{provider}_token")
    return bool(str(manual or "").strip())


def first_configured_cloud_llm_provider() -> Optional[str]:
    """First cloud LLM provider with Vault/env/manual credentials."""
    for provider in sorted(CLOUD_PROVIDERS):
        if _cloud_llm_configured(provider):
            return provider
    return None


def _llm_label_to_provider(label: str) -> Optional[str]:
    from ..llm.model_catalog import LLM_PROVIDER_LABELS

    mapping = {v: k for k, v in LLM_PROVIDER_LABELS.items()}
    return mapping.get(str(label))


def _embedding_provider_configured(provider: str) -> bool:
    """True when an embedding provider has Vault, env or session host configured."""
    if provider in CLOUD_PROVIDERS:
        if get_vault_cloud_presence().get(provider):
            return True
        manual = _session_manual_token("embedding", provider)
        return resolve_cloud_credential(provider, manual_key=manual, kind="embedding").configured

    if provider in LOCAL_PROVIDERS:
        host = st.session_state.get(f"emb_{provider}_host")
        return bool(str(host or "").strip())

    return False


def infer_default_llm_provider() -> str:
    """Cloud credentials (Vault/env) beat local Ollama default."""
    cloud_pick = first_configured_cloud_llm_provider()
    if cloud_pick:
        return cloud_pick
    if is_local():
        return "ollama"
    return "openai"


def infer_default_embedding_provider() -> str:
    """Pick first embedding provider with credentials (Vault/env/host), else local."""
    for provider in _EMBEDDING_SYNC_CANDIDATES:
        if _embedding_provider_configured(provider):
            return provider
    return "local"


def _configured_embedding_provider_label() -> Optional[str]:
    from ..llm.model_catalog import EMBEDDING_PROVIDER_LABELS

    for provider in _EMBEDDING_SYNC_CANDIDATES:
        if _embedding_provider_configured(provider):
            return EMBEDDING_PROVIDER_LABELS[provider]
    return None


def sync_llm_provider_label_from_vault() -> None:
    """Prefer cloud LLM when Vault/env has credentials; avoid stale Ollama default."""
    from ..llm.model_catalog import LLM_PROVIDER_LABELS

    cloud_pick = first_configured_cloud_llm_provider()
    current_label = st.session_state.get("sidebar_llm_provider_label")
    current_provider = _llm_label_to_provider(str(current_label)) if current_label else None

    if cloud_pick:
        label = LLM_PROVIDER_LABELS[cloud_pick]
        if current_provider in LOCAL_PROVIDERS or not current_label:
            if current_label != label:
                st.session_state["sidebar_llm_provider_label"] = label
        return

    if "sidebar_llm_provider_label" not in st.session_state:
        provider = infer_default_llm_provider()
        st.session_state["sidebar_llm_provider_label"] = LLM_PROVIDER_LABELS[provider]


def sync_embedding_provider_label_from_vault() -> None:
    """Align embedding selectbox with the first configured provider (only if changed)."""
    from ..llm.model_catalog import EMBEDDING_PROVIDER_LABELS

    label = _configured_embedding_provider_label()
    if label:
        if st.session_state.get("rag_embedding_provider_label") != label:
            st.session_state["rag_embedding_provider_label"] = label
        return
    if "rag_embedding_provider_label" not in st.session_state:
        provider = infer_default_embedding_provider()
        st.session_state["rag_embedding_provider_label"] = EMBEDDING_PROVIDER_LABELS[provider]


# Backward-compatible aliases
ensure_initial_llm_provider_label = sync_llm_provider_label_from_vault
ensure_initial_embedding_provider_label = sync_embedding_provider_label_from_vault

_CLOUD_LABELS = {
    "openai": "ChatGPT (OpenAI)",
    "anthropic": "Claude (Anthropic)",
    "bedrock": "AWS Bedrock",
}


def vault_has_credential(provider: str) -> bool:
    return bool(get_vault_cloud_presence().get(provider))


def resolve_credential_source(
    provider: str,
    *,
    manual_key: Optional[str],
    state: Mapping[str, object] | None = None,
) -> tuple[Optional[str], SecretSource, Optional[str]]:
    """Derive config fields; manual key kept for Vault fallback."""
    _ = state
    if provider in LOCAL_PROVIDERS:
        return manual_key or None, "manual", None

    resolved = resolve_cloud_credential(provider, manual_key=manual_key, kind="llm")
    if resolved.source == "vault":
        return manual_key, "vault", resolved.vault_path
    return manual_key, "manual", None


def resolve_credential_for_test(
    provider: str,
    *,
    manual_key: Optional[str],
) -> tuple[Optional[str], SecretSource, Optional[str], str]:
    """Pick credential source for connection test (manual → Vault → .env)."""
    if provider in LOCAL_PROVIDERS:
        return manual_key or None, "manual", None, "Testando: endpoint configurado"

    resolved = resolve_cloud_credential_for_test_priority(
        provider,
        manual_key=manual_key,
        kind="llm",
    )
    caption = f"Testando: {resolved.caption}"
    if not resolved.configured:
        return None, "manual", None, caption
    if resolved.source == "vault":
        return None, "vault", resolved.vault_path, caption
    if resolved.source == "manual":
        return resolved.value, "manual", None, caption
    return None, "manual", None, caption


def resolve_cloud_credential_for_test(
    provider: str,
    *,
    manual_key: Optional[str],
    kind: Literal["llm", "embedding"] = "llm",
) -> tuple[Optional[str], str]:
    """Resolve cloud credential for test + human caption (manual → Vault → .env)."""
    resolved = resolve_cloud_credential_for_test_priority(
        provider,
        manual_key=manual_key,
        kind=kind,
    )
    return resolved.value, f"Testando: {resolved.caption}"


def credential_test_caption(
    *,
    kind: Literal["llm", "embedding"],
    provider: str,
) -> str:
    """Markdown explaining Vault status and which credential the connection test will use."""
    manual = _session_manual_token(kind, provider)
    resolved = resolve_cloud_credential_for_test_priority(
        provider,
        manual_key=manual,
        kind=kind,
    )

    if provider in LOCAL_PROVIDERS or provider == "local":
        return f"**Teste usará:** {resolved.caption}"

    env_var = _PROVIDER_ENV_KEYS.get(provider, f"{provider.upper()}_API_KEY")
    vault_configured = provider in CLOUD_PROVIDERS and vault_has_credential(provider)
    parts: list[str] = []

    if is_vault_enabled():
        if check_vault_health():
            if vault_configured:
                path = vault_paths_for_provider(provider)[0]
                parts.append(f"🔐 **Vault:** credencial encontrada (`{path}` …)")
            else:
                parts.append("🔐 **Vault:** conectado, **sem chave** deste provider")
        else:
            parts.append("🔐 **Vault:** indisponível")

    parts.append(f"**Teste usará:** {resolved.caption}")

    if resolved.source == "vault":
        parts.append(
            "✓ Com esta configuração o teste e a análise usam a chave do **Vault** "
            "(a menos que o campo manual acima esteja preenchido)."
        )
    elif resolved.source == "manual":
        parts.append(
            "_O campo manual tem prioridade no teste. Limpe-o para testar Vault ou `.env`._"
        )
    elif resolved.source == "env":
        if vault_configured:
            parts.append(
                "⚠️ Vault aparece configurado, mas a leitura falhou — salve a chave de novo."
            )
        elif (os.environ.get(env_var) or "").strip():
            parts.append(
                f"_O `.env` (`{env_var}`) só entra porque o Vault está vazio. "
                "Use **Salvar no Vault** para passar a usar o Vault._"
            )

    return "\n\n".join(parts)


def render_vault_block(
    provider: str,
    *,
    key_prefix: str,
    kind: Literal["llm", "embedding"],
) -> None:
    """Vault status + save/delete for a single cloud provider."""
    label = _CLOUD_LABELS.get(provider, provider)
    path = default_vault_path(provider)
    field = credential_field_for_provider(provider)
    input_key = f"{key_prefix}_vault_input_{provider}"
    clear_flag = f"{key_prefix}_vault_clear_{provider}"
    flash_key = f"{key_prefix}_vault_flash_{provider}"

    flash = st.session_state.pop(flash_key, None)
    if flash:
        st.success(flash)

    if st.session_state.pop(clear_flag, False):
        st.session_state[input_key] = ""

    if not is_vault_enabled():
        st.caption("Vault não configurado — use chave de sessão ou `.env`.")
        return

    if check_vault_health():
        st.caption("Vault: **conectado**")
    else:
        st.warning("Vault indisponível. Suba com `./scripts/docker-up.sh`.")

    configured = vault_has_credential(provider)
    paths = vault_paths_for_provider(provider)
    st.caption(
        f"Paths (ordem): `{paths[0]}`"
        + (f", `{paths[1]}`" if len(paths) > 1 else "")
        + f" — {'configurado' if configured else 'não configurado'}"
    )

    value = st.text_input(
        f"Salvar no Vault ({field})",
        type="password",
        key=input_key,
        placeholder="Cole a chave e clique em Salvar",
    )
    save_col, delete_col = st.columns(2)
    with save_col:
        save_clicked = st.button(
            f"Salvar {label} no Vault",
            key=f"{key_prefix}_vault_save_{provider}",
            use_container_width=True,
        )
    with delete_col:
        delete_clicked = st.button(
            "Excluir do Vault",
            key=f"{key_prefix}_vault_delete_{provider}",
            type="secondary",
            use_container_width=True,
            disabled=not configured,
            help=(
                "Remove a credencial armazenada no Vault"
                if configured
                else "Nenhuma credencial deste provider no Vault"
            ),
        )

    if save_clicked:
        if not value.strip():
            st.warning("Informe a chave antes de salvar.")
        elif not check_vault_health():
            st.error("Vault indisponível.")
        else:
            try:
                store_secret(provider, value.strip())
                invalidate_vault_provider_cache()
                mark_credential_verified(kind=kind, provider=provider, source="vault")
                st.session_state[clear_flag] = True
                st.session_state[flash_key] = f"{label} salvo em `{path}`."
                st.rerun()
            except SecretResolutionError as exc:
                st.error(str(exc))

    if delete_clicked and configured:
        if not check_vault_health():
            st.error("Vault indisponível.")
        else:
            try:
                deleted = delete_secret(provider)
                invalidate_vault_provider_cache()
                clear_provider_credential_state(kind=kind, provider=provider)
                st.session_state[clear_flag] = True
                removed = ", ".join(f"`{p}`" for p in deleted) if deleted else f"`{path}`"
                st.session_state[flash_key] = f"Credencial {label} removida do Vault ({removed})."
                st.rerun()
            except SecretResolutionError as exc:
                st.error(str(exc))


def render_session_token_field(
    provider: str,
    *,
    key: str,
    label: str | None = None,
) -> None:
    env_var = _PROVIDER_ENV_KEYS.get(provider, f"{provider.upper()}_API_KEY")
    display = label or (
        "Bedrock token" if provider == "bedrock" else f"{_CLOUD_LABELS.get(provider, provider)} API Key"
    )
    st.text_input(
        display,
        type="password",
        key=key,
        help=f"Sessão atual — ou `{env_var}` no `.env`, ou Vault acima.",
    )


def _manual_token_for_test(kind: Literal["llm", "embedding"], provider: str) -> Optional[str]:
    return _session_manual_token(kind, provider)


def render_connection_test(
    *,
    kind: Literal["llm", "embedding"],
    provider: str,
    read_config: Callable[[str], dict],
) -> None:
    """Run a connectivity check and show result in the modal."""
    from .provider_connection_test import test_embedding_connection, test_llm_connection

    st.divider()
    status_key = f"conn_status_{kind}_{provider}"
    st.markdown(credential_test_caption(kind=kind, provider=provider))

    test_clicked = st.button("Testar conexão", key=f"test_conn_{kind}_{provider}", type="primary")
    if test_clicked:
        cfg = read_config(provider)
        manual = _manual_token_for_test(kind, provider)
        if manual is not None:
            if kind == "llm":
                cfg = {**cfg, "manual_token_for_test": manual}
            elif provider == "openai":
                cfg = {**cfg, "manual_token_for_test": manual}
        resolved_for_test = resolve_cloud_credential_for_test_priority(
            provider,
            manual_key=manual,
            kind=kind,
        )
        with st.spinner("Testando conexão..."):
            if kind == "llm":
                ok, msg = test_llm_connection(provider, cfg)
            else:
                ok, msg = test_embedding_connection(provider, cfg)
        origin = _source_caption_short(
            resolved_for_test.source,
            vault_path=resolved_for_test.vault_path,
            env_var=_PROVIDER_ENV_KEYS.get(provider),
        )
        st.session_state[status_key] = {
            "ok": ok,
            "message": msg,
            "source": resolved_for_test.source,
            "origin": origin,
        }
        if ok:
            manual = _manual_token_for_test(kind, provider)
            resolved = resolve_cloud_credential_for_test_priority(
                provider,
                manual_key=manual,
                kind=kind,
            )
            if resolved.configured:
                mark_credential_verified(kind=kind, provider=provider, source=resolved.source)
            st.success(f"{msg}\n\n**Origem:** {origin}")
        else:
            st.error(msg)


__all__ = [
    "CLOUD_PROVIDERS",
    "LOCAL_PROVIDERS",
    "CredentialStatus",
    "ResolvedCredential",
    "SecretSource",
    "clear_provider_credential_state",
    "describe_runtime_credential",
    "ensure_initial_embedding_provider_label",
    "ensure_initial_llm_provider_label",
    "sync_embedding_provider_label_from_vault",
    "sync_llm_provider_label_from_vault",
    "get_vault_cloud_presence",
    "invalidate_vault_provider_cache",
    "infer_default_embedding_provider",
    "infer_default_llm_provider",
    "mark_credential_verified",
    "render_connection_test",
    "render_credential_status",
    "render_session_token_field",
    "render_vault_block",
    "resolve_cloud_credential",
    "resolve_cloud_credential_for_test",
    "resolve_cloud_credential_for_test_priority",
    "resolve_credential_for_test",
    "resolve_credential_source",
    "vault_has_credential",
]
