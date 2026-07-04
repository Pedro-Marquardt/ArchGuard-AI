"""Unit tests for app.core.vision_detector.

Uses a mocked onnxruntime.InferenceSession for deterministic, fast tests of
the pre/post-processing logic, plus one lightweight smoke test against the
real committed `models/archguard-v1.onnx` fixture (skipped automatically if
that file is ever unavailable).
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from app.core.image_loader import CairoNotAvailableError, load_diagram
from app.core.vision_detector import (
    CLASS_NAMES,
    INPUT_SIZE,
    DetectionResult,
    YoloDetector,
    _letterbox,
    _postprocess,
    _preprocess,
)

REAL_MODEL_PATH = Path(__file__).resolve().parents[2] / "models" / "archguard-v1.onnx"

SAMPLE_ICON_SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512">
  <rect x="0" y="0" width="512" height="512" fill="white"/>
  <ellipse cx="256" cy="180" rx="140" ry="60" fill="#336699"/>
  <rect x="116" y="180" width="280" height="200" fill="#336699"/>
  <ellipse cx="256" cy="380" rx="140" ry="60" fill="#254e77"/>
</svg>"""


def _blank_image(width: int = 800, height: int = 480) -> np.ndarray:
    return np.full((height, width, 3), 255, dtype=np.uint8)


class TestLetterbox:
    def test_square_image_no_padding(self):
        img = _blank_image(640, 640)
        letterboxed, scale, pad = _letterbox(img, INPUT_SIZE)
        assert letterboxed.shape == (INPUT_SIZE, INPUT_SIZE, 3)
        assert scale == pytest.approx(1.0)
        assert pad == (0, 0)

    def test_wide_image_pads_top_bottom(self):
        img = _blank_image(800, 480)  # wider than tall
        letterboxed, scale, (pad_x, pad_y) = _letterbox(img, INPUT_SIZE)
        assert letterboxed.shape == (INPUT_SIZE, INPUT_SIZE, 3)
        assert scale == pytest.approx(640 / 800)
        assert pad_x == 0
        assert pad_y > 0

    def test_tall_image_pads_left_right(self):
        img = _blank_image(480, 800)  # taller than wide
        letterboxed, scale, (pad_x, pad_y) = _letterbox(img, INPUT_SIZE)
        assert letterboxed.shape == (INPUT_SIZE, INPUT_SIZE, 3)
        assert scale == pytest.approx(640 / 800)
        assert pad_y == 0
        assert pad_x > 0


class TestPreprocess:
    def test_output_shape_dtype_and_range(self):
        img = _blank_image(800, 480)
        tensor, scale, pad = _preprocess(img)
        assert tensor.shape == (1, 3, INPUT_SIZE, INPUT_SIZE)
        assert tensor.dtype == np.float32
        assert tensor.min() >= 0.0 and tensor.max() <= 1.0
        assert 0 < scale <= 1.0


class TestPostprocess:
    def _build_raw_output(self):
        # 4 synthetic anchors: [cx, cy, w, h, *6 class scores]
        anchors = [
            (100, 100, 40, 40, [0, 0, 0.90, 0, 0, 0]),   # compute, strong
            (105, 102, 42, 38, [0, 0, 0.85, 0, 0, 0]),   # near-duplicate of anchor0 -> suppressed by NMS
            (500, 500, 60, 60, [0, 0, 0, 0.70, 0, 0]),   # database, separate location
            (300, 300, 30, 30, [0.1, 0.1, 0.1, 0.1, 0.1, 0.1]),  # below threshold -> filtered out
        ]
        rows = list(zip(*[[a[0], a[1], a[2], a[3], *a[4]] for a in anchors]))
        raw = np.array(rows, dtype=np.float32)[np.newaxis, ...]  # (1, 10, 4)
        return raw

    def test_filters_low_confidence_and_merges_duplicates_via_nms(self):
        raw = self._build_raw_output()
        detections = _postprocess(
            raw, scale=1.0, pad=(0, 0), original_shape=(640, 640), conf_threshold=0.4
        )

        assert len(detections) == 2
        by_class = {d.class_name: d for d in detections}
        assert set(by_class) == {"compute", "database"}
        assert by_class["compute"].confidence == pytest.approx(0.90)
        assert by_class["database"].confidence == pytest.approx(0.70)

    def test_bbox_coordinates_are_scaled_back(self):
        raw = self._build_raw_output()
        detections = _postprocess(
            raw, scale=1.0, pad=(0, 0), original_shape=(640, 640), conf_threshold=0.4
        )
        compute_det = next(d for d in detections if d.class_name == "compute")
        assert compute_det.bbox_xyxy == pytest.approx((80.0, 80.0, 120.0, 120.0))

    def test_pad_and_scale_are_applied_to_coordinates(self):
        raw = self._build_raw_output()
        # scale=2.0, pad=(10, 20): original = (letterboxed - pad) / scale
        detections = _postprocess(
            raw, scale=2.0, pad=(10, 20), original_shape=(640, 640), conf_threshold=0.4
        )
        compute_det = next(d for d in detections if d.class_name == "compute")
        expected_x1 = (80.0 - 10) / 2.0
        expected_y1 = (80.0 - 20) / 2.0
        assert compute_det.bbox_xyxy[0] == pytest.approx(expected_x1)
        assert compute_det.bbox_xyxy[1] == pytest.approx(expected_y1)

    def test_no_detections_above_threshold_returns_empty(self):
        raw = self._build_raw_output()
        detections = _postprocess(
            raw, scale=1.0, pad=(0, 0), original_shape=(640, 640), conf_threshold=0.99
        )
        assert detections == []


