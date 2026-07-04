"""Unit tests for app.core.image_loader."""
from __future__ import annotations

import io

import pytest
from PIL import Image

from app.core.image_loader import (
    MAX_FILE_SIZE_BYTES,
    MIN_HEIGHT,
    MIN_WIDTH,
    CairoNotAvailableError,
    UnsupportedFileError,
    load_diagram,
)


def _png_bytes(width: int, height: int, color=(255, 0, 0)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


SAMPLE_SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512">
  <rect x="0" y="0" width="512" height="512" fill="white"/>
  <circle cx="256" cy="256" r="200" fill="#2266ee"/>
  <text x="180" y="270" font-size="48" fill="white">DB</text>
</svg>"""

SAMPLE_DRAWIO_XML = """<?xml version="1.0" encoding="UTF-8"?>
<mxfile>
  <diagram name="Page-1">
    <mxGraphModel>
      <root>
        <mxCell id="0" />
        <mxCell id="1" parent="0" />
        <mxCell id="2" value="API Gateway" style="rounded=1;" vertex="1" parent="1">
          <mxGeometry x="40" y="40" width="120" height="60" as="geometry" />
        </mxCell>
        <mxCell id="3" value="&lt;b&gt;PostgreSQL&lt;/b&gt; RDS" style="shape=cylinder;" vertex="1" parent="1">
          <mxGeometry x="240" y="40" width="120" height="60" as="geometry" />
        </mxCell>
      </root>
    </mxGraphModel>
  </diagram>
</mxfile>"""

EMPTY_DRAWIO_XML = (
    b"<mxfile><diagram><mxGraphModel><root><mxCell id='0'/></root></mxGraphModel></diagram></mxfile>"
)


class TestRasterLoading:
    def test_loads_valid_png(self):
        diagram = load_diagram(_png_bytes(600, 400), "diagram.png")
        assert diagram.has_image
        assert diagram.source_format == "png"
        assert diagram.image.size == (600, 400)

    def test_rejects_empty_file(self):
        with pytest.raises(UnsupportedFileError):
            load_diagram(b"", "diagram.png")

    def test_rejects_oversized_file(self):
        data = b"0" * (MAX_FILE_SIZE_BYTES + 1)
        with pytest.raises(UnsupportedFileError):
            load_diagram(data, "diagram.png")

    def test_rejects_too_small_dimensions(self):
        with pytest.raises(UnsupportedFileError):
            load_diagram(_png_bytes(100, 100), "diagram.png")

    def test_accepts_minimum_dimensions_exactly(self):
        diagram = load_diagram(_png_bytes(MIN_WIDTH, MIN_HEIGHT), "diagram.png")
        assert diagram.image.size == (MIN_WIDTH, MIN_HEIGHT)

    def test_rejects_unsupported_extension(self):
        with pytest.raises(UnsupportedFileError):
            load_diagram(_png_bytes(600, 400), "diagram.gif")

    def test_rejects_corrupted_image_bytes(self):
        with pytest.raises(UnsupportedFileError):
            load_diagram(b"not a real image" * 50, "diagram.png")

    def test_to_png_bytes_and_numpy_bgr(self):
        diagram = load_diagram(_png_bytes(600, 400, color=(10, 20, 30)), "diagram.png")

        png_bytes = diagram.to_png_bytes()
        assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"

        bgr = diagram.to_numpy_bgr()
        assert bgr.shape == (400, 600, 3)
        assert bgr[0, 0].tolist() == [30, 20, 10]  # RGB(10,20,30) -> BGR(30,20,10)


class TestSvgLoading:
    def test_loads_valid_svg_or_skips_if_cairo_missing(self):
        try:
            diagram = load_diagram(SAMPLE_SVG.encode("utf-8"), "diagram.svg")
        except CairoNotAvailableError:
            pytest.skip("Native libcairo not available in this environment.")
        assert diagram.has_image
        assert diagram.source_format == "svg"
        assert diagram.image.width >= MIN_WIDTH
        assert diagram.image.height >= MIN_HEIGHT


class TestXmlLoading:
    def test_extracts_text_hints_from_mxcells(self):
        diagram = load_diagram(SAMPLE_DRAWIO_XML.encode("utf-8"), "diagram.xml")
        assert diagram.image is None
        assert diagram.source_format == "xml"
        assert "API Gateway" in diagram.text_hints
        assert any("PostgreSQL" in hint for hint in diagram.text_hints)
        assert diagram.warnings, "partial-support warning must be surfaced to the caller"

    def test_xml_without_labels_raises(self):
        with pytest.raises(UnsupportedFileError):
            load_diagram(EMPTY_DRAWIO_XML, "diagram.xml")

    def test_malformed_xml_raises(self):
        with pytest.raises(UnsupportedFileError):
            load_diagram(b"<not valid xml", "diagram.xml")
