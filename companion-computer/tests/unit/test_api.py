"""Unit tests for the ground station API.

The governing rule these tests enforce: an endpoint must never report having
done something it did not do. /spray/abort previously returned
`{"status": "aborted"}` unconditionally — including when no pump driver was
attached — which tells an operator the spray stopped when it did not.
"""

from __future__ import annotations

import time
from unittest.mock import AsyncMock, MagicMock

import pytest
from drone.api.server import create_app
from drone.api.websocket import ConnectionManager
from drone.core.exceptions import CoveragePlanningError, GeofenceViolation, MissionError
from drone.core.types import Battery, DroneState, GPSFix, Position, SprayState
from drone.mission_planner.coverage_planner import Waypoint
from fastapi.testclient import TestClient

# CI selects unit tests by marker (pytest -m unit).
pytestmark = pytest.mark.unit

FIELD = [(33.3000, 44.4000), (33.3010, 44.4000), (33.3010, 44.4012), (33.3000, 44.4012)]


def _state() -> DroneState:
    return DroneState(
        timestamp_s=time.time(),
        armed=True,
        mode="AUTO",
        position=Position(lat=33.31, lon=44.40, alt_msl_m=45.0, alt_agl_m=3.0, heading_deg=90.0),
        battery=Battery(voltage_v=48.0, current_a=10.0, percentage=85, cell_voltages_v=[4.0] * 12),
        gps=GPSFix(fix_type=6, satellites=18, hdop=0.7, vdop=1.0),
        spray=SprayState(pump_active=True, flow_rate_lpm=2.0, tank_remaining_l=15.0),
    )


def _bridge() -> MagicMock:
    bridge = MagicMock()
    bridge.state = _state()
    return bridge


class TestTelemetryRoutes:
    def test_state_returns_503_without_a_bridge(self) -> None:
        with TestClient(create_app()) as client:
            response = client.get("/state")

        assert response.status_code == 503
        assert "bridge" in response.json()["detail"].lower()

    def test_state_returns_the_current_snapshot(self) -> None:
        with TestClient(create_app(bridge=_bridge())) as client:
            response = client.get("/state")

        assert response.status_code == 200
        body = response.json()
        assert body["armed"] is True
        assert body["mode"] == "AUTO"
        assert body["lat"] == pytest.approx(33.31)
        assert body["spray_pump"] is True
        assert body["tank_l"] == pytest.approx(15.0)

    def test_health_reports_healthy_without_a_watchdog(self) -> None:
        with TestClient(create_app()) as client:
            response = client.get("/health")

        assert response.status_code == 200
        assert response.json()["status"] == "healthy"
        assert response.json()["uptime_s"] >= 0

    def test_health_surfaces_the_watchdog_state(self) -> None:
        watchdog = MagicMock()
        watchdog.health_report.return_value = {"modules": {"spray": "alive"}}
        watchdog.state.value = "emergency"

        with TestClient(create_app(watchdog=watchdog)) as client:
            response = client.get("/health")

        assert response.json()["status"] == "emergency"
        assert response.json()["watchdog"] == {"modules": {"spray": "alive"}}


class TestSprayRoutes:
    def test_abort_without_a_pump_reports_failure_not_success(self) -> None:
        """The regression that matters most in this file: no pump wired must not
        produce a 200 "aborted"."""
        with TestClient(create_app()) as client:
            response = client.post("/spray/abort")

        assert response.status_code == 503
        assert "NOT executed" in response.json()["detail"]

    def test_abort_calls_the_pump_emergency_stop(self) -> None:
        pump = MagicMock()
        pump.emergency_stop = AsyncMock()

        with TestClient(create_app(pump=pump)) as client:
            response = client.post("/spray/abort")

        assert response.status_code == 200
        assert response.json()["status"] == "aborted"
        pump.emergency_stop.assert_awaited_once()

    def test_rate_without_a_pump_is_503(self) -> None:
        with TestClient(create_app(bridge=_bridge())) as client:
            response = client.post("/spray/rate", json={"rate_pct": 50})

        assert response.status_code == 503
        assert "NOT applied" in response.json()["detail"]

    def test_rate_without_a_bridge_is_503(self) -> None:
        pump = MagicMock()
        pump.set_rate = AsyncMock(return_value=True)

        with TestClient(create_app(pump=pump)) as client:
            response = client.post("/spray/rate", json={"rate_pct": 50})

        assert response.status_code == 503

    def test_rate_is_applied_through_the_pump_driver(self) -> None:
        pump = MagicMock()
        pump.set_rate = AsyncMock(return_value=True)

        with TestClient(create_app(bridge=_bridge(), pump=pump)) as client:
            response = client.post("/spray/rate", json={"rate_pct": 40})

        assert response.status_code == 200
        assert response.json() == {"rate_pct": 40.0, "applied": True, "status": "applied"}
        pump.set_rate.assert_awaited_once()

    def test_a_rate_refused_by_the_safety_rule_is_a_409(self) -> None:
        from drone.core.exceptions import SafetyViolation

        pump = MagicMock()
        pump.set_rate = AsyncMock(side_effect=SafetyViolation("not armed"))

        with TestClient(create_app(bridge=_bridge(), pump=pump)) as client:
            response = client.post("/spray/rate", json={"rate_pct": 60})

        assert response.status_code == 409
        assert "refused" in response.json()["detail"].lower()

    @pytest.mark.parametrize("rate", [-1, 101])
    def test_out_of_range_rates_are_rejected_by_validation(self, rate: int) -> None:
        with TestClient(create_app()) as client:
            response = client.post("/spray/rate", json={"rate_pct": rate})

        assert response.status_code == 422