class TestYoloDetectorConstruction:
    def test_missing_model_file_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            YoloDetector(tmp_path / "does_not_exist.onnx")


class TestYoloDetectorWithMockedSession:
    def _make_detector(self, mocker, tmp_path, raw_output: np.ndarray, conf_threshold: float = 0.4):
        fake_model = tmp_path / "fake.onnx"
        fake_model.write_bytes(b"not-a-real-onnx-file")

        mock_session_cls = mocker.patch("app.core.vision_detector.ort.InferenceSession")
        mock_session = mock_session_cls.return_value
        mock_session.get_inputs.return_value = [SimpleNamespace(name="images")]
        mock_session.run.return_value = [raw_output]

        return YoloDetector(fake_model, conf_threshold=conf_threshold), mock_session

    def _confident_raw_output(self) -> np.ndarray:
        anchors = [(320, 320, 100, 100, [0, 0, 0.95, 0, 0, 0])]
        rows = list(zip(*[[a[0], a[1], a[2], a[3], *a[4]] for a in anchors]))
        return np.array(rows, dtype=np.float32)[np.newaxis, ...]

    def _empty_raw_output(self) -> np.ndarray:
        anchors = [(320, 320, 100, 100, [0.01] * 6)]
        rows = list(zip(*[[a[0], a[1], a[2], a[3], *a[4]] for a in anchors]))
        return np.array(rows, dtype=np.float32)[np.newaxis, ...]

    def test_confident_detection_does_not_need_fallback(self, mocker, tmp_path):
        detector, mock_session = self._make_detector(mocker, tmp_path, self._confident_raw_output())
        result = detector.detect(_blank_image(640, 640))

        assert isinstance(result, DetectionResult)
        assert len(result.detections) == 1
        assert result.detections[0].class_name == "compute"
        assert result.avg_confidence == pytest.approx(0.95)
        assert result.needs_llm_fallback is False
        mock_session.run.assert_called_once()

    def test_no_detections_triggers_fallback(self, mocker, tmp_path):
        detector, _ = self._make_detector(mocker, tmp_path, self._empty_raw_output())
        result = detector.detect(_blank_image(640, 640))

        assert result.detections == []
        assert result.avg_confidence == 0.0
        assert result.needs_llm_fallback is True

    def test_low_confidence_triggers_fallback_even_with_detections(self, mocker, tmp_path):
        # Detection present but below the (higher) threshold requested at call time
        detector, _ = self._make_detector(mocker, tmp_path, self._confident_raw_output(), conf_threshold=0.3)
        result = detector.detect(_blank_image(640, 640), conf_threshold=0.99)

        assert result.detections == []
        assert result.needs_llm_fallback is True

    def test_call_time_threshold_overrides_instance_default(self, mocker, tmp_path):
        detector, _ = self._make_detector(mocker, tmp_path, self._confident_raw_output(), conf_threshold=0.99)
        # Instance default (0.99) would reject everything, but the call-time
        # override (0.1) should let the 0.95-confidence detection through.
        result = detector.detect(_blank_image(640, 640), conf_threshold=0.1)
        assert len(result.detections) == 1


@pytest.mark.skipif(not REAL_MODEL_PATH.exists(), reason="archguard-v1.onnx not present in this checkout")
class TestYoloDetectorRealModelSmoke:
    def test_real_model_runs_without_error(self):
        detector = YoloDetector(REAL_MODEL_PATH, conf_threshold=0.4)
        img = _blank_image(800, 600)
        cv2.rectangle(img, (50, 50), (250, 250), (0, 0, 0), 3)

        result = detector.detect(img, conf_threshold=0.05)

        assert isinstance(result, DetectionResult)
        for det in result.detections:
            assert det.class_name in CLASS_NAMES
            assert 0.0 <= det.confidence <= 1.0
        assert 0.0 <= result.avg_confidence <= 1.0

    def test_real_model_svg_icon_end_to_end(self):
        try:
            diagram = load_diagram(SAMPLE_ICON_SVG.encode("utf-8"), "icon.svg")
        except CairoNotAvailableError:
            pytest.skip("Native libcairo not available in this environment.")

        detector = YoloDetector(REAL_MODEL_PATH, conf_threshold=0.4)
        result = detector.detect(diagram.to_numpy_bgr(), conf_threshold=0.05)

        assert isinstance(result, DetectionResult)
        assert isinstance(result.needs_llm_fallback, bool)
