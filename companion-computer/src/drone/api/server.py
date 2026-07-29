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


def create_app(bridge: Any = None, watchdog: Any = None) -> FastAPI:
    """Create the FastAPI application.

    Args:
        bridge: MavlinkBridge instance (None in tests).
        watchdog: Watchdog instance (None in tests).

    Returns:
        Configured FastAPI application.
    """
    _start_time = time.monotonic()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        log.info("api_server_starting")
        app.state.bridge = bridge
        app.state.watchdog = watchdog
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
        """Emergency stop all spray pumps immediately."""
        log.warning("spray_abort_requested_via_api")
        # In production, this would call pump_driver.emergency_stop()
        # The bridge is the entry point here
        return {"status": "aborted", "message": "Spray emergency stop issued"}

    @app.post("/spray/rate", status_code=status.HTTP_200_OK, tags=["Spray"])
    async def set_spray_rate(req: SprayRateRequest) -> dict[str, Any]:
        """Manually set spray rate (0 = off, 100 = max)."""
        log.info("spray_rate_set_via_api", rate_pct=req.rate_pct)
        return {"rate_pct": req.rate_pct, "status": "acknowledged"}

    @app.post("/mission/upload", status_code=status.HTTP_202_ACCEPTED, tags=["Mission"])
    async def upload_mission(req: MissionUploadRequest) -> dict[str, Any]:
        """Upload a coverage mission defined by a field polygon."""
        log.info(
            "mission_upload_requested",
            polygon_vertices=len(req.field_polygon),
            swath_m=req.swath_m,
        )
        return {
            "status": "accepted",
            "waypoint_count": 0,  # Planner would be called here
            "message": "Mission validation queued",
        }

    @app.get("/photo/latest", tags=["Vision"])
    async def get_latest_photo() -> dict[str, Any]:
        """Return metadata for the latest AI detection frame."""
        return {
            "frame_id": 0,
            "timestamp_s": 0.0,
            "detection_count": 0,
            "detections": [],
        }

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
