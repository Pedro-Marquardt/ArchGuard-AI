"""Unit tests for app.config (APP_ENV, log levels)."""
from __future__ import annotations

import importlib

import pytest


@pytest.fixture
def config_module(monkeypatch):
    """Reload app.config after patching APP_ENV / LOG_LEVEL."""
    def _reload():
        import app.config as config

        return importlib.reload(config)

    return _reload


class TestAppEnv:
    def test_defaults_to_local(self, config_module, monkeypatch):
        monkeypatch.delenv("APP_ENV", raising=False)
        config = config_module()
        assert config.APP_ENV == "local"
        assert config.is_local()
        assert not config.is_dev()

    def test_dev_env(self, config_module, monkeypatch):
        monkeypatch.setenv("APP_ENV", "dev")
        config = config_module()
        assert config.is_dev()
        assert not config.is_local()

    def test_invalid_env_falls_back_to_local(self, config_module, monkeypatch):
        monkeypatch.setenv("APP_ENV", "production")
        config = config_module()
        assert config.APP_ENV == "local"


class TestLogLevel:
    def test_local_default_debug(self, config_module, monkeypatch):
        monkeypatch.setenv("APP_ENV", "local")
        monkeypatch.delenv("LOG_LEVEL", raising=False)
        config = config_module()
        assert config.resolve_log_level() == "DEBUG"

    def test_dev_default_info(self, config_module, monkeypatch):
        monkeypatch.setenv("APP_ENV", "dev")
        monkeypatch.delenv("LOG_LEVEL", raising=False)
        config = config_module()
        assert config.resolve_log_level() == "INFO"

    def test_log_level_override(self, config_module, monkeypatch):
        monkeypatch.setenv("APP_ENV", "local")
        monkeypatch.setenv("LOG_LEVEL", "warning")
        config = config_module()
        assert config.resolve_log_level() == "WARNING"


class TestRagConfig:
    def test_rag_min_relevance_default(self, config_module, monkeypatch):
        monkeypatch.delenv("RAG_MIN_RELEVANCE", raising=False)
        config = config_module()
        assert config.rag_min_relevance() == pytest.approx(0.35)

    def test_rag_max_chunks_default(self, config_module, monkeypatch):
        monkeypatch.delenv("RAG_MAX_CHUNKS", raising=False)
        config = config_module()
        assert config.rag_max_chunks() == 12

    def test_rag_chunks_per_type_default(self, config_module, monkeypatch):
        monkeypatch.delenv("RAG_CHUNKS_PER_TYPE", raising=False)
        config = config_module()
        assert config.rag_chunks_per_type() == 2

    def test_log_format_default_text(self, config_module, monkeypatch):
        monkeypatch.delenv("LOG_FORMAT", raising=False)
        config = config_module()
        assert config.resolve_log_format() == "text"


class TestAuditConfig:
    def test_audit_disabled_without_database_url(self, config_module, monkeypatch):
        monkeypatch.delenv("DATABASE_URL", raising=False)
        config = config_module()
        assert config.database_url() is None
        assert not config.audit_enabled()

    def test_audit_enabled_with_database_url(self, config_module, monkeypatch):
        monkeypatch.setenv("DATABASE_URL", "sqlite:///tmp/test.db")
        config = config_module()
        assert config.audit_enabled()

    def test_s3_enabled(self, config_module, monkeypatch):
        monkeypatch.setenv("S3_ENDPOINT_URL", "http://localhost:9000")
        monkeypatch.setenv("S3_ACCESS_KEY", "archguard")
        monkeypatch.setenv("S3_SECRET_KEY", "archguard")
        config = config_module()
        assert config.s3_enabled()
        assert config.s3_bucket_diagrams() == "archguard-diagrams"
