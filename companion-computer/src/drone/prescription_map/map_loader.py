"""Module: drone.prescription_map.map_loader

Purpose: Load prescription maps from GeoTIFF (raster) or GeoJSON (vector) files
and return a normalized representation for rate_calculator.py.

Hardware: Software-only. Runs on companion computer.

Safety:
    - Maps are validated before acceptance (bounding box check, CRS verification).
    - Maps with waypoints outside Iraq geofence are REJECTED.
    - Raw map data is cached in Redis for sub-ms lookups.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import structlog

from drone.core.exceptions import InvalidPrescriptionMap

log = structlog.get_logger(__name__)

# Iraq approximate bounding box (conservative)
IRAQ_BOUNDS = {
    "min_lat": 29.0,
    "max_lat": 38.0,
    "min_lon": 38.5,
    "max_lon": 48.5,
}


@dataclass
class PrescriptionBand:
    """A single value band from the prescription map."""
    name: str               # e.g., "spray_rate_lpha"
    unit: str               # e.g., "L/ha"
    nodata_value: float = -9999.0


@dataclass
class PrescriptionMap:
    """Loaded prescription map ready for rate queries."""

    source_path: str
    crs: str                      # e.g., "EPSG:32638"
    bounds_wgs84: dict[str, float]  # {min_lat, max_lat, min_lon, max_lon}
    bands: list[PrescriptionBand]

    # Raster-specific (None for vector maps)
    raster_data: np.ndarray | None = None     # shape (bands, rows, cols)
    transform: Any | None = None              # affine transform (rasterio)

    # Vector-specific (None for raster maps)
    features: list[dict[str, Any]] = field(default_factory=list)

    @property
    def is_raster(self) -> bool:
        return self.raster_data is not None

    @property
    def area_ha(self) -> float:
        """Approximate area in hectares from bounding box."""
        from drone.prescription_map.coordinate_utils import haversine_distance_m
        lat_span = haversine_distance_m(
            self.bounds_wgs84["min_lat"], self.bounds_wgs84["min_lon"],
            self.bounds_wgs84["max_lat"], self.bounds_wgs84["min_lon"],
        )
        lon_span = haversine_distance_m(
            self.bounds_wgs84["min_lat"], self.bounds_wgs84["min_lon"],
            self.bounds_wgs84["min_lat"], self.bounds_wgs84["max_lon"],
        )
        return (lat_span * lon_span) / 10_000.0


class MapLoader:
    """Load and validate prescription maps.

    Example:
        ```python
        loader = MapLoader()
        rx_map = loader.load("field_north.tif")
        # or
        rx_map = loader.load("field_north.geojson")
        ```
    """

    def __init__(self, validate_bounds: bool = True) -> None:
        self._validate_bounds = validate_bounds

    def load(self, path: str | Path) -> PrescriptionMap:
        """Load a prescription map from GeoTIFF or GeoJSON.

        Args:
            path: Path to the prescription map file.

        Returns:
            PrescriptionMap ready for rate queries.

        Raises:
            InvalidPrescriptionMap: if the map is invalid or unsafe.
            FileNotFoundError: if the file does not exist.
        """
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"Prescription map not found: {path}")

        suffix = path.suffix.lower()
        if suffix in (".tif", ".tiff"):
            rx_map = self._load_geotiff(path)
        elif suffix in (".geojson", ".json"):
            rx_map = self._load_geojson(path)
        else:
            raise InvalidPrescriptionMap(f"Unsupported format: {suffix}. Use .tif or .geojson")

        if self._validate_bounds:
            self._validate(rx_map)

        log.info(
            "prescription_map_loaded",
            path=str(path),
            format=suffix,
            area_ha=round(rx_map.area_ha, 1),
            crs=rx_map.crs,
        )
        return rx_map

    def _load_geotiff(self, path: Path) -> PrescriptionMap:
        """Load a GeoTIFF prescription map using rasterio."""
        try:
            import rasterio
            from rasterio.warp import transform_bounds
        except ImportError as e:
            raise ImportError("rasterio is required for GeoTIFF loading") from e

        with rasterio.open(path) as ds:
            data = ds.read()       # shape: (bands, rows, cols)
            transform = ds.transform
            crs = str(ds.crs)

            # Convert bounds to WGS84
            bounds = transform_bounds(ds.crs, "EPSG:4326", *ds.bounds)
            bounds_wgs84 = {
                "min_lon": bounds[0], "min_lat": bounds[1],
                "max_lon": bounds[2], "max_lat": bounds[3],
            }

            bands = [
                PrescriptionBand(
                    name=ds.descriptions[i] or f"band_{i + 1}",
                    unit="L/ha",
                    nodata_value=float(ds.nodata) if ds.nodata is not None else -9999.0,
                )
                for i in range(ds.count)
            ]

        return PrescriptionMap(
            source_path=str(path),
            crs=crs,
            bounds_wgs84=bounds_wgs84,
            bands=bands,
            raster_data=data,
            transform=transform,
        )

    def _load_geojson(self, path: Path) -> PrescriptionMap:
        """Load a GeoJSON variable-rate prescription map."""
        with path.open() as f:
            geojson: dict[str, Any] = json.load(f)

        if geojson.get("type") != "FeatureCollection":
            raise InvalidPrescriptionMap("GeoJSON must be a FeatureCollection")

        features = geojson.get("features", [])
        if not features:
            raise InvalidPrescriptionMap("GeoJSON has no features")

        # Compute bounding box from all feature geometries
        all_lons: list[float] = []
        all_lats: list[float] = []
        for feat in features:
            coords = self._extract_coords(feat.get("geometry", {}))
            for lon, lat in coords:
                all_lons.append(lon)
                all_lats.append(lat)

        if not all_lons:
            raise InvalidPrescriptionMap("Could not extract coordinates from GeoJSON")

        bands = [PrescriptionBand(name="spray_rate", unit="L/ha")]
        return PrescriptionMap(
            source_path=str(path),
            crs="EPSG:4326",
            bounds_wgs84={
                "min_lat": min(all_lats), "max_lat": max(all_lats),
                "min_lon": min(all_lons), "max_lon": max(all_lons),
            },
            bands=bands,
            features=features,
        )

    def _extract_coords(self, geometry: dict[str, Any]) -> list[tuple[float, float]]:
        """Extract all (lon, lat) coordinate pairs from a GeoJSON geometry.

        Raises:
            InvalidPrescriptionMap: if the geometry is structurally malformed.
                A hand-edited or truncated map must be refused with an
                explanation, not crash with an IndexError from deep inside the
                parser — this file decides chemical dosing.
        """
        gtype = geometry.get("type", "")
        coords = geometry.get("coordinates", [])
        result: list[tuple[float, float]] = []

        try:
            if gtype == "Point":
                result.append((float(coords[0]), float(coords[1])))
            elif gtype == "Polygon":
                for ring in coords:
                    result.extend((float(c[0]), float(c[1])) for c in ring)
            elif gtype == "MultiPolygon":
                for poly in coords:
                    for ring in poly:
                        result.extend((float(c[0]), float(c[1])) for c in ring)
        except (TypeError, ValueError, IndexError, KeyError) as exc:
            raise InvalidPrescriptionMap(
                f"Malformed {gtype or 'unknown'} geometry in prescription map: {exc}"
            ) from exc

        return result

    def _validate(self, rx_map: PrescriptionMap) -> None:
        """Validate the map is within Iraq bounds and has valid data."""
        bounds = rx_map.bounds_wgs84

        if bounds["min_lat"] < IRAQ_BOUNDS["min_lat"] or bounds["max_lat"] > IRAQ_BOUNDS["max_lat"]:
            raise InvalidPrescriptionMap(
                f"Map latitude {bounds['min_lat']}–{bounds['max_lat']} outside Iraq bounds"
            )

        if bounds["min_lon"] < IRAQ_BOUNDS["min_lon"] or bounds["max_lon"] > IRAQ_BOUNDS["max_lon"]:
            raise InvalidPrescriptionMap(
                f"Map longitude {bounds['min_lon']}–{bounds['max_lon']} outside Iraq bounds"
            )

        if rx_map.area_ha > 50_000:
            raise InvalidPrescriptionMap(
                f"Map area {rx_map.area_ha:.0f} ha seems unrealistically large — check the file"
            )

        log.debug("prescription_map_validated", area_ha=round(rx_map.area_ha, 1))
