"""YOLOv8 ONNX Runtime inference for architecture diagram components.

Implements the standard Ultralytics YOLOv8 pre/post-processing (letterbox
resize, NMS) around the pre-trained `models/archguard-v1.onnx` export, without
depending on the heavy `ultralytics` package at inference time. Class order
and preprocessing were confirmed against the model's own ONNX metadata and
`jupyter/yolo-train.ipynb` (imgsz=640, 6 classes, raw output -- no built-in NMS).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
import onnxruntime as ort

CLASS_NAMES = ["actor", "gateway", "compute", "database", "storage", "message_bus"]
INPUT_SIZE = 640
DEFAULT_CONFIDENCE_THRESHOLD = 0.40
NMS_IOU_THRESHOLD = 0.45


@dataclass
class Detection:
    class_id: int
    class_name: str
    confidence: float
    bbox_xyxy: tuple[float, float, float, float]  # in ORIGINAL image coordinates


@dataclass
class DetectionResult:
    detections: list[Detection] = field(default_factory=list)
    avg_confidence: float = 0.0
    needs_llm_fallback: bool = True

    def as_class_list(self) -> list[str]:
        return [d.class_name for d in self.detections]


def _letterbox(
    image_bgr: np.ndarray, new_size: int = INPUT_SIZE, color: tuple[int, int, int] = (114, 114, 114)
) -> tuple[np.ndarray, float, tuple[int, int]]:
    """Resize+pad an image onto a square `new_size x new_size` canvas, preserving aspect ratio.

    Returns (letterboxed_image, scale, (pad_left, pad_top)) so detections can
    be mapped back into the original image's coordinate space.
    """
    h, w = image_bgr.shape[:2]
    scale = min(new_size / h, new_size / w)
    new_w, new_h = int(round(w * scale)), int(round(h * scale))

    resized = cv2.resize(image_bgr, (new_w, new_h), interpolation=cv2.INTER_LINEAR)

    pad_w, pad_h = new_size - new_w, new_size - new_h
    pad_left, pad_right = pad_w // 2, pad_w - pad_w // 2
    pad_top, pad_bottom = pad_h // 2, pad_h - pad_h // 2

    padded = cv2.copyMakeBorder(
        resized, pad_top, pad_bottom, pad_left, pad_right, cv2.BORDER_CONSTANT, value=color
    )
    return padded, scale, (pad_left, pad_top)


def _preprocess(image_bgr: np.ndarray) -> tuple[np.ndarray, float, tuple[int, int]]:
    letterboxed, scale, pad = _letterbox(image_bgr, INPUT_SIZE)
    rgb = cv2.cvtColor(letterboxed, cv2.COLOR_BGR2RGB)
    normalized = rgb.astype(np.float32) / 255.0
    chw = normalized.transpose(2, 0, 1)  # HWC -> CHW
    batched = np.expand_dims(chw, axis=0)  # NCHW
    return np.ascontiguousarray(batched), scale, pad


def _postprocess(
    raw_output: np.ndarray,
    scale: float,
    pad: tuple[int, int],
    original_shape: tuple[int, int],
    conf_threshold: float,
    iou_threshold: float = NMS_IOU_THRESHOLD,
) -> list[Detection]:
    """Decode a raw Ultralytics ONNX output of shape (1, 4 + num_classes, num_anchors)."""
    predictions = np.squeeze(raw_output, axis=0).T  # -> (num_anchors, 4 + num_classes)

    boxes_cxcywh = predictions[:, :4]
    class_scores = predictions[:, 4:]
    class_ids = np.argmax(class_scores, axis=1)
    confidences = class_scores[np.arange(len(class_scores)), class_ids]

    keep = confidences >= conf_threshold
    if not np.any(keep):
        return []

    boxes_cxcywh = boxes_cxcywh[keep]
    class_ids = class_ids[keep]
    confidences = confidences[keep]

    # cx,cy,w,h -> top-left x,y + w,h (still in the 640x640 letterboxed space)
    cx, cy, bw, bh = (boxes_cxcywh[:, i] for i in range(4))
    x1 = cx - bw / 2
    y1 = cy - bh / 2
    boxes_for_nms = np.stack([x1, y1, bw, bh], axis=1)

    indices = cv2.dnn.NMSBoxes(boxes_for_nms.tolist(), confidences.tolist(), conf_threshold, iou_threshold)
    indices = np.array(indices).flatten()
    if indices.size == 0:
        return []

    pad_x, pad_y = pad
    orig_h, orig_w = original_shape
    detections: list[Detection] = []
    for i in indices:
        bx1 = float(np.clip((x1[i] - pad_x) / scale, 0, orig_w))
        by1 = float(np.clip((y1[i] - pad_y) / scale, 0, orig_h))
        bx2 = float(np.clip((x1[i] + bw[i] - pad_x) / scale, 0, orig_w))
        by2 = float(np.clip((y1[i] + bh[i] - pad_y) / scale, 0, orig_h))

        class_id = int(class_ids[i])
        class_name = CLASS_NAMES[class_id] if class_id < len(CLASS_NAMES) else f"class_{class_id}"
        detections.append(
            Detection(
                class_id=class_id,
                class_name=class_name,
                confidence=float(confidences[i]),
                bbox_xyxy=(bx1, by1, bx2, by2),
            )
        )
    return detections


class YoloDetector:
    """Wraps the ONNX Runtime session for `models/archguard-v1.onnx`."""

    def __init__(self, model_path: str | Path, conf_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD):
        model_path = Path(model_path)
        if not model_path.exists():
            raise FileNotFoundError(f"YOLO ONNX model not found at '{model_path}'.")
        self.model_path = model_path
        self.conf_threshold = conf_threshold
        self.session = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        self._input_name = self.session.get_inputs()[0].name

    def detect(self, image_bgr: np.ndarray, conf_threshold: Optional[float] = None) -> DetectionResult:
        """Run detection on a BGR ndarray (as produced by `LoadedDiagram.to_numpy_bgr()`)."""
        threshold = self.conf_threshold if conf_threshold is None else conf_threshold
        original_shape = image_bgr.shape[:2]  # (h, w)

        input_tensor, scale, pad = _preprocess(image_bgr)
        raw_output = self.session.run(None, {self._input_name: input_tensor})[0]
        detections = _postprocess(raw_output, scale, pad, original_shape, threshold)

        avg_confidence = float(np.mean([d.confidence for d in detections])) if detections else 0.0
        needs_fallback = (len(detections) == 0) or (avg_confidence < threshold)

        return DetectionResult(
            detections=detections, avg_confidence=avg_confidence, needs_llm_fallback=needs_fallback
        )
