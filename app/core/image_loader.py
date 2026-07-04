"""Normalizes uploaded architecture diagrams (PNG/JPG/SVG/XML) into a common shape.

Only PNG/JPG/JPEG/BMP/WEBP and SVG produce an actual raster image for the
vision pipeline. XML (draw.io/diagrams.net) exports are only *partially*
supported: node labels are extracted as text hints, but plain mxGraph XML
carries no embedded raster image, so YOLO/vision detection cannot run on it.
The STRIDE engine falls back to inferring components from text hints alone
in that case (see `app/core/stride_engine.py`).
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
from PIL import Image, UnidentifiedImageError

MAX_FILE_SIZE_BYTES = 20 * 1024 * 1024  # 20 MB
MIN_WIDTH = 400
MIN_HEIGHT = 300
SVG_RENDER_WIDTH = 1280

RASTER_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
SVG_EXTENSIONS = {".svg"}
XML_EXTENSIONS = {".xml"}
SUPPORTED_EXTENSIONS = RASTER_EXTENSIONS | SVG_EXTENSIONS | XML_EXTENSIONS


class UnsupportedFileError(ValueError):
    """Raised when the uploaded file type/size/dimensions are not supported."""


class CairoNotAvailableError(RuntimeError):
    """Raised when SVG conversion is requested but native libcairo is missing."""


@dataclass
class LoadedDiagram:
    """Normalized result of `load_diagram()`.

    `image` is None only for the XML "text-only" partial-support path.
    """

    image: Optional[Image.Image]
    source_format: str  # "png", "jpg", "svg", "xml", ...
    text_hints: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def has_image(self) -> bool:
        return self.image is not None

    def to_numpy_bgr(self) -> np.ndarray:
        """Convert to an OpenCV-style BGR ndarray for `vision_detector.YoloDetector`."""
        if self.image is None:
            raise ValueError("This diagram has no raster image (text-only XML); cannot run vision detection.")
        rgb = np.array(self.image.convert("RGB"))
        return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)

    def to_png_bytes(self) -> bytes:
        """Encode as PNG bytes, e.g. for LLM vision fallback calls."""
        if self.image is None:
            raise ValueError("This diagram has no raster image (text-only XML); cannot export PNG bytes.")
        buf = io.BytesIO()
        self.image.convert("RGB").save(buf, format="PNG")
        return buf.getvalue()


def _validate_size(raw_bytes: bytes, filename: str) -> None:
    if not raw_bytes:
        raise UnsupportedFileError(f"'{filename}' is empty.")
    if len(raw_bytes) > MAX_FILE_SIZE_BYTES:
        size_mb = len(raw_bytes) / (1024 * 1024)
        limit_mb = MAX_FILE_SIZE_BYTES // (1024 * 1024)
        raise UnsupportedFileError(f"'{filename}' is {size_mb:.1f}MB, exceeding the {limit_mb}MB limit.")


def _validate_dimensions(image: Image.Image, filename: str) -> None:
    if image.width < MIN_WIDTH or image.height < MIN_HEIGHT:
        raise UnsupportedFileError(
            f"'{filename}' is {image.width}x{image.height}px; minimum accepted size is "
            f"{MIN_WIDTH}x{MIN_HEIGHT}px."
        )


_CAIRO_MISSING_MESSAGE = (
    "SVG conversion requires the native Cairo library, which was not found on this "
    "system. Install the GTK3 runtime on Windows, `libcairo2` on Debian/Ubuntu (already "
    "included in ArchGuard-AI's Docker image), or `cairo` via Homebrew on macOS -- or "
    "simply run ArchGuard-AI via `docker compose up`."
)


def _svg_to_png_bytes(raw_bytes: bytes, filename: str) -> bytes:
    try:
        # lazy import: cairocffi's dlopen() raises OSError *at import time* if
        # the native libcairo shared library is missing (common on plain Windows).
        import cairosvg
    except (ImportError, OSError) as exc:
        raise CairoNotAvailableError(_CAIRO_MISSING_MESSAGE) from exc

    try:
        return cairosvg.svg2png(bytestring=raw_bytes, output_width=SVG_RENDER_WIDTH)
    except OSError as exc:
        raise CairoNotAvailableError(_CAIRO_MISSING_MESSAGE) from exc
    except Exception as exc:
        raise UnsupportedFileError(f"Could not parse '{filename}' as SVG: {exc}") from exc


def _extract_xml_text_hints(raw_bytes: bytes) -> list[str]:
    """Best-effort extraction of mxCell `value` labels from a draw.io/diagrams.net XML export.

    Parsing is intentionally lenient: malformed/unsupported XML must not crash
    the pipeline, it should just yield an empty hint list.
    """
    try:
        from lxml import etree

        root = etree.fromstring(raw_bytes)
    except Exception:
        return []

    hints: list[str] = []
    for cell in root.iter("mxCell"):
        value = (cell.get("value") or "").strip()
        if not value:
            continue
        if "<" in value:
            try:
                fragment = etree.fromstring(f"<span>{value}</span>", parser=etree.HTMLParser())
                value = "".join(fragment.itertext()).strip()
            except Exception:
                pass  # keep raw value if HTML-fragment parsing fails
        if value:
            hints.append(value)
    return hints


def load_diagram(raw_bytes: bytes, filename: str) -> LoadedDiagram:
    """Normalize an uploaded file into a `LoadedDiagram` ready for the STRIDE pipeline.

    Raises:
        UnsupportedFileError: unknown extension, empty/oversized file, image
            smaller than the minimum accepted dimensions, or an XML file with
            no extractable component labels.
        CairoNotAvailableError: SVG uploaded but native Cairo isn't installed.
    """
    _validate_size(raw_bytes, filename)
    ext = Path(filename).suffix.lower()

    if ext not in SUPPORTED_EXTENSIONS:
        raise UnsupportedFileError(
            f"Unsupported file type '{ext or filename}'. Accepted formats: "
            f"{', '.join(sorted(SUPPORTED_EXTENSIONS))}."
        )

    if ext in XML_EXTENSIONS:
        text_hints = _extract_xml_text_hints(raw_bytes)
        if not text_hints:
            raise UnsupportedFileError(
                "This XML file has no recognizable component labels, and plain draw.io/"
                "diagrams.net XML carries no embedded image. Please export a PNG/JPG/SVG "
                "from your diagram tool instead ('File > Export as...')."
            )
        warning = (
            "XML input has partial support: components were inferred from text labels only "
            "(no visual/YOLO detection was possible). For full detection accuracy, export a "
            "PNG/JPG/SVG instead."
        )
        return LoadedDiagram(image=None, source_format="xml", text_hints=text_hints, warnings=[warning])

    if ext in SVG_EXTENSIONS:
        png_bytes = _svg_to_png_bytes(raw_bytes, filename)
        try:
            image = Image.open(io.BytesIO(png_bytes))
            image.load()
        except UnidentifiedImageError as exc:
            raise UnsupportedFileError(f"'{filename}' could not be rendered as an image.") from exc
        source_format = "svg"
    else:
        try:
            image = Image.open(io.BytesIO(raw_bytes))
            image.load()
        except UnidentifiedImageError as exc:
            raise UnsupportedFileError(f"'{filename}' is not a valid image file.") from exc
        source_format = ext.lstrip(".")

    image = image.convert("RGB")
    _validate_dimensions(image, filename)
    return LoadedDiagram(image=image, source_format=source_format)
