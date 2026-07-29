"""Unit tests for the safety layer: prearm_checks, geofence_checker, battery_monitor."""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from drone.core.exceptions import BatteryCritical, GeofenceViolation, PrearmCheckFailed
from drone.core.types import Battery, DroneState, GPSFix, Position, SprayState
from drone.safety.battery_monitor import BatteryAction, BatteryConfig, BatteryMonitor
from drone.safety.geofence_checker import GeofenceChecker, GeofenceConfig
from drone.safety.prearm_checks import CheckResult, PrearmChecker, PrearmConfig


# ─── Fixtures ──────────────────────────────────────────────────────────────────


def _good_state() -> DroneState:
    """A drone state that passes all pre-arm checks."""
    return DroneState(
        timestamp_s=time.time(),
        armed=False,
        mode="STABILIZE",
        position=Position(lat=33.3, lon=44.4, alt_msl_m=35.0, alt_agl_m=0.5, heading_deg=0.0),
        battery=Battery(
            voltage_v=46.0,
            current_a=2.0,
            percentage=80,
            cell_voltages_v=[3.83] * 12,
        ),
        gps=GPSFix(fix_type=6, satellites=14, hdop=0.8, vdop=1.2),
        spray=SprayState(tank_remaining_l=15.0),
    )


def _iraq_nofly_geojson() -> dict:
    """GeoJSON with a single test no-fly zone near Baghdad airport (ORBI)."""
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"name": "Baghdad International Airport", "type": "airport"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[44.23, 33.26], [44.27, 33.26], [44.27, 33.30], [44.23, 33.30], [44.23, 33.26]]],
                },
            }
        ],
    }


# ─── PrearmChecker ─────────────────────────────────────────────────────────────


@pytest.mark.unit
class TestPrearmCheckerAllPass:
    def test_good_state_passes_all_checks(self) -> None:
        checker = PrearmChecker(PrearmConfig())
        report = checker.run(_good_state())
        assert report.all_passed
        assert report.failures == []

    def test_assert_safe_does_not_raise_for_good_state(self) -> None:
        checker = PrearmChecker(PrearmConfig())
        checker.assert_safe(_good_state())  # should not raise


@pytest.mark.unit
class TestPrearmCheckerBattery:
    def test_fails_when_battery_pct_too_low(self) -> None:
        state = _good_state()
        state = DroneState(
            timestamp_s=state.timestamp_s,
            armed=False,
            mode=state.mode,
            position=state.position,
            battery=Battery(voltage_v=46.0, current_a=2.0, percentage=20, cell_voltages_v=[3.83] * 12),
            gps=state.gps,
            spray=state.spray,
        )
        checker = PrearmChecker(PrearmConfig(min_battery_pct=30))
        report = checker.run(state)
        failures = [o.name for o in report.failures]
        assert "battery_pct" in failures

    def test_fails_when_pack_voltage_too_low(self) -> None:
        state = _good_state()
        low_batt = Battery(voltage_v=38.0, current_a=2.0, percentage=80, cell_voltages_v=[3.17] * 12)
        state = DroneState(
            timestamp_s=state.timestamp_s, armed=False, mode=state.mode, position=state.position,
            battery=low_batt, gps=state.gps, spray=state.spray,
        )
        checker = PrearmChecker(PrearmConfig())
        report = checker.run(state)
        assert any(o.name == "battery_voltage" for o in report.failures)

    def test_fails_when_cell_voltage_too_low(self) -> None:
        state = _good_state()
        low_cell_batt = Battery(voltage_v=46.0, current_a=2.0, percentage=80, cell_voltages_v=[3.83] * 11 + [3.4])
        state = DroneState(
            timestamp_s=state.timestamp_s, armed=False, mode=state.mode, position=state.position,
            battery=low_cell_batt, gps=state.gps, spray=state.spray,
        )
        checker = PrearmChecker(PrearmConfig(min_cell_v=3.6))
        report = checker.run(state)
        assert any(o.name == "cell_voltage" for o in report.failures)

    def test_fails_when_no_battery_telemetry(self) -> None:
        state = DroneState(
            timestamp_s=time.time(), armed=False, mode="STABILIZE",
            position=_good_state().position, battery=None, gps=_good_state().gps,
            spray=SprayState(tank_remaining_l=15.0),
        )
        report = PrearmChecker().run(state)
        assert any(o.name == "battery_pct" for o in report.failures)


