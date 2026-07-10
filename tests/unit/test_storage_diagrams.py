"""Unit tests for app.storage.diagrams."""
from __future__ import annotations

from app.storage.diagrams import (
    DIAGRAMA_APRIMORADO,
    DIAGRAMA_FLOW_DATA,
    DIAGRAMA_OFICIAL,
    artifact_key,
    build_diagrams_s3_refs,
    content_type_for_filename,
    diagram_key,
    upload_diagram,
)


class TestArtifactKey:
    def test_oficial_png(self):
        assert artifact_key("analysis-abc", DIAGRAMA_OFICIAL, ".png") == (
            "executions/analysis-abc/diagrama_oficial.png"
        )

    def test_flow_mmd(self):
        assert artifact_key("analysis-abc", DIAGRAMA_FLOW_DATA, ".mmd") == (
            "executions/analysis-abc/diagrama_flow_data.mmd"
        )

    def test_aprimorado_mmd(self):
        assert artifact_key("analysis-abc", DIAGRAMA_APRIMORADO, ".mmd") == (
            "executions/analysis-abc/diagrama_aprimorado.mmd"
        )


class TestDiagramKey:
    def test_png_key(self):
        assert diagram_key("analysis-abc123", "diagram.png") == (
            "executions/analysis-abc123/diagrama_oficial.png"
        )

    def test_jpeg_normalized(self):
        assert diagram_key("analysis-x", "photo.jpeg") == (
            "executions/analysis-x/diagrama_oficial.jpg"
        )


class TestContentType:
    def test_svg(self):
        assert content_type_for_filename("arch.svg") == "image/svg+xml"


class TestBuildDiagramsS3Refs:
    def test_all_three_artifacts(self, monkeypatch, fake_image_bytes):
        monkeypatch.setenv("S3_ENDPOINT_URL", "http://minio:9000")
        monkeypatch.setenv("S3_ACCESS_KEY", "archguard")
        monkeypatch.setenv("S3_SECRET_KEY", "archguard")

        uploaded: list[tuple[str, str]] = []

        def _put(**kwargs):
            uploaded.append((kwargs["Key"], kwargs.get("ContentType", "")))

        mock_client = type("C", (), {})()
        mock_client.put_object = _put
        monkeypatch.setattr("app.storage.diagrams.get_s3_client", lambda: mock_client)

        refs = build_diagrams_s3_refs(
            analysis_id="analysis-test",
            official_bytes=fake_image_bytes,
            filename="diagram.png",
            mermaid="graph LR\nA-->B",
            improved="graph LR\nA-->B-->WAF",
        )
        assert DIAGRAMA_OFICIAL in refs
        assert DIAGRAMA_FLOW_DATA in refs
        assert DIAGRAMA_APRIMORADO in refs
        assert refs[DIAGRAMA_OFICIAL]["key"].endswith("diagrama_oficial.png")
        assert refs[DIAGRAMA_FLOW_DATA]["key"].endswith("diagrama_flow_data.mmd")
        assert len(uploaded) == 3


class TestUploadDiagram:
    def test_upload_calls_s3(self, monkeypatch, fake_image_bytes):
        monkeypatch.setenv("S3_ENDPOINT_URL", "http://minio:9000")
        monkeypatch.setenv("S3_ACCESS_KEY", "archguard")
        monkeypatch.setenv("S3_SECRET_KEY", "archguard")

        mock_client = type("C", (), {})()
        mock_client.put_object = lambda **kwargs: None
        monkeypatch.setattr("app.storage.diagrams.get_s3_client", lambda: mock_client)
        monkeypatch.setattr("app.storage.s3_client.get_s3_client", lambda: mock_client)

        result = upload_diagram(
            analysis_id="analysis-test",
            filename="diagram.png",
            data=fake_image_bytes,
        )
        assert result == (
            "archguard-diagrams",
            "executions/analysis-test/diagrama_oficial.png",
            "image/png",
        )
