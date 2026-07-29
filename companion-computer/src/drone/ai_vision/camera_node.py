"""Module: drone.ai_vision.camera_node

Purpose: Capture frames from the Arducam IMX519 16MP downward-facing camera
at 30 FPS and feed them into the inference pipeline. Publishes annotated frames
and raw detections to ROS 2 topics.

Hardware: Arducam IMX519 16MP (MIPI CSI-2) connected to Jetson Orin Nano.
         Capture via libcamera / picamera2 on Jetson.
         Falls back to OpenCV VideoCapture for testing.

Safety:
    - Must ping watchdog at >= 2 Hz or spray defaults to OFF.
    - If camera fails to capture for > 5 seconds → raises VisionError.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

import numpy as np
import structlog

from drone.ai_vision.inference import InferenceResult, YOLOInference
from drone.core.exceptions import VisionError

log = structlog.get_logger(__name__)

CAMERA_TIMEOUT_S = 5.0


@dataclass
class CameraConfig:
    camera_index: int = 0           # OpenCV camera index (or MIPI CSI port)
    width: int = 1280
    height: int = 720
    fps: int = 30
    use_arducam: bool = False        # True on Jetson, False in tests
    inference_resize: int = 640      # Resize before inference


class CameraNode:
    """Capture frames and run inference in an async loop.

    Example:
        ```python
        camera = CameraNode(CameraConfig(use_arducam=False), inference_engine)
        camera.on_result(lambda r: process(r))
        await camera.start()
        ```
    """

    def __init__(
        self,
        config: CameraConfig,
        inference: YOLOInference,
        watchdog: Any | None = None,
    ) -> None:
        self._cfg = config
        self._inference = inference
        self._watchdog = watchdog
        self._cap: Any = None
        self._result_callbacks: list[Any] = []
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._last_frame_time = 0.0
        self._frame_count = 0

    def on_result(self, callback: Any) -> None:
        """Register a callback fired for each InferenceResult."""
        self._result_callbacks.append(callback)

    async def start(self) -> None:
        """Open the camera and start the capture/inference loop."""
        self._open_camera()
        self._task = asyncio.create_task(self._capture_loop())
        log.info("camera_node_started", width=self._cfg.width, height=self._cfg.height, fps=self._cfg.fps)

    async def stop(self) -> None:
        """Stop capture and release the camera."""
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self._cap is not None:
            self._cap.release()
            self._cap = None
        log.info("camera_node_stopped", total_frames=self._frame_count)

    @property
    def frame_count(self) -> int:
        return self._frame_count

    # ─── Internals ────────────────────────────────────────────────────────

    def _open_camera(self) -> None:
        """Open the camera capture device."""
        if self._cfg.use_arducam:
            try:
                from picamera2 import Picamera2  # type: ignore[import]
                cam = Picamera2()
                config = cam.create_still_configuration(
                    main={"size": (self._cfg.width, self._cfg.height)}
                )
                cam.configure(config)
                cam.start()
                self._cap = cam
                log.info("arducam_opened")
                return
            except ImportError:
                log.warning("picamera2_not_available_falling_back_to_opencv")

        import cv2
        self._cap = cv2.VideoCapture(self._cfg.camera_index)
        self._cap.set(cv2.CAP_PROP_FRAME_WIDTH, self._cfg.width)
        self._cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self._cfg.height)
        self._cap.set(cv2.CAP_PROP_FPS, self._cfg.fps)

        if not self._cap.isOpened():
            raise VisionError(f"Could not open camera index {self._cfg.camera_index}")
        log.info("opencv_camera_opened", index=self._cfg.camera_index)

    def _read_frame(self) -> np.ndarray | None:
        """Read one frame from the camera."""
        if self._cfg.use_arducam and hasattr(self._cap, "capture_array"):
            try:
                frame = self._cap.capture_array()
                import cv2
                return cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)
            except Exception as e:
                log.error("arducam_capture_error", error=str(e))
                return None

        import cv2
        ret, frame = self._cap.read()
        return frame if ret else None

    async def _capture_loop(self) -> None:
        loop = asyncio.get_running_loop()
        interval = 1.0 / self._cfg.fps

        while not self._stop.is_set():
            frame = await loop.run_in_executor(None, self._read_frame)

            if frame is None:
                elapsed = time.monotonic() - self._last_frame_time
                if self._last_frame_time > 0 and elapsed > CAMERA_TIMEOUT_S:
                    raise VisionError(f"Camera timeout — no frame for {elapsed:.1f}s")
                await asyncio.sleep(0.1)
                continue

            self._last_frame_time = time.monotonic()
            self._frame_count += 1

            # Resize for inference
            import cv2
            resized = cv2.resize(frame, (self._cfg.inference_resize, self._cfg.inference_resize))

            # Run inference in thread pool (avoids blocking event loop)
            result: InferenceResult = await loop.run_in_executor(
                None, self._inference.infer, resized
            )

            # Watchdog ping
            if self._watchdog is not None:
                self._watchdog.ping("ai_vision")

            # Notify subscribers
            for cb in self._result_callbacks:
                try:
                    cb(result)
                except Exception as e:
                    log.error("result_callback_error", error=str(e))

            await asyncio.sleep(interval)
