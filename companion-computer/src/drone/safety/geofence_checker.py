"""Module: drone.safety.geofence_checker

Purpose: Load Iraq no-fly zones from GeoJSON and validate that every planned
waypoint and the current drone position are inside the allowed operating area.

Hardware: Software-only. No direct hardware access.

Safety:
    - Waypoints inside restricted zones are REJECTED before mission upload.
    - If current position enters a no-fly zone in flight, GeofenceViolation is raised.
    - The Iraq airspace ceiling is 120 m AGL — enforced here in addition to the FC.
    - No-fly zones include: airports, oil facilities, military areas.
    - ALWAYS refresh the GeoJSON from the canonical source before flight.

Data source: companion-computer/config/iraq_nofly_zones.geojson

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog
from shapely.geometry import MultiPolygon, Point, Polygon, shape
from shapely.geometry.base import BaseGeometry

from drone.core.exceptions import GeofenceViolation
from drone.core.types import Position

log = structlog.get_logger(__name__)

MAX_ALT_AGL_M = 120.0   # Iraq civilian UAV ceiling (Section 2, Rule 7)


@dataclass(frozen=True)
class NoFlyZone:
    """A single restricted area."""

    name: str
    zone_type: str       # "airport", "military", "oil_facility", "tfr"
    geometry: BaseGeometry

    def contains(self, lat: float, lon: float) -> bool:
        return bool(self.geometry.contains(Point(lon, lat)))


@dataclass
class GeofenceConfig:
    geojson_path: Path = Path("companion-computer/config/iraq_nofly_zones.geojson")
    max_alt_agl_m: float = MAX_ALT_AGL_M


class GeofenceChecker:
    """Validate positions against Iraq no-fly zones.

    Example:
        ```python
        checker = GeofenceChecker(GeofenceConfig())
        checker.load()
        checker.assert_position_safe(position)          # current flight position
        checker.assert_waypoints_safe(waypoint_list)    # before mission upload
        ```
    """

    def __init__(self, config: GeofenceConfig | None = None) -> None:
        self._cfg = config or GeofenceConfig()
        self._zones: list[NoFlyZone] = []
        self._loaded = False

    def load(self, geojson_path: Path | None = None) -> None:
        """Load no-fly zones from GeoJSON file.

        Args:
            geojson_path: Override path (for testing). Uses config default if None.

        Raises:
            FileNotFoundError: if the GeoJSON file does not exist.
            ValueError: if the GeoJSON is malformed.
        """
        path = geojson_path or self._cfg.geojson_path
        log.info("geofence_loading", path=str(path))

        if not path.exists():
            raise FileNotFoundError(
                f"Geofence file not found: {path}. "
                "Create iraq_nofly_zones.geojson before any flight."
            )

        with path.open() as f:
            geojson: dict[str, Any] = json.load(f)

        if geojson.get("type") != "FeatureCollection":
            raise ValueError("Geofence file must be a GeoJSON FeatureCollection")

        self._zones = []
        for feature in geojson.get("features", []):
            props = feature.get("properties", {})
            try:
                geom = shape(feature["geometry"])
                if not geom.is_valid:
                    geom = geom.buffer(0)  # Fix self-intersections
                self._zones.append(
                    NoFlyZone(
                        name=props.get("name", "Unknown"),
                        zone_type=props.get("type", "restricted"),
                        geometry=geom,
                    )
                )
            except Exception as e:
                log.warning("geofence_feature_parse_error", error=str(e), props=props)

        self._loaded = True
        log.info("geofence_loaded", zone_count=len(self._zones))

    def load_from_geojson(self, geojson: dict[str, Any]) -> None:
        """Load no-fly zones directly from a GeoJSON dict (for testing)."""
        if geojson.get("type") != "FeatureCollection":
            raise ValueError("Must be a GeoJSON FeatureCollection")
        self._zones = []
        for feature in geojson.get("features", []):
            props = feature.get("properties", {})
            geom = shape(feature["geometry"])
            self._zones.append(
                NoFlyZone(
                    name=props.get("name", "Unknown"),
                    zone_type=props.get("type", "restricted"),
                    geometry=geom,
                )
            )
        self._loaded = True

    # ─── Position validation ───────────────────────────────────────────────

    def check_position(self, lat: float, lon: float, alt_agl_m: float = 0.0) -> list[str]:
        """Return list of violation messages. Empty list = safe.

        Args:
            lat: Latitude (WGS84).
            lon: Longitude (WGS84).
            alt_agl_m: Altitude above ground level in meters.

        Returns:
            List of violation strings. Empty if position is safe.
        """
        self._require_loaded()
        violations: list[str] = []

        if alt_agl_m > self._cfg.max_alt_agl_m:
            violations.append(
                f"Altitude {alt_agl_m:.1f}m AGL exceeds Iraq ceiling of {self._cfg.max_alt_agl_m}m"
            )

        for zone in self._zones:
            if zone.contains(lat, lon):
                violations.append(
                    f"Position ({lat:.6f}, {lon:.6f}) is inside restricted zone: "
                    f"{zone.name} ({zone.zone_type})"
                )

        return violations

    def assert_position_safe(self, position: Position) -> None:
        """Raise GeofenceViolation if the position is unsafe.

        Args:
            position: Drone position to validate.

        Raises:
            GeofenceViolation: if the position is inside a no-fly zone or above the ceiling.
        """
        violations = self.check_position(position.lat, position.lon, position.alt_agl_m)
        if violations:
            msg = "; ".join(violations)
            log.error("geofence_violation", violations=violations, lat=position.lat, lon=position.lon)
            raise GeofenceViolation(msg)

    def assert_waypoints_safe(
        self, waypoints: list[tuple[float, float, float]]
    ) -> None:
        """Validate a list of (lat, lon, alt_agl_m) waypoints.

        Args:
            waypoints: List of (lat, lon, alt_agl_m) tuples.

        Raises:
            GeofenceViolation: if any waypoint is inside a restricted zone.
        """
        self._require_loaded()
        all_violations: list[str] = []
        for i, (lat, lon, alt) in enumerate(waypoints):
            violations = self.check_position(lat, lon, alt)
            for v in violations:
                all_violations.append(f"WP{i}: {v}")

        if all_violations:
            log.error("geofence_mission_rejected", count=len(all_violations))
            raise GeofenceViolation(
                f"Mission rejected — {len(all_violations)} geofence violation(s):\n"
                + "\n".join(all_violations)
            )
        log.info("geofence_mission_approved", waypoint_count=len(waypoints))

    @property
    def zone_count(self) -> int:
        return len(self._zones)

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    def _require_loaded(self) -> None:
        if not self._loaded:
            raise RuntimeError(
                "GeofenceChecker.load() must be called before checking positions. "
                "Refusing to operate without no-fly zone data."
            )
