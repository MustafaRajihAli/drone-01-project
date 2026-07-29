"""Module: drone.api.server

Purpose: FastAPI HTTP server providing the ground station REST API.
Runs on the companion computer, accessible to the ground station UI at port 8000.

Endpoints:
    GET  /state                — Current drone state snapshot
    GET  /health               — System health and watchdog status
    POST /mission/upload       — Upload a coverage mission
    POST /spray/abort          — Emergency spray abort
    POST /spray/rate           — Set spray rate manually
    GET  /photo/latest         — Latest AI detection annotated frame
    GET  /docs                 — Auto-generated OpenAPI documentation

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

import structlog
import uvicorn
from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from drone.core.exceptions import (
    GeofenceViolation,
    MissionError,
    SafetyViolation,
    SprayError,
)

log = structlog.get_logger(__name__)


# ─── Request/Response Models ──────────────────────────────────────────────────


class DroneStateResponse(BaseModel):
    timestamp_s: float
    armed: bool
    mode: str
    lat: float | None = None
    lon: float | None = None
    alt_agl_m: float | None = None
    battery_v: float | None = None
    battery_pct: int | None = None
    gps_fix: int | None = None
    spray_pump: bool = False
    flow_lpm: float = 0.0
    tank_l: float = 20.0


class MissionUploadRequest(BaseModel):
    field_polygon: list[tuple[float, float]] = Field(
        ..., min_length=3, description="Field boundary as [(lat, lon), ...] pairs"
    )
    swath_m: float = Field(default=5.0, gt=0, le=20)
    altitude_m: float = Field(default=3.0, gt=0.5, le=10)
    speed_mps: float = Field(default=5.0, gt=0, le=10)


class SprayRateRequest(BaseModel):
    rate_pct: float = Field(..., ge=0, le=100)


class HealthResponse(BaseModel):
    status: str          # "healthy", "degraded", "emergency"
    uptime_s: float
    watchdog: dict[str, Any]
    version: str = "0.1.0"


# ─── Application factory ──────────────────────────────────────────────────────


def create_app(
    bridge: Any = None,
    watchdog: Any = None,
    pump: Any = None,
    planner: Any = None,
    waypoint_generator: Any = None,
) -> FastAPI:
    """Create the FastAPI application.

    Every route that claims to have *done* something requires the component that
    does it. A missing component yields 503, never a 200 with an invented result:
    an operator who presses ABORT and is told "aborted" while the pump keeps
    running is worse off than one who is told the abort path is not wired.

    Args:
        bridge: MavlinkBridge instance (None in tests).
        watchdog: Watchdog instance (None in tests).
        pump: PumpDriver used by /spray/abort and /spray/rate.
        planner: CoveragePlanner used by /mission/upload.
        waypoint_generator: WaypointGenerator that uploads to the FC. When
            absent, /mission/upload plans and validates but reports that nothing
            was uploaded.

    Returns:
        Configured FastAPI application.
    """
    _start_time = time.monotonic()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        log.info("api_server_starting")
        app.state.bridge = bridge
        app.state.watchdog = watchdog
        app.state.pump = pump
        app.state.planner = planner
        app.state.waypoint_generator = waypoint_generator
        yield
        log.info("api_server_shutdown")

    app = FastAPI(
        title="Iraq Spray Drone #01 — Ground Station API",
        description=(
            "REST API for the companion computer of the Iraq Smart Agriculture Spray Drone. "
            "Provides mission management, real-time telemetry, and spray control."
        ),
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],   # Restrict in production
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ─── Routes ────────────────────────────────────────────────────────────

    @app.get("/state", response_model=DroneStateResponse, tags=["Telemetry"])
    async def get_state() -> DroneStateResponse:
        """Return the latest drone state snapshot."""
        if app.state.bridge is None:
            raise HTTPException(status_code=503, detail="MAVLink bridge not connected")

        state = app.state.bridge.state
        summary = state.summary()
        return DroneStateResponse(
            timestamp_s=state.timestamp_s,
            armed=state.armed,
            mode=state.mode,
            lat=summary.get("lat"),
            lon=summary.get("lon"),
            alt_agl_m=summary.get("alt_agl_m"),
            battery_v=summary.get("battery_v"),
            battery_pct=summary.get("battery_pct"),
            gps_fix=summary.get("gps_fix"),
            spray_pump=state.spray.pump_active,
            flow_lpm=state.spray.flow_rate_lpm,
            tank_l=state.spray.tank_remaining_l,
        )

    @app.get("/health", response_model=HealthResponse, tags=["System"])
    async def get_health() -> HealthResponse:
        """Return system health and watchdog status."""
        watchdog_report: dict[str, Any] = {}
        system_status = "healthy"

        if app.state.watchdog is not None:
            watchdog_report = app.state.watchdog.health_report()
            system_status = app.state.watchdog.state.value

        return HealthResponse(
            status=system_status,
            uptime_s=time.monotonic() - _start_time,
            watchdog=watchdog_report,
        )

    @app.post("/spray/abort", status_code=status.HTTP_200_OK, tags=["Spray"])
    async def abort_spray() -> dict[str, str]:
        """Emergency stop the spray pump immediately.

        Returns 503 when no pump driver is wired. This endpoint must never
        report a successful abort it did not perform.
        """
        log.warning("spray_abort_requested_via_api")
        if app.state.pump is None:
            raise HTTPException(
                status_code=503,
                detail="No pump driver wired — spray abort was NOT executed. "
                "Use the physical kill switch.",
            )
        await app.state.pump.emergency_stop()
        log.critical("spray_aborted_via_api")
        return {"status": "aborted", "message": "Pump emergency stop executed"}

    @app.post("/spray/rate", status_code=status.HTTP_200_OK, tags=["Spray"])
    async def set_spray_rate(req: SprayRateRequest) -> dict[str, Any]:
        """Manually set spray rate (0 = off, 100 = max).

        The rate is applied through PumpDriver, which enforces the three-condition
        arming rule (armed, below the AGL limit, valid prescription pixel). A rate
        this endpoint could not apply is reported as an error, not acknowledged.
        """
        if app.state.pump is None:
            raise HTTPException(
                status_code=503, detail="No pump driver wired — rate NOT applied"
            )
        if app.state.bridge is None:
            raise HTTPException(
                status_code=503, detail="MAVLink bridge not connected — rate NOT applied"
            )

        try:
            applied = await app.state.pump.set_rate(
                rate_pct=req.rate_pct,
                state=app.state.bridge.state,
                prescription_active=req.rate_pct == 0,
            )
        except (SafetyViolation, SprayError) as exc:
            # A refused rate change is a 409, not a 200 with a fabricated ack.
            # PumpDriver raises SprayError for the three-condition rule and
            # SafetyViolation for watchdog faults; both mean "not applied".
            raise HTTPException(status_code=409, detail=f"Rate refused: {exc}") from exc

        log.info("spray_rate_set_via_api", rate_pct=req.rate_pct, applied=applied)
        return {"rate_pct": req.rate_pct, "applied": bool(applied), "status": "applied"}

    @app.post("/mission/upload", status_code=status.HTTP_202_ACCEPTED, tags=["Mission"])
    async def upload_mission(req: MissionUploadRequest) -> dict[str, Any]:
        """Plan a coverage mission from a field polygon and upload it to the FC.

        The polygon is planned and geofence-checked before anything reaches the
        flight controller. `waypoint_count` is the real count from the planner.
        """
        log.info(
            "mission_upload_requested",
            polygon_vertices=len(req.field_polygon),
            swath_m=req.swath_m,
        )
        if app.state.planner is None:
            raise HTTPException(
                status_code=503, detail="No coverage planner wired — mission NOT planned"
            )

        try:
            waypoints = app.state.planner.plan(req.field_polygon)
        except MissionError as exc:
            # Unflyable field: the caller's input is at fault, so 422.
            raise HTTPException(status_code=422, detail=f"Planning failed: {exc}") from exc

        if app.state.waypoint_generator is None:
            return {
                "status": "planned",
                "waypoint_count": len(waypoints),
                "uploaded": False,
                "message": "Planned and validated, but no waypoint generator is wired "
                "— nothing was uploaded to the flight controller",
            }

        try:
            uploaded_items = await app.state.waypoint_generator.upload_mission(waypoints)
        except GeofenceViolation as exc:
            raise HTTPException(status_code=409, detail=f"Geofence violation: {exc}") from exc
        except MissionError as exc:
            raise HTTPException(status_code=502, detail=f"Upload failed: {exc}") from exc

        return {
            "status": "uploaded",
            "waypoint_count": len(waypoints),
            "uploaded": True,
            "mission_items": uploaded_items,
        }

    @app.get("/photo/latest", tags=["Vision"])
    async def get_latest_photo() -> dict[str, Any]:
        """Return metadata for the latest AI detection frame.

        503 when no vision pipeline is attached — an empty detection list is
        indistinguishable from "camera offline" and must not be reported as
        "nothing detected".
        """
        detector = getattr(app.state, "detector", None)
        if detector is None:
            raise HTTPException(
                status_code=503,
                detail="No vision pipeline attached — detection state unknown",
            )
        return detector.latest_frame_metadata()

    return app


def main() -> None:
    """Entry point for `drone-api` CLI."""
    import argparse
    parser = argparse.ArgumentParser(description="Drone Ground Station API Server")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()

    app = create_app()
    uvicorn.run(app, host=args.host, port=args.port, reload=args.reload)


app = create_app()

if __name__ == "__main__":
    main()