@pytest.mark.unit
class TestPrearmCheckerGPS:
    def test_fails_when_gps_fix_insufficient(self) -> None:
        state = _good_state()
        bad_gps = GPSFix(fix_type=3, satellites=14, hdop=0.8, vdop=1.2)  # 3D fix, not RTK
        state = DroneState(
            timestamp_s=state.timestamp_s, armed=False, mode=state.mode, position=state.position,
            battery=state.battery, gps=bad_gps, spray=state.spray,
        )
        report = PrearmChecker(PrearmConfig(min_gps_fix=5)).run(state)
        assert any(o.name == "gps_fix" for o in report.failures)

    def test_fails_when_satellites_too_few(self) -> None:
        state = _good_state()
        bad_gps = GPSFix(fix_type=6, satellites=5, hdop=0.8, vdop=1.2)
        state = DroneState(
            timestamp_s=state.timestamp_s, armed=False, mode=state.mode, position=state.position,
            battery=state.battery, gps=bad_gps, spray=state.spray,
        )
        report = PrearmChecker(PrearmConfig(min_satellites=10)).run(state)
        assert any(o.name == "gps_sats" for o in report.failures)

    def test_fails_when_hdop_too_high(self) -> None:
        state = _good_state()
        bad_gps = GPSFix(fix_type=6, satellites=14, hdop=3.5, vdop=2.0)
        state = DroneState(
            timestamp_s=state.timestamp_s, armed=False, mode=state.mode, position=state.position,
            battery=state.battery, gps=bad_gps, spray=state.spray,
        )
        report = PrearmChecker(PrearmConfig(max_hdop=1.5)).run(state)
        assert any(o.name == "gps_hdop" for o in report.failures)


@pytest.mark.unit
class TestPrearmCheckerArmed:
    def test_fails_when_already_armed(self) -> None:
        state = _good_state()
        armed_state = DroneState(
            timestamp_s=state.timestamp_s, armed=True, mode=state.mode, position=state.position,
            battery=state.battery, gps=state.gps, spray=state.spray,
        )
        report = PrearmChecker().run(armed_state)
        assert any(o.name == "not_armed" for o in report.failures)


@pytest.mark.unit
class TestPrearmCheckerTank:
    def test_fails_when_tank_empty(self) -> None:
        state = _good_state()
        empty_spray = SprayState(tank_remaining_l=0.5)
        state = DroneState(
            timestamp_s=state.timestamp_s, armed=False, mode=state.mode, position=state.position,
            battery=state.battery, gps=state.gps, spray=empty_spray,
        )
        report = PrearmChecker(PrearmConfig(min_tank_l=1.0)).run(state)
        assert any(o.name == "tank_level" for o in report.failures)


@pytest.mark.unit
class TestPrearmCheckerTelemetry:
    def test_fails_when_telemetry_stale(self) -> None:
        state = DroneState(
            timestamp_s=time.time() - 10.0,  # 10 seconds old
            armed=False, mode="STABILIZE",
            position=_good_state().position,
            battery=_good_state().battery,
            gps=_good_state().gps,
            spray=SprayState(tank_remaining_l=15.0),
        )
        report = PrearmChecker(PrearmConfig(max_age_s=5.0)).run(state)
        assert any(o.name == "telemetry_fresh" for o in report.failures)

    def test_assert_safe_raises_prearm_failed(self) -> None:
        state = DroneState(
            timestamp_s=time.time() - 10.0, armed=False, mode="STABILIZE",
            position=None, battery=None, gps=None,
            spray=SprayState(tank_remaining_l=0.0),
        )
        with pytest.raises(PrearmCheckFailed):
            PrearmChecker().assert_safe(state)


# ─── GeofenceChecker ───────────────────────────────────────────────────────────


