"""Module: drone.ai_vision.inference

Purpose: YOLOv8 inference wrapper with TensorRT INT8 acceleration for the
Jetson Orin Nano. Target: 30 FPS at 640×640 resolution.

Hardware: NVIDIA Jetson Orin Nano 8GB — 40 TOPS INT8 NPU.
         Arducam IMX519 16MP downward-facing camera.

Safety:
    - Watchdog timer: if inference loop hangs > 2 seconds, spray system MUST
      default to OFF (enforced via the watchdog module).
    - Model weight integrity is verified via SHA256 before loading.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import structlog

from drone.core.exceptions import ModelLoadFailed

log = structlog.get_logger(__name__)

INFERENCE_TIMEOUT_S = 2.0  # Watchdog threshold from Section 2, Rule 5


@dataclass(frozen=True)
class Detection:
    """A single object detection result."""

    class_id: int
    class_name: str
    confidence: float
    bbox_xyxy: tuple[float, float, float, float]   # x1, y1, x2, y2 (pixels)
    frame_id: int = 0
    timestamp_s: float = 0.0

    @property
    def center_xy(self) -> tuple[float, float]:
        x1, y1, x2, y2 = self.bbox_xyxy
        return ((x1 + x2) / 2, (y1 + y2) / 2)

    @property
    def area_px(self) -> float:
        x1, y1, x2, y2 = self.bbox_xyxy
        return (x2 - x1) * (y2 - y1)


@dataclass
class InferenceResult:
    """Output from one inference pass."""

    frame_id: int
    timestamp_s: float
    inference_time_ms: float
    detections: list[Detection] = field(default_factory=list)
    frame_shape: tuple[int, int] = (640, 640)   # H, W

    @property
    def detection_count(self) -> int:
        return len(self.detections)


@dataclass
class InferenceConfig:
    model_path: str = "models/yolov8s_pests_v1.pt"
    model_sha256: str = ""                # If non-empty, verify before loading
    input_size: int = 640                  # Square input (640×640)
    confidence_threshold: float = 0.45
    iou_threshold: float = 0.45
    device: str = "cuda"                   # "cuda" on Jetson, "cpu" in tests
    use_tensorrt: bool = True              # Export to TRT engine on first run
    half_precision: bool = True            # FP16 inference


class YOLOInference:
    """YOLOv8 inference engine with optional TensorRT acceleration.

    Example:
        ```python
        engine = YOLOInference(InferenceConfig(device="cpu"))  # tests
        engine.load()
        result = engine.infer(frame_bgr)
        for det in result.detections:
            print(det.class_name, det.confidence)
        ```
    """

    def __init__(self, config: InferenceConfig | None = None) -> None:
        self._cfg = config or InferenceConfig()
        self._model: Any = None
        self._frame_id = 0
        self._class_names: list[str] = []

    def load(self) -> None:
        """Load the YOLO model (lazy — call once at startup).

        Raises:
            ModelLoadFailed: if the model file is missing or corrupted.
        """
        path = Path(self._cfg.model_path)
        if not path.exists():
            raise ModelLoadFailed(
                f"Model not found: {path}. "
                "Download from the release artifacts or run training first."
            )

        if self._cfg.model_sha256:
            self._verify_sha256(path, self._cfg.model_sha256)

        try:
            from ultralytics import YOLO
            self._model = YOLO(str(path))
            self._model.to(self._cfg.device)

            if self._cfg.use_tensorrt and self._cfg.device == "cuda":
                # Export to TensorRT engine (first run only — cached after)
                trt_path = path.with_suffix(".engine")
                if not trt_path.exists():
                    log.info("exporting_to_tensorrt", output=str(trt_path))
                    self._model.export(
                        format="engine",
                        imgsz=self._cfg.input_size,
                        half=self._cfg.half_precision,
                        int8=True,
                    )
                    self._model = YOLO(str(trt_path))

            self._class_names = list(self._model.names.values()) if hasattr(self._model, "names") else []
            log.info("model_loaded", path=str(path), classes=len(self._class_names), device=self._cfg.device)

        except ImportError as e:
            raise ModelLoadFailed("ultralytics package not installed") from e
        except Exception as e:
            raise ModelLoadFailed(f"Failed to load model: {e}") from e

    def infer(self, frame_bgr: np.ndarray) -> InferenceResult:
        """Run inference on a single BGR frame.

        Args:
            frame_bgr: OpenCV frame in BGR color format (H, W, 3).

        Returns:
            InferenceResult with all detections above confidence threshold.

        Raises:
            RuntimeError: if model has not been loaded.
        """
        if self._model is None:
            raise RuntimeError("Model not loaded. Call YOLOInference.load() first.")

        self._frame_id += 1
        t_start = time.perf_counter()

        results = self._model.predict(
            frame_bgr,
            conf=self._cfg.confidence_threshold,
            iou=self._cfg.iou_threshold,
            imgsz=self._cfg.input_size,
            verbose=False,
        )

        elapsed_ms = (time.perf_counter() - t_start) * 1000.0
        detections = self._parse_results(results, time.time())

        if elapsed_ms > INFERENCE_TIMEOUT_S * 1000:
            log.error("inference_timeout", elapsed_ms=elapsed_ms, threshold_ms=INFERENCE_TIMEOUT_S * 1000)

        log.debug("inference_done", frame_id=self._frame_id, ms=round(elapsed_ms, 1), count=len(detections))

        return InferenceResult(
            frame_id=self._frame_id,
            timestamp_s=time.time(),
            inference_time_ms=elapsed_ms,
            detections=detections,
            frame_shape=(frame_bgr.shape[0], frame_bgr.shape[1]),
        )

    def _parse_results(self, results: list[Any], timestamp: float) -> list[Detection]:
        detections: list[Detection] = []
        for result in results:
            if result.boxes is None:
                continue
            for box in result.boxes:
                class_id = int(box.cls[0].item())
                detections.append(
                    Detection(
                        class_id=class_id,
                        class_name=self._class_names[class_id] if class_id < len(self._class_names) else str(class_id),
                        confidence=float(box.conf[0].item()),
                        bbox_xyxy=tuple(float(v) for v in box.xyxy[0].tolist()),  # type: ignore[arg-type]
                        frame_id=self._frame_id,
                        timestamp_s=timestamp,
                    )
                )
        return detections

    @staticmethod
    def _verify_sha256(path: Path, expected: str) -> None:
        sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
        if sha256 != expected:
            raise ModelLoadFailed(
                f"Model checksum mismatch!\n"
                f"  Expected: {expected}\n"
                f"  Got:      {sha256}\n"
                f"  File may be corrupted or tampered with."
            )
        log.info("model_checksum_verified", path=str(path))

    @property
    def is_loaded(self) -> bool:
        return self._model is not None

    @property
    def class_names(self) -> list[str]:
        return self._class_names
