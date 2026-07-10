"""Unit tests for YOLO + vision complement fusion."""
from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest
from PIL import Image

from app.core.detection_fusion import run_detection_fusion
from app.core.image_loader import load_diagram
from app.core.schemas import ComponentType, DetectionSource
from app.core.vision_detector import Detection, DetectionResult
from tests.unit.test_stride_engine import FakeProvider, _make_yolo_mock, _make_yolo_result, _png_bytes


def test_yolo_only_when_all_types_covered_by_high_conf():
    """When YOLO covers locked types and complement returns empty, keep YOLO components."""
    types = ["actor", "gateway", "compute", "database", "storage", "message_bus"]
    dets = [
        Detection(class_id=i, class_name=t, confidence=0.9, bbox_xyxy=(i * 10, 0, i * 10 + 5, 5))
        for i, t in enumerate(types)
    ]
    yolo = _make_yolo_mock(_make_yolo_result(detections=dets, avg_confidence=0.9, needs_llm_fallback=False))
    provider = FakeProvider(vision_response="[]")
    diagram = load_diagram(_png_bytes(), "diagram.png")

    components, conf, source, meta, _ = run_detection_fusion(diagram, provider, yolo, 0.4)

    assert len(components) == 6
    assert source == DetectionSource.YOLO
    assert meta.yolo_count == 6
    assert meta.vision_count == 0


def test_complement_adds_missing_types():
    dets = [Detection(class_id=0, class_name="actor", confidence=0.92, bbox_xyxy=(0, 0, 10, 10))] * 3
    yolo = _make_yolo_mock(_make_yolo_result(detections=dets, avg_confidence=0.92, needs_llm_fallback=False))
    vision_payload = [{"name": "API GW", "type": "gateway", "trust_level": "internet-facing", "connected_to": []}]
    provider = FakeProvider(vision_response=json.dumps(vision_payload))
    diagram = load_diagram(_png_bytes(), "diagram.png")

    components, _conf, source, meta, _ = run_detection_fusion(diagram, provider, yolo, 0.4)

    assert source == DetectionSource.HYBRID
    assert meta.yolo_count == 3
    assert meta.vision_count == 1
    assert ComponentType.GATEWAY in {c.type for c in components}


def test_no_yolo_uses_full_vision():
    provider = FakeProvider(vision_response=json.dumps([{"name": "App", "type": "compute", "connected_to": []}]))
    diagram = load_diagram(_png_bytes(), "diagram.png")

    components, _conf, source, meta, _ = run_detection_fusion(diagram, provider, None, 0.4)

    assert source == DetectionSource.LLM_VISION
    assert meta.vision_mode == "full"
    assert len(components) == 1
