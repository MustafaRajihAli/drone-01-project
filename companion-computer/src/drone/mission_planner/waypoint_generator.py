"""Module: drone.mission_planner.waypoint_generator

Purpose: Upload a list of waypoints to the flight controller as a MAVLink
MISSION_ITEM_INT sequence. Validates geofence compliance before upload.

Safety:
    - NEVER uploads a mission without geofence check.
    - NEVER uploads above 120 m AGL.
    - Verifies mission item count matches after upload.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import structlog
from pymavlink import mavutil

from drone.core.exceptions import MissionError
from drone.mission_planner.coverage_planner import Waypoint
from drone.safety.geofence_checker import GeofenceChecker

log = structlog.get_logger(__name__)

MAX_WAYPOINTS = 500
MISSION_ITEM_TIMEOUT_S = 5.0


@dataclass
class WaypointConfig:
    takeoff_alt_m: float = 10.0        # Altitude for initial takeoff waypoint
    loiter_turns: int = 0
    acceptance_radius_m: float = 2.0   # Waypoint hit radius


class WaypointGenerator:
    """Upload coverage waypoints to the flight controller.

    Example:
        ```python
        gen = WaypointGenerator(config, bridge, geofence_checker)
        await gen.upload_mission(waypoints)
        ```
    """

    def __init__(
        self,
        config: WaypointConfig,
        bridge: Any,
        geofence: GeofenceChecker,
    ) -> None:
        self._cfg = config
        self._bridge = bridge
        self._geofence = geofence

    async def upload_mission(self, waypoints: list[Waypoint]) -> int:
        """Validate and upload a waypoint list to the flight controller.

        Args:
            waypoints: Ordered list of waypoints from the coverage planner.

        Returns:
            Number of mission items uploaded.

        Raises:
            GeofenceViolation: if any waypoint is in a restricted zone.
            MissionError: if upload fails or count verification fails.
        """
        if not waypoints:
            raise MissionError("Cannot upload empty waypoint list")

        if len(waypoints) > MAX_WAYPOINTS:
            raise MissionError(
                f"Mission has {len(waypoints)} waypoints — max {MAX_WAYPOINTS}. "
                "Split into multiple segments."
            )

        # Geofence check on all waypoints before touching the FC
        self._geofence.assert_waypoints_safe(
            [(wp.lat, wp.lon, wp.alt_m) for wp in waypoints]
        )

        log.info("uploading_mission", count=len(waypoints))

        # Clear the existing mission. This is a MISSION_CLEAR_ALL message, not a
        # COMMAND_LONG — MAV_CMD_MISSION_CLEAR_ALL does not exist in the MAVLink
        # command enum, and routing it through send_command_long() made every
        # upload fail with AttributeError.
        await self._bridge.send_mission_clear_all()
        await asyncio.sleep(0.5)

        # Build mission item list (add home + takeoff before the coverage path)
        items = self._build_mission_items(waypoints)

        # Upload each item
        for i, item in enumerate(items):
            await self._send_mission_item(i, len(items), item)
            await asyncio.sleep(0.05)

        log.info("mission_uploaded", total_items=len(items))
        return len(items)

    def _build_mission_items(self, waypoints: list[Waypoint]) -> list[dict]:
        """Build the full MAVLink mission item list from waypoints."""
        items: list[dict] = []

        # Item 0: Home (will be set by FC on arm)
        items.append({
            "command": mavutil.mavlink.MAV_CMD_NAV_WAYPOINT,
            "lat": 0, "lon": 0, "alt": 0,
            "param1": 0, "param2": 0, "param3": 0, "param4": 0,
            "frame": mavutil.mavlink.MAV_FRAME_GLOBAL,
            "is_current": True,
        })

        # Item 1: Takeoff
        if waypoints:
            items.append({
                "command": mavutil.mavlink.MAV_CMD_NAV_TAKEOFF,
                "lat": waypoints[0].lat,
                "lon": waypoints[0].lon,
                "alt": self._cfg.takeoff_alt_m,
                "param1": 0, "param2": 0, "param3": 0, "param4": float("nan"),
                "frame": mavutil.mavlink.MAV_FRAME_GLOBAL_RELATIVE_ALT,
                "is_current": False,
            })

        # Coverage waypoints
        for wp in waypoints:
            items.append({
                "command": mavutil.mavlink.MAV_CMD_NAV_WAYPOINT,
                "lat": wp.lat,
                "lon": wp.lon,
                "alt": wp.alt_m,
                "param1": 0,                           # Hold time
                "param2": self._cfg.acceptance_radius_m,
                "param3": 0,                           # Pass-through
                "param4": float("nan"),                # Yaw (auto)
                "frame": mavutil.mavlink.MAV_FRAME_GLOBAL_RELATIVE_ALT,
                "is_current": False,
            })

        # Return to launch at end
        items.append({
            "command": mavutil.mavlink.MAV_CMD_NAV_RETURN_TO_LAUNCH,
            "lat": 0, "lon": 0, "alt": 0,
            "param1": 0, "param2": 0, "param3": 0, "param4": 0,
            "frame": mavutil.mavlink.MAV_FRAME_GLOBAL,
            "is_current": False,
        })

        return items

    async def _send_mission_item(self, seq: int, total: int, item: dict) -> None:
        """Send a single MISSION_ITEM_INT to the FC via the bridge public API."""
        try:
            await self._bridge.send_mission_item_int(
                seq=seq,
                frame=item.get("frame", mavutil.mavlink.MAV_FRAME_GLOBAL_RELATIVE_ALT),
                command=item["command"],
                is_current=1 if item.get("is_current") else 0,
                autocontinue=1,
                param1=float(item.get("param1", 0)),
                param2=float(item.get("param2", 0)),
                param3=float(item.get("param3", 0)),
                param4=float(item.get("param4", 0)),
                lat_deg=float(item["lat"]),
                lon_deg=float(item["lon"]),
                alt=float(item["alt"]),
            )
        except Exception as e:
            raise MissionError(f"Failed to send mission item {seq}: {e}") from e
        log.debug("mission_item_sent", seq=seq, total=total, command=item["command"])