@pytest.mark.unit
class TestGeofenceChecker:
    def test_safe_position_outside_all_zones(self) -> None:
        checker = GeofenceChecker()
        checker.load_from_geojson(_iraq_nofly_geojson())
        # Point far from Baghdad airport zone
        violations = checker.check_position(lat=32.0, lon=45.0, alt_agl_m=10.0)
        assert violations == []

    def test_detects_position_inside_restricted_zone(self) -> None:
        checker = GeofenceChecker()
        checker.load_from_geojson(_iraq_nofly_geojson())
        # Inside the Baghdad airport box: lat 33.28, lon 44.25
        violations = checker.check_position(lat=33.28, lon=44.25, alt_agl_m=10.0)
        assert len(violations) > 0
        assert "Baghdad International Airport" in violations[0]

    def test_altitude_ceiling_violation(self) -> None:
        checker = GeofenceChecker(GeofenceConfig(max_alt_agl_m=120.0))
        checker.load_from_geojson(_iraq_nofly_geojson())
        violations = checker.check_position(lat=32.0, lon=45.0, alt_agl_m=130.0)
        assert any("ceiling" in v.lower() or "120" in v for v in violations)

    def test_assert_position_safe_raises_for_violation(self) -> None:
        checker = GeofenceChecker()
        checker.load_from_geojson(_iraq_nofly_geojson())
        pos = Position(lat=33.28, lon=44.25, alt_msl_m=40.0, alt_agl_m=10.0, heading_deg=0.0)
        with pytest.raises(GeofenceViolation):
            checker.assert_position_safe(pos)

    def test_assert_position_safe_passes_for_safe_position(self) -> None:
        checker = GeofenceChecker()
        checker.load_from_geojson(_iraq_nofly_geojson())
        pos = Position(lat=32.0, lon=45.0, alt_msl_m=40.0, alt_agl_m=10.0, heading_deg=0.0)
        checker.assert_position_safe(pos)  # Should not raise

    def test_mission_with_one_bad_waypoint_rejected(self) -> None:
        checker = GeofenceChecker()
        checker.load_from_geojson(_iraq_nofly_geojson())
        waypoints = [
            (32.0, 45.0, 10.0),    # safe
            (32.5, 45.5, 10.0),    # safe
            (33.28, 44.25, 10.0),  # INSIDE Baghdad airport zone
        ]
        with pytest.raises(GeofenceViolation, match="WP2"):
            checker.assert_waypoints_safe(waypoints)

    def test_all_safe_waypoints_approved(self) -> None:
        checker = GeofenceChecker()
        checker.load_from_geojson(_iraq_nofly_geojson())
        waypoints = [(32.0 + i * 0.01, 45.0, 10.0) for i in range(5)]
        checker.assert_waypoints_safe(waypoints)  # Should not raise

    def test_raises_if_not_loaded(self) -> None:
        checker = GeofenceChecker()
        with pytest.raises(RuntimeError, match="load()"):
            checker.check_position(lat=33.3, lon=44.4)

    def test_zone_count(self) -> None:
        checker = GeofenceChecker()
        checker.load_from_geojson(_iraq_nofly_geojson())
        assert checker.zone_count == 1


# ─── BatteryMonitor ────────────────────────────────────────────────────────────


def _make_bridge_mock(state: DroneState) -> MagicMock:
    bridge = MagicMock()
    bridge.state = state
    bridge.send_command_long = AsyncMock()
    return bridge


@pytest.mark.unit
class TestBatteryMonitorEvaluate:
    def test_healthy_battery_returns_none(self) -> None:
        state = _good_state()
        bridge = _make_bridge_mock(state)
        monitor = BatteryMonitor(BatteryConfig(), bridge)
        assert monitor.evaluate(state) == BatteryAction.NONE

    def test_low_pct_triggers_rtl(self) -> None:
        state = _good_state()
        batt = Battery(voltage_v=43.0, current_a=5.0, percentage=20, cell_voltages_v=[3.58] * 12)
        state = DroneState(
            timestamp_s=time.time(), armed=True, mode="AUTO",
            position=state.position, battery=batt, gps=state.gps, spray=state.spray,
        )
        monitor = BatteryMonitor(BatteryConfig(rtl_pct=25, land_pct=15), _make_bridge_mock(state))
        assert monitor.evaluate(state) == BatteryAction.RTL

    def test_critical_pct_triggers_land(self) -> None:
        state = _good_state()
        batt = Battery(voltage_v=40.8, current_a=10.0, percentage=10, cell_voltages_v=[3.4] * 12)
        state = DroneState(
            timestamp_s=time.time(), armed=True, mode="AUTO",
            position=state.position, battery=batt, gps=state.gps, spray=state.spray,
        )
        monitor = BatteryMonitor(BatteryConfig(rtl_pct=25, land_pct=15), _make_bridge_mock(state))
        assert monitor.evaluate(state) == BatteryAction.LAND

    def test_critical_cell_v_triggers_land(self) -> None:
        state = _good_state()
        batt = Battery(voltage_v=42.0, current_a=10.0, percentage=20, cell_voltages_v=[3.83] * 11 + [3.35])
        state = DroneState(
            timestamp_s=time.time(), armed=True, mode="AUTO",
            position=state.position, battery=batt, gps=state.gps, spray=state.spray,
        )
        monitor = BatteryMonitor(BatteryConfig(land_cell_v=3.4), _make_bridge_mock(state))
        assert monitor.evaluate(state) == BatteryAction.LAND

    def test_no_battery_data_returns_none(self) -> None:
        state = DroneState(timestamp_s=time.time(), armed=True, mode="AUTO")
        monitor = BatteryMonitor(BatteryConfig(), _make_bridge_mock(state))
        assert monitor.evaluate(state) == BatteryAction.NONE

    @pytest.mark.asyncio
    async def test_rtl_command_sent_on_low_battery(self) -> None:
        state = _good_state()
        batt = Battery(voltage_v=43.0, current_a=5.0, percentage=20, cell_voltages_v=[3.58] * 12)
        state = DroneState(
            timestamp_s=time.time(), armed=True, mode="AUTO",
            position=state.position, battery=batt, gps=state.gps, spray=state.spray,
        )
        bridge = _make_bridge_mock(state)
        monitor = BatteryMonitor(BatteryConfig(rtl_pct=25, land_pct=15), bridge)
        await monitor._process_state(state)
        bridge.send_command_long.assert_called_once()

    @pytest.mark.asyncio
    async def test_action_not_repeated(self) -> None:
        """RTL should only be sent once per charge cycle, not every poll."""
        state = _good_state()
        batt = Battery(voltage_v=43.0, current_a=5.0, percentage=20, cell_voltages_v=[3.58] * 12)
        state = DroneState(
            timestamp_s=time.time(), armed=True, mode="AUTO",
            position=state.position, battery=batt, gps=state.gps, spray=state.spray,
        )
        bridge = _make_bridge_mock(state)
        monitor = BatteryMonitor(BatteryConfig(rtl_pct=25, land_pct=15), bridge)
        await monitor._process_state(state)
        await monitor._process_state(state)  # Second call — should not resend
        assert bridge.send_command_long.call_count == 1

    @pytest.mark.asyncio
    async def test_lifecycle_start_stop(self) -> None:
        state = _good_state()
        bridge = _make_bridge_mock(state)
        monitor = BatteryMonitor(BatteryConfig(poll_interval_s=0.05), bridge)
        await monitor.start()
        await asyncio.sleep(0.1)
        await monitor.stop()


