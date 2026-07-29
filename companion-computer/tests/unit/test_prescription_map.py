"""Unit tests for prescription map engine: coordinate_utils, rate_calculator."""

from __future__ import annotations

import math

import pytest

from drone.prescription_map.coordinate_utils import (
    bearing_deg,
    haversine_distance_m,
    latlon_to_ned,
    ned_to_latlon,
    wgs84_to_utm,
)
from drone.prescription_map.map_loader import MapLoader, PrescriptionMap, PrescriptionBand
from drone.prescription_map.rate_calculator import RateCalculator, RateCalculatorConfig


# ─── CoordinateUtils ───────────────────────────────────────────────────────────


@pytest.mark.unit
class TestHaversineDistance:
    def test_same_point_is_zero(self) -> None:
        assert haversine_distance_m(33.3, 44.4, 33.3, 44.4) == pytest.approx(0.0, abs=1e-6)

    def test_known_distance_baghdad_to_basra(self) -> None:
        # Baghdad (33.3, 44.4) to Basra (30.5, 47.8): great-circle ≈ 447 km
        # (slightly less than driving distance ~480 km).
        dist = haversine_distance_m(33.3, 44.4, 30.5, 47.8)
        assert 440_000 < dist < 520_000

    def test_short_distance(self) -> None:
        # 1 degree latitude ≈ 111 km
        dist = haversine_distance_m(33.0, 44.0, 34.0, 44.0)
        assert 110_000 < dist < 112_000

    def test_symmetry(self) -> None:
        d1 = haversine_distance_m(33.0, 44.0, 33.5, 44.5)
        d2 = haversine_distance_m(33.5, 44.5, 33.0, 44.0)
        assert d1 == pytest.approx(d2, rel=1e-9)


@pytest.mark.unit
class TestBearing:
    def test_north_bearing(self) -> None:
        b = bearing_deg(33.0, 44.0, 34.0, 44.0)
        assert b == pytest.approx(0.0, abs=0.5)

    def test_east_bearing(self) -> None:
        b = bearing_deg(33.0, 44.0, 33.0, 45.0)
        assert b == pytest.approx(90.0, abs=1.0)

    def test_south_bearing(self) -> None:
        b = bearing_deg(33.0, 44.0, 32.0, 44.0)
        assert b == pytest.approx(180.0, abs=0.5)

    def test_west_bearing(self) -> None:
        b = bearing_deg(33.0, 44.0, 33.0, 43.0)
        assert b == pytest.approx(270.0, abs=1.0)


@pytest.mark.unit
class TestNEDConversion:
    def test_same_point_is_origin(self) -> None:
        ned = latlon_to_ned(33.0, 44.0, 33.0, 44.0)
        assert ned.north == pytest.approx(0.0, abs=0.01)
        assert ned.east == pytest.approx(0.0, abs=0.01)

    def test_north_offset(self) -> None:
        # 1 degree north ≈ 111 km north
        ned = latlon_to_ned(34.0, 44.0, 33.0, 44.0)
        assert ned.north > 100_000
        assert abs(ned.east) < 100

    def test_east_offset(self) -> None:
        ned = latlon_to_ned(33.0, 45.0, 33.0, 44.0)
        assert ned.east > 80_000
        assert abs(ned.north) < 100

    def test_roundtrip(self) -> None:
        lat_orig, lon_orig = 33.3152, 44.3661
        ref_lat, ref_lon = 33.30, 44.35
        ned = latlon_to_ned(lat_orig, lon_orig, ref_lat, ref_lon)
        lat_back, lon_back, _ = ned_to_latlon(ned, ref_lat, ref_lon)
        assert abs(lat_back - lat_orig) < 1e-5
        assert abs(lon_back - lon_orig) < 1e-5


@pytest.mark.unit
class TestWGS84ToUTM:
    def test_baghdad_in_zone_38n(self) -> None:
        utm = wgs84_to_utm(33.3152, 44.3661)
        assert 300_000 < utm.easting < 800_000     # Valid UTM easting
        assert 3_000_000 < utm.northing < 4_000_000  # Valid northing for Iraq


# ─── RateCalculator (vector mode) ─────────────────────────────────────────────


def _make_vector_rx_map(rate_lpha: float = 20.0) -> PrescriptionMap:
    """Create a vector prescription map with a single polygon feature."""
    return PrescriptionMap(
        source_path="test_map.geojson",
        crs="EPSG:4326",
        bounds_wgs84={"min_lat": 33.0, "max_lat": 33.1, "min_lon": 44.0, "max_lon": 44.1},
        bands=[PrescriptionBand(name="spray_rate", unit="L/ha")],
        features=[
            {
                "type": "Feature",
                "properties": {"spray_rate_lpha": rate_lpha},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[44.0, 33.0], [44.1, 33.0], [44.1, 33.1], [44.0, 33.1], [44.0, 33.0]]],
                },
            }
        ],
    )


@pytest.mark.unit
class TestRateCalculatorVector:
    def test_returns_rate_inside_polygon(self) -> None:
        rx_map = _make_vector_rx_map(rate_lpha=25.0)
        calc = RateCalculator(rx_map)
        rate = calc.get_rate(lat=33.05, lon=44.05)
        assert rate == pytest.approx(25.0)

    def test_returns_zero_outside_polygon(self) -> None:
        rx_map = _make_vector_rx_map()
        calc = RateCalculator(rx_map)
        rate = calc.get_rate(lat=35.0, lon=46.0)  # Way outside the map
        assert rate == pytest.approx(0.0)

    def test_is_active_true_inside(self) -> None:
        rx_map = _make_vector_rx_map(rate_lpha=15.0)
        calc = RateCalculator(rx_map)
        assert calc.is_active(33.05, 44.05) is True

    def test_is_active_false_outside(self) -> None:
        rx_map = _make_vector_rx_map()
        calc = RateCalculator(rx_map)
        assert calc.is_active(35.0, 46.0) is False

    def test_cache_returns_same_result(self) -> None:
        rx_map = _make_vector_rx_map(rate_lpha=20.0)
        calc = RateCalculator(rx_map)
        rate1 = calc.get_rate(33.05, 44.05)
        rate2 = calc.get_rate(33.05, 44.05)
        assert rate1 == rate2

    def test_zero_rate_map_returns_zero(self) -> None:
        rx_map = _make_vector_rx_map(rate_lpha=0.0)
        calc = RateCalculator(rx_map)
        assert calc.get_rate(33.05, 44.05) == 0.0

    def test_ten_thousand_random_queries_complete(self) -> None:
        """Performance test: 10,000 queries must complete quickly."""
        import random
        import time
        rx_map = _make_vector_rx_map(rate_lpha=20.0)
        calc = RateCalculator(rx_map, RateCalculatorConfig(cache_precision=4))
        start = time.perf_counter()
        for _ in range(10_000):
            lat = random.uniform(33.0, 33.1)
            lon = random.uniform(44.0, 44.1)
            calc.get_rate(lat, lon)
        elapsed = time.perf_counter() - start
        assert elapsed < 5.0, f"10,000 queries took {elapsed:.2f}s (expected < 5s)"
