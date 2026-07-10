"""Unit tests for LLM/embedding dialog config readers."""
from __future__ import annotations

from app.ui.embedding_dialog import read_embedding_config
from app.ui.llm_provider_dialog import read_llm_config
from app.ui.provider_config_common import (
    ResolvedCredential,
    credential_test_caption,
    describe_runtime_credential,
    infer_default_embedding_provider,
    infer_default_llm_provider,
    resolve_cloud_credential,
    resolve_cloud_credential_for_test_priority,
    resolve_credential_for_test,
)


class TestResolveCredentialForTest:
    def test_vault_when_no_manual(self, monkeypatch):
        monkeypatch.setattr(
            "app.ui.provider_config_common.resolve_cloud_credential_for_test_priority",
            lambda provider, manual_key=None, kind="llm": ResolvedCredential(
                value="sk-vault",
                source="vault",
                vault_path="archguard/openai",
                caption="chave do Vault (`archguard/openai`)",
            ),
        )
        _, source, secret_ref, caption = resolve_credential_for_test(
            "openai",
            manual_key="",
        )
        assert source == "vault"
        assert secret_ref == "archguard/openai"
        assert "Vault" in caption

    def test_manual_priority_over_vault(self, monkeypatch):
        monkeypatch.setattr(
            "app.ui.provider_config_common.resolve_cloud_credential_for_test_priority",
            lambda provider, manual_key=None, kind="llm": ResolvedCredential(
                value=manual_key,
                source="manual",
                caption="chave do campo manual (sessão)",
            ),
        )
        _, source, secret_ref, caption = resolve_credential_for_test(
            "openai",
            manual_key="sk-manual",
        )
        assert source == "manual"
        assert secret_ref is None
        assert "campo manual" in caption

    def test_env_fallback_unconfigured(self, monkeypatch):
        monkeypatch.setattr(
            "app.ui.provider_config_common.resolve_cloud_credential_for_test_priority",
            lambda provider, manual_key=None, kind="llm": ResolvedCredential(
                value=None,
                source="none",
                caption="variável `OPENAI_API_KEY` no `.env` (não configurada)",
            ),
        )
        _, source, secret_ref, caption = resolve_credential_for_test(
            "openai",
            manual_key="",
        )
        assert source == "manual"
        assert secret_ref is None
        assert "OPENAI_API_KEY" in caption


class TestCredentialTestCaption:
    def test_env_source_caption(self, monkeypatch):
        monkeypatch.setattr("app.ui.provider_config_common.is_vault_enabled", lambda: True)
        monkeypatch.setattr("app.ui.provider_config_common.check_vault_health", lambda: True)
        monkeypatch.setattr("app.ui.provider_config_common.vault_has_credential", lambda _p: False)
        monkeypatch.setattr(
            "app.ui.provider_config_common.resolve_cloud_credential_for_test_priority",
            lambda provider, manual_key=None, kind="llm": ResolvedCredential(
                value="sk-env",
                source="env",
                caption="chave de `OPENAI_API_KEY` no `.env`",
            ),
        )
        monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
        caption = credential_test_caption(kind="llm", provider="openai")
        assert "**Teste usará:** chave de `OPENAI_API_KEY` no `.env`" in caption
        assert "sem chave" in caption

    def test_vault_source_caption(self, monkeypatch):
        monkeypatch.setattr("app.ui.provider_config_common.is_vault_enabled", lambda: True)
        monkeypatch.setattr("app.ui.provider_config_common.check_vault_health", lambda: True)
        monkeypatch.setattr("app.ui.provider_config_common.vault_has_credential", lambda _p: True)
        monkeypatch.setattr(
            "app.ui.provider_config_common.resolve_cloud_credential_for_test_priority",
            lambda provider, manual_key=None, kind="llm": ResolvedCredential(
                value="sk-vault",
                source="vault",
                vault_path="archguard/openai",
                caption="chave do Vault (`archguard/openai`)",
            ),
        )
        caption = credential_test_caption(kind="llm", provider="openai")
        assert "credencial encontrada" in caption
        assert "**Teste usará:** chave do Vault" in caption
        assert "Vault**" in caption


