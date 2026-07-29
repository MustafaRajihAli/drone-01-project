"""Module: drone.prescription_map.coordinate_utils

Purpose: WGS84 ↔ UTM ↔ local NED coordinate transformations.
Used by prescription map engine and mission planner.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import pyproj

# Iraq falls mostly in UTM Zone 38N (EPSG:32638)
IRAQ_UTM_CRS = "EPSG:32638"
WGS84_CRS = "EPSG:4326"

_wgs84_to_utm38n = pyproj.Transformer.from_crs(WGS84_CRS, IRAQ_UTM_CRS, always_xy=True)
_utm38n_to_wgs84 = pyproj.Transformer.from_crs(IRAQ_UTM_CRS, WGS84_CRS, always_xy=True)


@dataclass(frozen=True)
class UTMPoint:
    easting: float    # meters
    northing: float   # meters
    zone: str = "38N"


@dataclass(frozen=True)
class NEDPoint:
    """Position relative to a reference origin in NED frame (meters)."""
    north: float
    east: float
    down: float = 0.0


def wgs84_to_utm(lat: float, lon: float) -> UTMPoint:
    """Convert WGS84 lat/lon to UTM easting/northing (Iraq Zone 38N).

    Args:
        lat: Latitude in decimal degrees.
        lon: Longitude in decimal degrees.

    Returns:
        UTMPoint with easting/northing in meters.
    """
    easting, northing = _wgs84_to_utm38n.transform(lon, lat)
    return UTMPoint(easting=easting, northing=northing)


def utm_to_wgs84(easting: float, northing: float) -> tuple[float, float]:
    """Convert UTM Zone 38N to WGS84.

    Returns:
        (lat, lon) in decimal degrees.
    """
    lon, lat = _utm38n_to_wgs84.transform(easting, northing)
    return lat, lon


def latlon_to_ned(
    lat: float,
    lon: float,
    ref_lat: float,
    ref_lon: float,
    alt_m: float = 0.0,
    ref_alt_m: float = 0.0,
) -> NEDPoint:
    """Convert WGS84 lat/lon to local NED frame relative to a reference point.

    Uses the flat-Earth approximation — valid for distances < 10 km.

    Args:
        lat: Target latitude.
        lon: Target longitude.
        ref_lat: Reference origin latitude.
        ref_lon: Reference origin longitude.
        alt_m: Target altitude MSL (m).
        ref_alt_m: Reference altitude MSL (m).

    Returns:
        NEDPoint in meters.
    """
    r_earth = 6_378_137.0  # WGS84 semi-major axis
    d_lat = math.radians(lat - ref_lat)
    d_lon = math.radians(lon - ref_lon)
    ref_lat_rad = math.radians(ref_lat)

    north = d_lat * r_earth
    east = d_lon * r_earth * math.cos(ref_lat_rad)
    down = -(alt_m - ref_alt_m)

    return NEDPoint(north=north, east=east, down=down)


def ned_to_latlon(
    ned: NEDPoint,
    ref_lat: float,
    ref_lon: float,
    ref_alt_m: float = 0.0,
) -> tuple[float, float, float]:
    """Convert NED offset to WGS84 lat/lon/alt.

    Args:
        ned: NED offset from reference in meters.
        ref_lat: Reference origin latitude.
        ref_lon: Reference origin longitude.
        ref_alt_m: Reference altitude MSL (m).

    Returns:
        (lat, lon, alt_m) in decimal degrees and meters.
    """
    r_earth = 6_378_137.0
    ref_lat_rad = math.radians(ref_lat)

    lat = ref_lat + math.degrees(ned.north / r_earth)
    lon = ref_lon + math.degrees(ned.east / (r_earth * math.cos(ref_lat_rad)))
    alt = ref_alt_m - ned.down

    return lat, lon, alt


def haversine_distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two points in meters."""
    r = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial bearing from point 1 to point 2, in degrees (0 = North, 90 = East)."""
    lat1_r, lat2_r = math.radians(lat1), math.radians(lat2)
    d_lon = math.radians(lon2 - lon1)
    x = math.sin(d_lon) * math.cos(lat2_r)
    y = math.cos(lat1_r) * math.sin(lat2_r) - math.sin(lat1_r) * math.cos(lat2_r) * math.cos(d_lon)
    return (math.degrees(math.atan2(x, y)) + 360) % 360