class TestMissionRoutes:
    def test_upload_without_a_planner_is_503(self) -> None:
        with TestClient(create_app()) as client:
            response = client.post("/mission/upload", json={"field_polygon": FIELD})

        assert response.status_code == 503
        assert "NOT planned" in response.json()["detail"]

    def test_upload_reports_the_real_waypoint_count(self) -> None:
        """Previously this returned waypoint_count 0 with status "accepted"
        regardless of the polygon."""
        planner = MagicMock()
        planner.plan.return_value = [
            Waypoint(lat=33.30, lon=44.40, alt_m=3.0),
            Waypoint(lat=33.31, lon=44.40, alt_m=3.0),
        ]

        with TestClient(create_app(planner=planner)) as client:
            response = client.post("/mission/upload", json={"field_polygon": FIELD})

        body = response.json()
        assert body["waypoint_count"] == 2
        assert body["uploaded"] is False
        assert "nothing was uploaded" in body["message"]

    def test_upload_sends_the_mission_when_a_generator_is_wired(self) -> None:
        planner = MagicMock()
        planner.plan.return_value = [Waypoint(lat=33.30, lon=44.40, alt_m=3.0)]
        generator = MagicMock()
        generator.upload_mission = AsyncMock(return_value=4)

        with TestClient(create_app(planner=planner, waypoint_generator=generator)) as client:
            response = client.post("/mission/upload", json={"field_polygon": FIELD})

        body = response.json()
        assert body["uploaded"] is True
        assert body["mission_items"] == 4
        generator.upload_mission.assert_awaited_once()

    def test_an_unflyable_field_is_a_422(self) -> None:
        planner = MagicMock()
        planner.plan.side_effect = CoveragePlanningError("field too small")

        with TestClient(create_app(planner=planner)) as client:
            response = client.post("/mission/upload", json={"field_polygon": FIELD})

        assert response.status_code == 422
        assert "too small" in response.json()["detail"]

    def test_a_geofence_violation_is_a_409(self) -> None:
        planner = MagicMock()
        planner.plan.return_value = [Waypoint(lat=33.30, lon=44.40, alt_m=3.0)]
        generator = MagicMock()
        generator.upload_mission = AsyncMock(
            side_effect=GeofenceViolation("waypoint inside Baghdad International")
        )

        with TestClient(create_app(planner=planner, waypoint_generator=generator)) as client:
            response = client.post("/mission/upload", json={"field_polygon": FIELD})

        assert response.status_code == 409
        assert "Baghdad" in response.json()["detail"]

    def test_an_upload_failure_is_a_502(self) -> None:
        planner = MagicMock()
        planner.plan.return_value = [Waypoint(lat=33.30, lon=44.40, alt_m=3.0)]
        generator = MagicMock()
        generator.upload_mission = AsyncMock(side_effect=MissionError("serial closed"))

        with TestClient(create_app(planner=planner, waypoint_generator=generator)) as client:
            response = client.post("/mission/upload", json={"field_polygon": FIELD})

        assert response.status_code == 502

    def test_a_two_vertex_polygon_is_rejected_by_validation(self) -> None:
        with TestClient(create_app()) as client:
            response = client.post(
                "/mission/upload", json={"field_polygon": [[33.30, 44.40], [33.31, 44.40]]}
            )

        assert response.status_code == 422


class TestVisionRoute:
    def test_no_vision_pipeline_is_503_not_an_empty_detection_list(self) -> None:
        """ "No detections" and "camera offline" must not look identical."""
        with TestClient(create_app()) as client:
            response = client.get("/photo/latest")

        assert response.status_code == 503
        assert "unknown" in response.json()["detail"]

    def test_detector_metadata_is_returned_when_attached(self) -> None:
        detector = MagicMock()
        detector.latest_frame_metadata.return_value = {
            "frame_id": 42,
            "detection_count": 1,
            "detections": [{"class": "dubas_bug", "confidence": 0.91}],
        }
        app = create_app()

        with TestClient(app) as client:
            app.state.detector = detector
            response = client.get("/photo/latest")

        assert response.status_code == 200
        assert response.json()["frame_id"] == 42


class TestConnectionManager:
    @pytest.mark.asyncio
    async def test_connect_accepts_and_tracks_the_client(self) -> None:
        manager = ConnectionManager()
        websocket = MagicMock()
        websocket.accept = AsyncMock()

        await manager.connect(websocket)

        websocket.accept.assert_awaited_once()
        assert manager.client_count == 1

    @pytest.mark.asyncio
    async def test_broadcast_reaches_every_client(self) -> None:
        manager = ConnectionManager()
        clients = []
        for _ in range(3):
            websocket = MagicMock()
            websocket.accept = AsyncMock()
            websocket.send_text = AsyncMock()
            await manager.connect(websocket)
            clients.append(websocket)

        await manager.broadcast({"type": "state", "armed": True})

        for websocket in clients:
            websocket.send_text.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_a_dead_client_is_dropped_not_retried_forever(self) -> None:
        manager = ConnectionManager()
        healthy = MagicMock()
        healthy.accept = AsyncMock()
        healthy.send_text = AsyncMock()
        dead = MagicMock()
        dead.accept = AsyncMock()
        dead.send_text = AsyncMock(side_effect=RuntimeError("closed"))
        await manager.connect(healthy)
        await manager.connect(dead)

        await manager.broadcast({"type": "state"})

        assert manager.client_count == 1

    @pytest.mark.asyncio
    async def test_broadcast_with_no_clients_is_a_no_op(self) -> None:
        await ConnectionManager().broadcast({"type": "state"})  # must not raise

    def test_disconnecting_an_unknown_client_is_ignored(self) -> None:
        manager = ConnectionManager()

        manager.disconnect(MagicMock())  # must not raise

        assert manager.client_count == 0