class TestResolveCredentialForTestPriority:
    def test_manual_beats_env(self, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
        monkeypatch.setattr("app.secrets.resolver.is_vault_enabled", lambda: False)
        resolved = resolve_cloud_credential_for_test_priority(
            "openai",
            manual_key="sk-manual",
            kind="llm",
        )
        assert resolved.source == "manual"
        assert resolved.value == "sk-manual"

    def test_env_when_no_manual_or_vault(self, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
        monkeypatch.setattr("app.secrets.resolver.is_vault_enabled", lambda: False)
        resolved = resolve_cloud_credential_for_test_priority(
            "openai",
            manual_key="",
            kind="llm",
        )
        assert resolved.source == "env"
        assert resolved.value == "sk-env"


class TestDescribeRuntimeCredential:
    def test_vault_active(self, monkeypatch):
        monkeypatch.setattr(
            "app.ui.provider_config_common.resolve_cloud_credential",
            lambda provider, manual_key=None, kind="llm": ResolvedCredential(
                value="sk-vault",
                source="vault",
                vault_path="archguard/openai",
                caption="Vault",
            ),
        )
        status = describe_runtime_credential(kind="llm", provider="openai")
        assert status.source == "vault"
        assert status.configured is True
        assert "Vault" in status.label

    def test_manual_when_no_vault(self, monkeypatch):
        monkeypatch.setattr(
            "app.ui.provider_config_common.resolve_cloud_credential",
            lambda provider, manual_key=None, kind="llm": ResolvedCredential(
                value="sk-test",
                source="manual",
                caption="manual",
            ),
        )
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        status = describe_runtime_credential(kind="llm", provider="openai")
        assert status.source == "manual"
        assert "manual" in status.label

    def test_env_fallback(self, monkeypatch):
        monkeypatch.setattr(
            "app.ui.provider_config_common.resolve_cloud_credential",
            lambda provider, manual_key=None, kind="llm": ResolvedCredential(
                value="sk-env",
                source="env",
                caption="env",
            ),
        )
        status = describe_runtime_credential(kind="embedding", provider="openai")
        assert status.source == "env"
        assert status.configured is True

    def test_not_configured(self, monkeypatch):
        monkeypatch.setattr(
            "app.ui.provider_config_common.resolve_cloud_credential",
            lambda provider, manual_key=None, kind="llm": ResolvedCredential(
                value=None,
                source="none",
                caption="none",
            ),
        )
        status = describe_runtime_credential(kind="llm", provider="anthropic")
        assert status.configured is False
        assert "não configurada" in status.label


class TestResolveCloudCredentialVaultFirst:
    def test_vault_before_manual(self, monkeypatch, mocker):
        monkeypatch.setenv("VAULT_ADDR", "http://vault:8200")
        monkeypatch.setenv("VAULT_TOKEN", "tok")
        mock_backend = mocker.patch("app.secrets.resolver.VaultSecretBackend")
        mock_backend.return_value.get.side_effect = lambda path: (
            "sk-primary" if path.endswith("/primary") else "sk-default"
        )

        resolved = resolve_cloud_credential("openai", manual_key="sk-manual", kind="llm")
        assert resolved.value == "sk-primary"
        assert resolved.source == "vault"
        assert resolved.vault_path == "archguard/openai/primary"


class TestReadLlmConfig:
    def test_openai_manual_token_kept_for_fallback(self, monkeypatch):
        monkeypatch.setattr(
            "app.ui.llm_provider_dialog.resolve_cloud_credential",
            lambda provider, manual_key=None, kind="llm": ResolvedCredential(
                value="sk-vault",
                source="vault",
                vault_path="archguard/openai",
            ),
        )
        cfg = read_llm_config(
            "openai",
            state={
                "llm_openai_model": "gpt-4o",
                "llm_openai_token": "sk-test",
            },
        )
        assert cfg["llm_chat_model"] == "gpt-4o"
        assert cfg["secret_source"] == "vault"
        assert cfg["api_key"] == "sk-test"

    def test_ollama_host_and_model(self):
        cfg = read_llm_config(
            "ollama",
            state={
                "llm_ollama_host": "http://localhost:11434",
                "llm_ollama_model": "llama3.1",
            },
        )
        assert cfg["base_url"] == "http://localhost:11434"
        assert cfg["llm_chat_model"] == "llama3.1"

    def test_bedrock_region(self):
        cfg = read_llm_config(
            "bedrock",
            state={
                "llm_bedrock_model": "us.anthropic.claude-3-5-haiku-20241022-v1:0",
                "llm_bedrock_region": "us-west-2",
            },
        )
        assert cfg["aws_region"] == "us-west-2"


class TestProviderDefaults:
    def _mock_vault_presence(self, monkeypatch, presence: dict[str, bool]) -> None:
        monkeypatch.setattr("app.ui.provider_config_common.is_vault_enabled", lambda: True)
        monkeypatch.setattr(
            "app.ui.provider_config_common.get_vault_cloud_presence",
            lambda *, force=False: presence,
        )

    def test_llm_vault_openai_wins_over_local_default(self, monkeypatch):
        self._mock_vault_presence(monkeypatch, {"openai": True, "anthropic": False, "bedrock": False})
        for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "AWS_BEARER_TOKEN_BEDROCK"):
            monkeypatch.delenv(key, raising=False)
        assert infer_default_llm_provider() == "openai"

    def test_llm_vault_anthropic_when_only_one(self, monkeypatch):
        self._mock_vault_presence(monkeypatch, {"openai": False, "anthropic": True, "bedrock": False})
        assert infer_default_llm_provider() == "anthropic"

    def test_llm_vault_picks_first_alphabetically_when_many(self, monkeypatch):
        self._mock_vault_presence(monkeypatch, {"openai": True, "anthropic": True, "bedrock": True})
        assert infer_default_llm_provider() == "anthropic"

    def test_llm_local_fallback_without_vault(self, monkeypatch):
        self._mock_vault_presence(monkeypatch, {"openai": False, "anthropic": False, "bedrock": False})
        monkeypatch.setattr("app.ui.provider_config_common.is_vault_enabled", lambda: False)
        monkeypatch.setattr("app.ui.provider_config_common.is_local", lambda: True)
        for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "AWS_BEARER_TOKEN_BEDROCK"):
            monkeypatch.delenv(key, raising=False)
        assert infer_default_llm_provider() == "ollama"

    def test_llm_env_anthropic_over_ollama(self, monkeypatch):
        self._mock_vault_presence(monkeypatch, {"openai": False, "anthropic": False, "bedrock": False})
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant")
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.delenv("AWS_BEARER_TOKEN_BEDROCK", raising=False)
        assert infer_default_llm_provider() == "anthropic"

    def test_embedding_vault_openai(self, monkeypatch):
        self._mock_vault_presence(monkeypatch, {"openai": True, "anthropic": False, "bedrock": False})
        assert infer_default_embedding_provider() == "openai"

    def test_embedding_local_without_vault(self, monkeypatch):
        self._mock_vault_presence(monkeypatch, {"openai": False, "anthropic": False, "bedrock": False})
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.setattr("app.secrets.resolver.is_vault_enabled", lambda: False)
        assert infer_default_embedding_provider() == "local"

    def test_embedding_openai_from_env(self, monkeypatch):
        self._mock_vault_presence(monkeypatch, {"openai": False, "anthropic": False, "bedrock": False})
        monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
        assert infer_default_embedding_provider() == "openai"


class TestReadEmbeddingConfig:
    def test_local_default(self):
        cfg = read_embedding_config("local", state={"emb_local_model": "all-MiniLM-L6-v2"})
        assert cfg["embedding_mode"] == "local"
        assert cfg["embedding_provider_name"] == "local"
        assert cfg["embedding_model"] == "all-MiniLM-L6-v2"

    def test_ollama_host(self):
        cfg = read_embedding_config(
            "ollama",
            state={
                "emb_ollama_host": "http://127.0.0.1:11434",
                "emb_ollama_model": "nomic-embed-text",
            },
        )
        assert cfg["embedding_mode"] == "provider"
        assert cfg["embedding_base_url"] == "http://127.0.0.1:11434"
        assert cfg["embedding_model"] == "nomic-embed-text"
