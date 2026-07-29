"""Module: drone.prescription_map.rate_calculator

Purpose: For any (lat, lon) GPS coordinate, return the spray rate in L/ha
from the loaded prescription map. Supports both raster (GeoTIFF) and vector
(GeoJSON) maps. Uses Redis cache for sub-ms lookups at repeat coordinates.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

import numpy as np
import structlog
from shapely.geometry import Point, shape

from drone.prescription_map.coordinate_utils import wgs84_to_utm
from drone.prescription_map.map_loader import PrescriptionMap

log = structlog.get_logger(__name__)

DEFAULT_RATE_LPHA = 0.0  # Default: no spray (fail-safe)


@dataclass
class RateCalculatorConfig:
    cache_precision: int = 6      # Decimal places for coordinate grid snapping
    default_rate_lpha: float = DEFAULT_RATE_LPHA
    band_index: int = 0           # Which raster band holds spray rate


class RateCalculator:
    """Compute spray rate for any GPS coordinate from a loaded prescription map.

    Example:
        ```python
        calc = RateCalculator(rx_map)
        rate = calc.get_rate(lat=33.3, lon=44.4)  # Returns L/ha
        if rate > 0:
            pump.set_rate(rate_lpha_to_pwm(rate), state, prescription_active=True)
        ```
    """

    def __init__(
        self,
        rx_map: PrescriptionMap,
        config: RateCalculatorConfig | None = None,
        redis_client: Any = None,
    ) -> None:
        self._map = rx_map
        self._cfg = config or RateCalculatorConfig()
        self._redis = redis_client
        self._cache: dict[str, float] = {}  # In-process fallback

        # Pre-build shapely geometries for vector maps
        self._vector_shapes: list[tuple[Any, float]] = []
        if not rx_map.is_raster:
            self._build_vector_index()

    def _build_vector_index(self) -> None:
        """Pre-build shapely geometry index for vector prescription maps."""
        for feature in self._map.features:
            try:
                geom = shape(feature["geometry"])
                rate = float(feature.get("properties", {}).get("spray_rate_lpha", 0.0))
                self._vector_shapes.append((geom, rate))
            except Exception as e:
                log.warning("vector_feature_parse_error", error=str(e))
        log.info("vector_index_built", feature_count=len(self._vector_shapes))

    def get_rate(self, lat: float, lon: float) -> float:
        """Return the spray rate in L/ha for the given GPS position.

        Args:
            lat: Latitude (WGS84).
            lon: Longitude (WGS84).

        Returns:
            Spray rate in L/ha. Returns 0.0 if outside the map or no-data.
        """
        cache_key = self._cache_key(lat, lon)

        # Try Redis first
        if self._redis is not None:
            try:
                cached = self._redis.get(cache_key)
                if cached is not None:
                    return float(cached)
            except Exception as e:
                log.debug("redis_cache_miss", error=str(e))

        # Try in-process dict
        if cache_key in self._cache:
            return self._cache[cache_key]

        # Compute
        if self._map.is_raster:
            rate = self._query_raster(lat, lon)
        else:
            rate = self._query_vector(lat, lon)

        # Cache result
        self._cache[cache_key] = rate
        if self._redis is not None:
            try:
                self._redis.setex(cache_key, 3600, str(rate))
            except Exception:
                pass

        return rate

    def is_active(self, lat: float, lon: float) -> bool:
        """Return True if there is a non-zero spray rate at this position."""
        return self.get_rate(lat, lon) > 0.0

    def _query_raster(self, lat: float, lon: float) -> float:
        """Look up spray rate from a GeoTIFF raster."""
        if self._map.raster_data is None or self._map.transform is None:
            return self._cfg.default_rate_lpha

        try:
            import rasterio.transform as rtransform
            # Convert lat/lon to pixel row/col
            utm = wgs84_to_utm(lat, lon)
            col, row = ~self._map.transform * (utm.easting, utm.northing)
            row_i, col_i = int(row), int(col)

            data = self._map.raster_data
            if row_i < 0 or row_i >= data.shape[1] or col_i < 0 or col_i >= data.shape[2]:
                return self._cfg.default_rate_lpha

            value = float(data[self._cfg.band_index, row_i, col_i])
            nodata = self._map.bands[self._cfg.band_index].nodata_value

            if value == nodata or np.isnan(value):
                return self._cfg.default_rate_lpha

            return max(0.0, value)

        except Exception as e:
            log.warning("raster_lookup_error", error=str(e), lat=lat, lon=lon)
            return self._cfg.default_rate_lpha

    def _query_vector(self, lat: float, lon: float) -> float:
        """Look up spray rate from vector (GeoJSON) features."""
        point = Point(lon, lat)
        for geom, rate in self._vector_shapes:
            if geom.contains(point):
                return rate
        return self._cfg.default_rate_lpha

    def _cache_key(self, lat: float, lon: float) -> str:
        precision = self._cfg.cache_precision
        lat_r = round(lat, precision)
        lon_r = round(lon, precision)
        return f"rxmap:{lat_r},{lon_r}"
