"""Module: drone.mission_planner.coverage_planner

Purpose: Generate boustrophedon (lawnmower) coverage paths over a polygon field.
Optimizes track direction to minimize path length and turnaround count.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import NamedTuple

import structlog
from shapely.geometry import LineString, Polygon

from drone.core.exceptions import CoveragePlanningError
from drone.prescription_map.coordinate_utils import (
    NEDPoint,
    latlon_to_ned,
    ned_to_latlon,
)

log = structlog.get_logger(__name__)


class Waypoint(NamedTuple):
    lat: float
    lon: float
    alt_m: float
    speed_mps: float = 5.0    # Default mission cruise speed


@dataclass
class CoverageConfig:
    swath_width_m: float = 5.0          # Distance between parallel tracks (m)
    altitude_m: float = 3.0             # AGL altitude for spray passes
    turn_radius_m: float = 3.0          # Minimum turn radius
    speed_mps: float = 5.0              # Cruise speed during spray
    turn_speed_mps: float = 3.0         # Speed during turns
    entry_bearing_deg: float | None = None  # None = auto-optimize direction
    margin_m: float = 1.0               # Buffer inside field boundary


class CoveragePlanner:
    """Generate boustrophedon coverage paths for a polygon field.

    Example:
        ```python
        planner = CoveragePlanner(CoverageConfig(swath_width_m=5.0))
        field = [(33.30, 44.40), (33.31, 44.40), (33.31, 44.41), (33.30, 44.41)]
        waypoints = planner.plan(field)
        ```
    """

    def __init__(self, config: CoverageConfig | None = None) -> None:
        self._cfg = config or CoverageConfig()

    def plan(
        self,
        field_polygon: list[tuple[float, float]],  # (lat, lon) pairs
        ref_alt_m: float = 0.0,
    ) -> list[Waypoint]:
        """Generate a complete coverage path for the field polygon.

        Args:
            field_polygon: List of (lat, lon) pairs defining the field boundary.
                          Must be at least 3 points. Auto-closed.
            ref_alt_m: Reference altitude MSL for the field.

        Returns:
            Ordered list of Waypoints for mission upload.

        Raises:
            CoveragePlanningError: if the field is too small or invalid.
        """
        if len(field_polygon) < 3:
            raise CoveragePlanningError("Field polygon must have at least 3 vertices")

        # Use first vertex as NED reference
        ref_lat, ref_lon = field_polygon[0]

        # Convert to NED (meters) for geometric operations
        ned_points = [
            latlon_to_ned(lat, lon, ref_lat, ref_lon)
            for lat, lon in field_polygon
        ]
        ned_polygon_2d = [(p.north, p.east) for p in ned_points]

        shapely_poly = Polygon(ned_polygon_2d)
        if not shapely_poly.is_valid:
            shapely_poly = shapely_poly.buffer(0)

        if shapely_poly.area < 100:  # < 100 m² is too small to fly
            raise CoveragePlanningError(
                f"Field area {shapely_poly.area:.0f} m² is too small for spray operations"
            )

        # Determine optimal track direction
        bearing = self._optimize_bearing(shapely_poly)

        # Generate parallel tracks
        tracks = self._generate_tracks(shapely_poly, bearing)

        if not tracks:
            raise CoveragePlanningError("Could not generate any coverage tracks for this field")

        # Order tracks in boustrophedon pattern
        ordered_tracks = self._order_boustrophedon(tracks)

        # Convert back to WGS84 waypoints
        waypoints: list[Waypoint] = []
        for track in ordered_tracks:
            for north, east in track:
                lat, lon, _alt = ned_to_latlon(
                    NEDPoint(north=north, east=east, down=0.0),
                    ref_lat, ref_lon, ref_alt_m,
                )
                waypoints.append(Waypoint(
                    lat=lat,
                    lon=lon,
                    alt_m=ref_alt_m + self._cfg.altitude_m,
                    speed_mps=self._cfg.speed_mps,
                ))

        log.info(
            "coverage_plan_generated",
            field_area_ha=round(shapely_poly.area / 10_000, 2),
            track_count=len(ordered_tracks),
            waypoint_count=len(waypoints),
            swath_m=self._cfg.swath_width_m,
        )
        return waypoints

    def _optimize_bearing(self, polygon: Polygon) -> float:
        """Find the track bearing that minimizes the number of turns."""
        if self._cfg.entry_bearing_deg is not None:
            return self._cfg.entry_bearing_deg

        # Test 18 bearings at 10° increments; pick the one with fewest tracks
        best_bearing = 0.0
        best_count = float("inf")

        for deg in range(0, 180, 10):
            tracks = self._generate_tracks(polygon, float(deg))
            if len(tracks) < best_count:
                best_count = len(tracks)
                best_bearing = float(deg)

        return best_bearing

    def _generate_tracks(self, polygon: Polygon, bearing_deg: float) -> list[list[tuple[float, float]]]:
        """Generate parallel scan lines across the polygon at the given bearing."""
        bounds = polygon.bounds  # (minx, miny, maxx, maxy) — but in NED it's (N, E)
        bearing_rad = math.radians(bearing_deg)

        # Create scan lines perpendicular to the bearing across the bounding box
        diag = math.sqrt((bounds[2] - bounds[0]) ** 2 + (bounds[3] - bounds[1]) ** 2)
        cx = (bounds[0] + bounds[2]) / 2
        cy = (bounds[1] + bounds[3]) / 2

        tracks: list[list[tuple[float, float]]] = []
        perp_bearing = bearing_rad + math.pi / 2
        step = self._cfg.swath_width_m

        offset = -diag
        while offset <= diag:
            # Line center point perpendicular to bearing
            px = cx + offset * math.cos(perp_bearing)
            py = cy + offset * math.sin(perp_bearing)

            # Line endpoints along bearing direction
            x1 = px + diag * math.cos(bearing_rad)
            y1 = py + diag * math.sin(bearing_rad)
            x2 = px - diag * math.cos(bearing_rad)
            y2 = py - diag * math.sin(bearing_rad)

            scan_line = LineString([(x1, y1), (x2, y2)])
            clipped = polygon.intersection(scan_line)

            if not clipped.is_empty:
                if clipped.geom_type == "LineString":
                    coords = list(clipped.coords)
                    if len(coords) >= 2:
                        tracks.append([(c[0], c[1]) for c in coords])
                elif clipped.geom_type == "MultiLineString":
                    for line in clipped.geoms:
                        coords = list(line.coords)
                        if len(coords) >= 2:
                            tracks.append([(c[0], c[1]) for c in coords])

            offset += step

        return tracks

    def _order_boustrophedon(
        self, tracks: list[list[tuple[float, float]]]
    ) -> list[list[tuple[float, float]]]:
        """Order tracks and reverse alternating ones for boustrophedon pattern."""
        ordered: list[list[tuple[float, float]]] = []
        for i, track in enumerate(tracks):
            if i % 2 == 1:
                ordered.append(list(reversed(track)))
            else:
                ordered.append(track)
        return ordered
