"""Tests for the inference wrapper's model-loading contract and result parsing.

Running the model itself needs Ultralytics, CUDA, and a trained weights file, so
those paths belong to the Jetson (see docs/09-field-test-checklist.md). What is
testable — and worth testing — is the trust boundary: a missing or tampered
weights file must be refused, and detections must be parsed with the right class
names.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from drone.ai_vision.inference import Detection, InferenceConfig, InferenceResult, YOLOInference
from drone.api.websocket import telemetry_websocket_endpoint
from drone.core.exceptions import ModelLoadFailed
from drone.core.types import DroneState

# CI selects unit tests by marker (pytest -m unit).
pytestmark = pytest.mark.unit


class TestDetectionGeometry:
    def test_centre_and_area(self) -> None:
        detection = Detection(
            class_id=1, class_name="dubas_bug", confidence=0.8, bbox_xyxy=(10, 20, 30, 60)
        )

        assert detection.center_xy == (20.0, 40.0)
        assert detection.area_px == pytest.approx(800.0)

    def test_result_counts_detections(self) -> None:
        result = InferenceResult(
            frame_id=3,
            timestamp_s=1.0,
            inference_time_ms=8.0,
            detections=[
                Detection(0, "red_palm_weevil", 0.9, (0, 0, 10, 10)),
                Detection(0, "red_palm_weevil", 0.8, (20, 20, 30, 30)),
            ],
        )

        assert result.detection_count == 2

    def test_an_empty_result_counts_zero(self) -> None:
        assert (
            InferenceResult(frame_id=1, timestamp_s=0.0, inference_time_ms=1.0).detection_count == 0
        )


class TestModelLoadingContract:
    def test_a_missing_weights_file_is_refused(self, tmp_path: Path) -> None:
        engine = YOLOInference(InferenceConfig(model_path=str(tmp_path / "absent.pt")))

        with pytest.raises(ModelLoadFailed, match="Model not found"):
            engine.load()

        assert not engine.is_loaded

    def test_a_checksum_mismatch_is_refused_before_the_model_is_used(self, tmp_path: Path) -> None:
        """Weights are executable content. A file that does not match its
        published digest must not be loaded, tampered or merely corrupted."""
        weights = tmp_path / "model.pt"
        weights.write_bytes(b"not the published weights")
        engine = YOLOInference(InferenceConfig(model_path=str(weights), model_sha256="00" * 32))

        with pytest.raises(ModelLoadFailed, match="checksum mismatch"):
            engine.load()

    def test_a_matching_checksum_passes_verification(self, tmp_path: Path) -> None:
        weights = tmp_path / "model.pt"
        payload = b"pretend weights"
        weights.write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()

        # Verification is a static step ahead of the Ultralytics import; calling
        # it directly keeps the test independent of the ML stack.
        YOLOInference._verify_sha256(weights, digest)  # must not raise

    def test_without_ultralytics_loading_fails_clearly(self, tmp_path: Path) -> None:
        weights = tmp_path / "model.pt"
        weights.write_bytes(b"weights")
        engine = YOLOInference(InferenceConfig(model_path=str(weights), use_tensorrt=False))

        with pytest.raises(ModelLoadFailed):
            engine.load()

    def test_class_names_start_empty(self) -> None:
        assert YOLOInference(InferenceConfig()).class_names == []


class TestResultParsing:
    @staticmethod
    def _box(class_id: int, confidence: float, xyxy: tuple[float, ...]) -> SimpleNamespace:
        scalar = lambda value: SimpleNamespace(item=lambda: value)  # noqa: E731
        return SimpleNamespace(
            cls=[scalar(class_id)],
            conf=[scalar(confidence)],
            xyxy=[SimpleNamespace(tolist=lambda: list(xyxy))],
        )

    def test_boxes_become_detections_with_class_names(self) -> None:
        engine = YOLOInference(InferenceConfig())
        engine._class_names = ["red_palm_weevil", "dubas_bug"]
        results = [SimpleNamespace(boxes=[self._box(1, 0.77, (5, 6, 25, 46))])]

        detections = engine._parse_results(results, timestamp=123.0)

        assert len(detections) == 1
        assert detections[0].class_name == "dubas_bug"
        assert detections[0].confidence == pytest.approx(0.77)
        assert detections[0].bbox_xyxy == (5.0, 6.0, 25.0, 46.0)
        assert detections[0].timestamp_s == 123.0

    def test_an_unknown_class_id_falls_back_to_its_number(self) -> None:
        """A weights file with more classes than the name list must not raise —
        an unnamed class is still a detection."""
        engine = YOLOInference(InferenceConfig())
        engine._class_names = ["red_palm_weevil"]
        results = [SimpleNamespace(boxes=[self._box(9, 0.5, (0, 0, 1, 1))])]

        detections = engine._parse_results(results, timestamp=1.0)

        assert detections[0].class_name == "9"

    def test_a_result_without_boxes_is_skipped(self) -> None:
        engine = YOLOInference(InferenceConfig())

        assert engine._parse_results([SimpleNamespace(boxes=None)], timestamp=1.0) == []


class TestTelemetryWebSocketEndpoint:
    @pytest.mark.asyncio
    async def test_the_endpoint_streams_state_until_the_client_disconnects(self) -> None:
        websocket = MagicMock()
        websocket.accept = AsyncMock()
        websocket.send_text = AsyncMock()
        bridge = MagicMock()
        bridge.state = DroneState(timestamp_s=time.time(), armed=True, mode="AUTO")

        task = asyncio.create_task(telemetry_websocket_endpoint(websocket, bridge))
        await asyncio.sleep(0.25)  # 5 Hz => at least one push
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        websocket.accept.assert_awaited_once()
        assert websocket.send_text.await_count >= 1
        assert '"type": "state"' in websocket.send_text.await_args.args[0]

    @pytest.mark.asyncio
    async def test_a_send_failure_ends_the_stream_without_raising(self) -> None:
        websocket = MagicMock()
        websocket.accept = AsyncMock()
        websocket.send_text = AsyncMock(side_effect=RuntimeError("client vanished"))
        bridge = MagicMock()
        bridge.state = DroneState(timestamp_s=time.time(), armed=False, mode="LOITER")

        await telemetry_websocket_endpoint(websocket, bridge)  # must not raise

    @pytest.mark.asyncio
    async def test_without_a_bridge_the_socket_stays_open_but_silent(self) -> None:
        websocket = MagicMock()
        websocket.accept = AsyncMock()
        websocket.send_text = AsyncMock()

        task = asyncio.create_task(telemetry_websocket_endpoint(websocket, None))
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        websocket.send_text.assert_not_awaited()