class TestGeofenceFileLoading:
    """The production path: no-fly zones come from a GeoJSON file on disk.

    A geofence that silently loads zero zones is worse than one that fails to
    load, because every waypoint then passes the check.
    """

    @staticmethod
    def _zone_file(tmp_path, features: list[dict]):
        import json

        path = tmp_path / "iraq_nofly_zones.geojson"
        path.write_text(
            json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf-8"
        )
        return path

    @staticmethod
    def _airport_feature(name: str = "Baghdad International Airport") -> dict:
        return {
            "type": "Feature",
            "properties": {"name": name, "type": "airport"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[
                    [44.19, 33.22], [44.28, 33.22], [44.28, 33.31], [44.19, 33.31],
                    [44.19, 33.22],
                ]],
            },
        }

    def test_zones_are_loaded_from_a_file(self, tmp_path) -> None:
        from drone.safety.geofence_checker import GeofenceChecker, GeofenceConfig

        checker = GeofenceChecker(GeofenceConfig())
        checker.load(self._zone_file(tmp_path, [self._airport_feature()]))

        assert checker.is_loaded
        assert checker.zone_count == 1
        assert checker.check_position(33.2625, 44.2346) != []

    def test_a_missing_geofence_file_is_fatal(self, tmp_path) -> None:
        """Flying without the no-fly database loaded must not be possible by
        accident."""
        from drone.safety.geofence_checker import GeofenceChecker, GeofenceConfig

        checker = GeofenceChecker(GeofenceConfig())

        with pytest.raises(FileNotFoundError, match="before any flight"):
            checker.load(tmp_path / "absent.geojson")

        assert not checker.is_loaded

    def test_a_non_feature_collection_is_rejected(self, tmp_path) -> None:
        import json

        from drone.safety.geofence_checker import GeofenceChecker, GeofenceConfig

        path = tmp_path / "bad.geojson"
        path.write_text(json.dumps({"type": "Feature"}), encoding="utf-8")

        with pytest.raises(ValueError, match="FeatureCollection"):
            GeofenceChecker(GeofenceConfig()).load(path)

    def test_a_self_intersecting_polygon_is_repaired_rather_than_dropped(self, tmp_path) -> None:
        """A bow-tie polygon is invalid but still describes restricted ground;
        buffer(0) repairs it so the zone is still enforced."""
        from drone.safety.geofence_checker import GeofenceChecker, GeofenceConfig

        bowtie = {
            "type": "Feature",
            "properties": {"name": "Refinery", "type": "oil_facility"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[
                    [44.40, 33.30], [44.42, 33.32], [44.40, 33.32], [44.42, 33.30],
                    [44.40, 33.30],
                ]],
            },
        }
        checker = GeofenceChecker(GeofenceConfig())

        checker.load(self._zone_file(tmp_path, [bowtie]))

        assert checker.zone_count == 1

    def test_an_unparseable_feature_is_skipped_and_the_rest_load(self, tmp_path) -> None:
        from drone.safety.geofence_checker import GeofenceChecker, GeofenceConfig

        broken = {"type": "Feature", "properties": {"name": "Broken"}, "geometry": None}
        checker = GeofenceChecker(GeofenceConfig())

        checker.load(self._zone_file(tmp_path, [broken, self._airport_feature()]))

        assert checker.zone_count == 1
        assert checker.check_position(33.2625, 44.2346) != []
