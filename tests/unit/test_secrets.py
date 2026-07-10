"""Unit tests for app.secrets (resolver + Vault backend)."""
from __future__ import annotations

import pytest

from app.secrets.base import SecretResolutionError
from app.secrets.resolver import resolve_secret, resolve_secret_with_meta
from app.secrets.vault_secrets import (
    VaultSecretBackend,
    default_vault_path,
    delete_secret,
    store_secret,
    vault_paths_for_provider,
)


class TestResolveSecret:
    def test_vault_used_when_ref_set(self, monkeypatch, mocker):
        monkeypatch.setenv("VAULT_ADDR", "http://vault:8200")
        monkeypatch.setenv("VAULT_TOKEN", "dev-token")
        mock_backend = mocker.patch("app.secrets.resolver.VaultSecretBackend")
        mock_backend.return_value.get.return_value = "sk-from-vault"

        result = resolve_secret(
            manual_value=None,
            secret_ref="archguard/openai",
            env_var="OPENAI_API_KEY",
        )

        assert result == "sk-from-vault"
        mock_backend.return_value.get.assert_called_once_with("archguard/openai")

    def test_manual_after_vault_failure(self, monkeypatch, mocker):
        monkeypatch.setenv("VAULT_ADDR", "http://vault:8200")
        monkeypatch.setenv("VAULT_TOKEN", "dev-token")
        mock_backend = mocker.patch("app.secrets.resolver.VaultSecretBackend")
        mock_backend.return_value.get.side_effect = SecretResolutionError("boom")

        value, source, _path = resolve_secret_with_meta(
            manual_value="sk-manual",
            secret_refs=["archguard/openai"],
        )

        assert value == "sk-manual"
        assert source == "manual"

    def test_vault_multi_path_first_wins(self, monkeypatch, mocker):
        monkeypatch.setenv("VAULT_ADDR", "http://vault:8200")
        monkeypatch.setenv("VAULT_TOKEN", "dev-token")
        mock_backend = mocker.patch("app.secrets.resolver.VaultSecretBackend")

        def _get(path: str) -> str:
            if path.endswith("/primary"):
                return "sk-primary"
            return "sk-default"

        mock_backend.return_value.get.side_effect = _get

        value, source, path = resolve_secret_with_meta(
            manual_value="sk-manual",
            secret_refs=["archguard/openai/primary", "archguard/openai"],
        )

        assert value == "sk-primary"
        assert source == "vault"
        assert path == "archguard/openai/primary"

    def test_env_fallback(self, monkeypatch):
        monkeypatch.delenv("VAULT_ADDR", raising=False)
        monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
        assert resolve_secret(manual_value=None, env_var="OPENAI_API_KEY") == "sk-env"

    def test_vault_skipped_without_addr(self, monkeypatch, mocker):
        monkeypatch.delenv("VAULT_ADDR", raising=False)
        monkeypatch.delenv("VAULT_TOKEN", raising=False)
        monkeypatch.setenv("VAULT_USE_DEV_FALLBACK", "false")
        mock_backend = mocker.patch("app.secrets.resolver.VaultSecretBackend")
        result = resolve_secret(manual_value="sk-manual", secret_ref="archguard/openai")
        assert result == "sk-manual"
        mock_backend.assert_not_called()


class TestVaultSecretBackend:
    def test_default_vault_path(self):
        assert default_vault_path("openai") == "archguard/openai"

    def test_vault_paths_for_provider_order(self):
        paths = vault_paths_for_provider("openai")
        assert paths[0] == "archguard/openai/primary"
        assert paths[1] == "archguard/openai"

    def test_put_posts_kv2_payload(self, monkeypatch, mocker):
        monkeypatch.setenv("VAULT_ADDR", "http://vault:8200")
        monkeypatch.setenv("VAULT_TOKEN", "tok")
        session = mocker.Mock()
        session.post.return_value.raise_for_status = lambda: None
        mocker.patch("app.secrets.vault_secrets._http_session", return_value=session)

        VaultSecretBackend().put("archguard/openai", {"api_key": "sk-test"})

        session.post.assert_called_once()
        url = session.post.call_args[0][0]
        assert url.endswith("/v1/archguard/data/openai")
        assert session.post.call_args[1]["json"] == {"data": {"api_key": "sk-test"}}

    def test_exists_true_on_200(self, monkeypatch, mocker):
        monkeypatch.setenv("VAULT_ADDR", "http://vault:8200")
        monkeypatch.setenv("VAULT_TOKEN", "tok")
        session = mocker.Mock()
        session.get.return_value.status_code = 200
        mocker.patch("app.secrets.vault_secrets._http_session", return_value=session)

        assert VaultSecretBackend().exists("archguard/openai") is True

    def test_get_reads_secret(self, monkeypatch, mocker):
        monkeypatch.setenv("VAULT_ADDR", "http://vault:8200")
        monkeypatch.setenv("VAULT_TOKEN", "tok")
        session = mocker.Mock()
        session.get.return_value.status_code = 200
        session.get.return_value.json.return_value = {"data": {"data": {"api_key": "sk-read"}}}
        session.get.return_value.raise_for_status = lambda: None
        mocker.patch("app.secrets.vault_secrets._http_session", return_value=session)

        assert VaultSecretBackend().get("archguard/openai") == "sk-read"

    def test_store_secret_helper(self, monkeypatch, mocker):
        monkeypatch.setenv("VAULT_ADDR", "http://vault:8200")
        monkeypatch.setenv("VAULT_TOKEN", "tok")
        mock_put = mocker.patch.object(VaultSecretBackend, "put")
        store_secret("bedrock", "token-xyz")
        mock_put.assert_called_once_with("archguard/bedrock", {"bedrock_token": "token-xyz"})

    def test_delete_secret_removes_existing_paths(self, monkeypatch, mocker):
        monkeypatch.setenv("VAULT_ADDR", "http://vault:8200")
        monkeypatch.setenv("VAULT_TOKEN", "tok")
        mock_backend = mocker.patch("app.secrets.vault_secrets.VaultSecretBackend")
        mock_backend.return_value.exists.side_effect = lambda path: path == "archguard/openai"

        deleted = delete_secret("openai")

        assert deleted == ["archguard/openai"]
        mock_backend.return_value.delete.assert_called_once_with("archguard/openai")

    def test_delete_metadata_url(self, monkeypatch, mocker):
        monkeypatch.setenv("VAULT_ADDR", "http://vault:8200")
        monkeypatch.setenv("VAULT_TOKEN", "tok")
        session = mocker.Mock()
        session.delete.return_value.status_code = 204
        mocker.patch("app.secrets.vault_secrets._http_session", return_value=session)

        VaultSecretBackend().delete("archguard/anthropic")

        url = session.delete.call_args[0][0]
        assert url.endswith("/v1/archguard/metadata/anthropic")
