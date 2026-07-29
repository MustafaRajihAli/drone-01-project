"""Unit tests for prescription map loading and rate lookup.

This is the module that decides how much chemical lands on each square metre of a
field, so the properties under test are: a position with no prescription yields
zero (never a default dose), and a map that is not plausibly an Iraqi field is
refused before it can drive a pump.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from drone.core.exceptions import InvalidPrescriptionMap
from drone.prescription_map.map_loader import (
    IRAQ_BOUNDS,
    MapLoader,
    PrescriptionBand,
    PrescriptionMap,
)
from drone.prescription_map.rate_calculator import RateCalculator, RateCalculatorConfig

# CI selects unit tests by marker (pytest -m unit).
pytestmark = pytest.mark.unit

# A ~1 km square field north-east of Baghdad.
FIELD_POLYGON = [
    [44.5000, 33.3500],
    [44.5100, 33.3500],
    [44.5100, 33.3600],
    [44.5000, 33.3600],
    [44.5000, 33.3500],
]


def _geojson_map(rate_lpha: float = 20.0, polygon: list[list[float]] | None = None) -> dict:
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"spray_rate_lpha": rate_lpha},
                "geometry": {"type": "Polygon", "coordinates": [polygon or FIELD_POLYGON]},
            }
        ],
    }


def _write(tmp_path: Path, payload: dict, name: str = "field.geojson") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class TestGeoJSONLoading:
    def test_loads_a_vector_prescription_map(self, tmp_path: Path) -> None:
        rx_map = MapLoader().load(_write(tmp_path, _geojson_map()))

        assert not rx_map.is_raster
        assert rx_map.crs == "EPSG:4326"
        assert len(rx_map.features) == 1
        assert rx_map.bands[0].unit == "L/ha"

    def test_bounds_are_derived_from_the_geometry(self, tmp_path: Path) -> None:
        rx_map = MapLoader().load(_write(tmp_path, _geojson_map()))

        assert rx_map.bounds_wgs84["min_lat"] == pytest.approx(33.35)
        assert rx_map.bounds_wgs84["max_lat"] == pytest.approx(33.36)
        assert rx_map.bounds_wgs84["min_lon"] == pytest.approx(44.50)
        assert rx_map.bounds_wgs84["max_lon"] == pytest.approx(44.51)

    def test_area_is_computed_in_hectares(self, tmp_path: Path) -> None:
        rx_map = MapLoader().load(_write(tmp_path, _geojson_map()))

        # ~1.11 km x ~0.93 km at this latitude => ~100 ha.
        assert 80 < rx_map.area_ha < 130

    def test_multipolygon_coordinates_are_extracted(self, tmp_path: Path) -> None:
        payload = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"spray_rate_lpha": 10.0},
                    "geometry": {
                        "type": "MultiPolygon",
                        "coordinates": [
                            [FIELD_POLYGON],
                            [
                                [
                                    [44.52, 33.37],
                                    [44.53, 33.37],
                                    [44.53, 33.38],
                                    [44.52, 33.38],
                                    [44.52, 33.37],
                                ]
                            ],
                        ],
                    },
                }
            ],
        }

        rx_map = MapLoader().load(_write(tmp_path, payload))

        assert rx_map.bounds_wgs84["max_lon"] == pytest.approx(44.53)

    def test_a_non_feature_collection_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(InvalidPrescriptionMap, match="FeatureCollection"):
            MapLoader().load(_write(tmp_path, {"type": "Feature"}))

    def test_an_empty_feature_collection_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(InvalidPrescriptionMap, match="no features"):
            MapLoader().load(_write(tmp_path, {"type": "FeatureCollection", "features": []}))

    def test_geometry_without_usable_coordinates_is_refused(self, tmp_path: Path) -> None:
        payload = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {},
                    "geometry": {"type": "LineString", "coordinates": [[44.5, 33.3]]},
                }
            ],
        }

        with pytest.raises(InvalidPrescriptionMap, match="Could not extract"):
            MapLoader().load(_write(tmp_path, payload))

    def test_an_unsupported_extension_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "field.shp"
        path.write_text("not a map")

        with pytest.raises(InvalidPrescriptionMap, match="Unsupported format"):
            MapLoader().load(path)

    def test_a_missing_file_raises_file_not_found(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            MapLoader().load(tmp_path / "absent.geojson")


class TestBoundsValidation:
    def test_a_map_outside_iraq_is_refused(self, tmp_path: Path) -> None:
        """A map from the wrong country almost certainly means the wrong file was
        loaded — spraying against it would be spraying blind."""
        european_field = [
            [2.35, 48.85],
            [2.36, 48.85],
            [2.36, 48.86],
            [2.35, 48.86],
            [2.35, 48.85],
        ]

        with pytest.raises(InvalidPrescriptionMap, match="outside Iraq bounds"):
            MapLoader().load(_write(tmp_path, _geojson_map(polygon=european_field)))

    def test_latitude_outside_iraq_is_named_in_the_error(self, tmp_path: Path) -> None:
        too_far_north = [
            [44.5, IRAQ_BOUNDS["max_lat"] + 1],
            [44.6, IRAQ_BOUNDS["max_lat"] + 1],
            [44.6, IRAQ_BOUNDS["max_lat"] + 2],
            [44.5, IRAQ_BOUNDS["max_lat"] + 2],
            [44.5, IRAQ_BOUNDS["max_lat"] + 1],
        ]

        with pytest.raises(InvalidPrescriptionMap, match="latitude"):
            MapLoader().load(_write(tmp_path, _geojson_map(polygon=too_far_north)))

    def test_an_implausibly_large_map_is_refused(self, tmp_path: Path) -> None:
        # Most of Iraq — inside the country bounds but far too large to be a field.
        whole_country = [
            [39.0, 30.0],
            [48.0, 30.0],
            [48.0, 37.0],
            [39.0, 37.0],
            [39.0, 30.0],
        ]

        with pytest.raises(InvalidPrescriptionMap, match="unrealistically large"):
            MapLoader().load(_write(tmp_path, _geojson_map(polygon=whole_country)))

    def test_validation_can_be_disabled_for_test_fixtures(self, tmp_path: Path) -> None:
        european_field = [
            [2.35, 48.85],
            [2.36, 48.85],
            [2.36, 48.86],
            [2.35, 48.86],
            [2.35, 48.85],
        ]

        rx_map = MapLoader(validate_bounds=False).load(
            _write(tmp_path, _geojson_map(polygon=european_field))
        )

        assert rx_map.features


class TestGeoTIFFLoading:
    @staticmethod
    def _write_geotiff(path: Path, values: np.ndarray, nodata: float = -9999.0) -> None:
        rasterio = pytest.importorskip("rasterio")
        from rasterio.transform import from_origin

        # UTM zone 38N covers Baghdad; 10 m pixels anchored near the field.
        transform = from_origin(454_000, 3_692_000, 10.0, 10.0)
        with rasterio.open(
            path,
            "w",
            driver="GTiff",
            height=values.shape[0],
            width=values.shape[1],
            count=1,
            dtype="float32",
            crs="EPSG:32638",
            transform=transform,
            nodata=nodata,
        ) as dataset:
            dataset.write(values.astype("float32"), 1)

    def test_loads_a_raster_prescription_map(self, tmp_path: Path) -> None:
        path = tmp_path / "field.tif"
        self._write_geotiff(path, np.full((20, 20), 15.0))

        rx_map = MapLoader(validate_bounds=False).load(path)

        assert rx_map.is_raster
        assert rx_map.raster_data is not None
        assert rx_map.raster_data.shape == (1, 20, 20)
        assert "32638" in rx_map.crs
        assert rx_map.bands[0].nodata_value == pytest.approx(-9999.0)

    def test_raster_bounds_are_converted_to_wgs84(self, tmp_path: Path) -> None:
        path = tmp_path / "field.tif"
        self._write_geotiff(path, np.full((20, 20), 15.0))

        rx_map = MapLoader(validate_bounds=False).load(path)

        # The fixture sits near Baghdad; bounds must come back in degrees.
        assert 32.0 < rx_map.bounds_wgs84["min_lat"] < 34.0
        assert 43.0 < rx_map.bounds_wgs84["min_lon"] < 46.0

    def test_a_raster_rate_is_read_back_at_a_position_inside_the_map(self, tmp_path: Path) -> None:
        path = tmp_path / "field.tif"
        self._write_geotiff(path, np.full((20, 20), 12.5))
        rx_map = MapLoader(validate_bounds=False).load(path)
        calculator = RateCalculator(rx_map)

        centre_lat = (rx_map.bounds_wgs84["min_lat"] + rx_map.bounds_wgs84["max_lat"]) / 2
        centre_lon = (rx_map.bounds_wgs84["min_lon"] + rx_map.bounds_wgs84["max_lon"]) / 2

        assert calculator.get_rate(centre_lat, centre_lon) == pytest.approx(12.5)
        assert calculator.is_active(centre_lat, centre_lon)

    def test_a_nodata_pixel_yields_no_spray(self, tmp_path: Path) -> None:
        path = tmp_path / "field.tif"
        self._write_geotiff(path, np.full((20, 20), -9999.0))
        rx_map = MapLoader(validate_bounds=False).load(path)
        calculator = RateCalculator(rx_map)

        centre_lat = (rx_map.bounds_wgs84["min_lat"] + rx_map.bounds_wgs84["max_lat"]) / 2
        centre_lon = (rx_map.bounds_wgs84["min_lon"] + rx_map.bounds_wgs84["max_lon"]) / 2

        assert calculator.get_rate(centre_lat, centre_lon) == 0.0
        assert not calculator.is_active(centre_lat, centre_lon)


class TestRateLookupFailSafe:
    def test_a_position_outside_the_map_yields_zero(self, tmp_path: Path) -> None:
        """Off-map must mean pump off. A non-zero default here would spray
        untreated ground the moment the drone drifted past the boundary."""
        rx_map = MapLoader().load(_write(tmp_path, _geojson_map(rate_lpha=20.0)))
        calculator = RateCalculator(rx_map)

        assert calculator.get_rate(31.0, 45.0) == 0.0
        assert not calculator.is_active(31.0, 45.0)

    def test_a_position_inside_a_zone_returns_that_zones_rate(self, tmp_path: Path) -> None:
        rx_map = MapLoader().load(_write(tmp_path, _geojson_map(rate_lpha=18.0)))
        calculator = RateCalculator(rx_map)

        assert calculator.get_rate(33.355, 44.505) == pytest.approx(18.0)

    def test_a_zero_rate_zone_is_not_active(self, tmp_path: Path) -> None:
        rx_map = MapLoader().load(_write(tmp_path, _geojson_map(rate_lpha=0.0)))
        calculator = RateCalculator(rx_map)

        assert not calculator.is_active(33.355, 44.505)

    def test_repeated_lookups_are_cached(self, tmp_path: Path) -> None:
        rx_map = MapLoader().load(_write(tmp_path, _geojson_map(rate_lpha=18.0)))
        calculator = RateCalculator(rx_map, RateCalculatorConfig(cache_precision=4))

        first = calculator.get_rate(33.3550, 44.5050)
        second = calculator.get_rate(33.35501, 44.50501)  # same 4-dp cell

        assert first == second == pytest.approx(18.0)

    def test_a_raster_map_without_data_falls_back_to_no_spray(self) -> None:
        bare = PrescriptionMap(
            source_path="synthetic",
            crs="EPSG:4326",
            bounds_wgs84={"min_lat": 33.3, "max_lat": 33.4, "min_lon": 44.5, "max_lon": 44.6},
            bands=[PrescriptionBand(name="spray_rate", unit="L/ha")],
            features=[],
        )
        calculator = RateCalculator(bare)

        assert calculator.get_rate(33.35, 44.55) == 0.0

    def test_a_malformed_geometry_is_refused_with_an_explanation(self, tmp_path: Path) -> None:
        """A truncated or hand-edited map used to surface as an IndexError from
        inside the parser. The operator needs to be told the file is bad."""
        payload = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"spray_rate_lpha": 5.0},
                    "geometry": {"type": "Polygon", "coordinates": "not-coordinates"},
                },
            ],
        }

        with pytest.raises(InvalidPrescriptionMap, match="Malformed Polygon geometry"):
            MapLoader().load(_write(tmp_path, payload))

    def test_a_feature_the_calculator_cannot_index_is_skipped_with_a_warning(
        self, tmp_path: Path
    ) -> None:
        """The loader refuses malformed geometry, so a feature that survives
        loading but fails shapely conversion (e.g. an unclosed ring) must not
        take the whole flight down — remaining zones still spray."""
        payload = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"spray_rate_lpha": 5.0},
                    "geometry": {"type": "Polygon", "coordinates": [[[44.5, 33.35]]]},
                },
                {
                    "type": "Feature",
                    "properties": {"spray_rate_lpha": 22.0},
                    "geometry": {"type": "Polygon", "coordinates": [FIELD_POLYGON]},
                },
            ],
        }
        rx_map = MapLoader().load(_write(tmp_path, payload))

        calculator = RateCalculator(rx_map)

        assert calculator.get_rate(33.355, 44.505) == pytest.approx(22.0)
