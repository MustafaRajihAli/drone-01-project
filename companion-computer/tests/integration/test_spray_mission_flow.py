"""Integration tests: the interaction between planning, safety, and spraying.

Unit tests prove each module behaves; these prove the seams hold. Every case
here is one an operator could hit on a real field, driven against a fake MAVLink
bridge so no hardware or SITL is required.
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

import pytest
from drone.core.exceptions import GeofenceViolation, PumpBlocked, SprayError
from drone.core.types import Battery, DroneState, GPSFix, Position, SprayState
from drone.mission_planner.coverage_planner import CoverageConfig, CoveragePlanner
from drone.mission_planner.waypoint_generator import WaypointConfig, WaypointGenerator
from drone.safety.battery_monitor import BatteryAction, BatteryConfig, BatteryMonitor
from drone.safety.geofence_checker import GeofenceChecker, GeofenceConfig
from drone.spray_controller.flow_monitor import FlowConfig, FlowMonitor
from drone.spray_controller.pump_driver import PumpConfig, PumpDriver

pytestmark = pytest.mark.integration

# A field well clear of any no-fly zone, and one that overlaps Baghdad
# International Airport (33.2625, 44.2346).
SAFE_FIELD = [
    (33.3500, 44.5000),
    (33.3510, 44.5000),
    (33.3510, 44.5012),
    (33.3500, 44.5012),
]
AIRPORT_FIELD = [
    (33.2620, 44.2340),
    (33.2630, 44.2340),
    (33.2630, 44.2352),
    (33.2620, 44.2352),
]

# GeofenceChecker.load_from_geojson builds zones with shapely.shape() and no
# buffering, so a zone must be supplied as a Polygon. A Point feature would
# produce a zero-area zone that contains nothing — see docs/07-safety-protocols.md.
BIAP_NOFLY = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {"name": "Baghdad International Airport", "type": "airport"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [
                        [44.19, 33.22],
                        [44.28, 33.22],
                        [44.28, 33.31],
                        [44.19, 33.31],
                        [44.19, 33.22],
                    ]
                ],
            },
        }
    ],
}


def _state(
    armed: bool = True,
    alt_agl_m: float = 3.0,
    battery_pct: int = 80,
    cell_v: float = 4.0,
) -> DroneState:
    return DroneState(
        timestamp_s=time.time(),
        armed=armed,
        mode="AUTO",
        position=Position(
            lat=33.3505, lon=44.5006, alt_msl_m=45.0, alt_agl_m=alt_agl_m, heading_deg=0.0
        ),
        battery=Battery(
            voltage_v=cell_v * 12,
            current_a=15.0,
            percentage=battery_pct,
            cell_voltages_v=[cell_v] * 12,
        ),
        gps=GPSFix(fix_type=6, satellites=18, hdop=0.7, vdop=1.0),
        spray=SprayState(),
    )


def _bridge(state: DroneState | None = None) -> MagicMock:
    bridge = MagicMock()
    bridge.state = state or _state()
    bridge.send_command_long = AsyncMock()
    bridge.send_mission_item_int = AsyncMock()
    bridge.send_mission_clear_all = AsyncMock()
    return bridge


def _geofence() -> GeofenceChecker:
    checker = GeofenceChecker(GeofenceConfig())
    checker.load_from_geojson(BIAP_NOFLY)
    return checker


class TestPlanToUpload:
    @pytest.mark.asyncio
    async def test_a_safe_field_plans_and_uploads(self) -> None:
        bridge = _bridge()
        planner = CoveragePlanner(CoverageConfig(swath_width_m=10.0))
        generator = WaypointGenerator(WaypointConfig(), bridge, _geofence())

        waypoints = planner.plan(SAFE_FIELD)
        uploaded = await generator.upload_mission(waypoints)

        assert uploaded == len(waypoints) + 3  # home + takeoff + path + RTL
        bridge.send_mission_clear_all.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_a_field_over_the_airport_never_reaches_the_flight_controller(self) -> None:
        """MASTER_PROMPT Phase 2 item 16: a mission crossing Baghdad
        International must be rejected."""
        bridge = _bridge()
        planner = CoveragePlanner(CoverageConfig(swath_width_m=10.0))
        generator = WaypointGenerator(WaypointConfig(), bridge, _geofence())

        waypoints = planner.plan(AIRPORT_FIELD)
        with pytest.raises(GeofenceViolation):
            await generator.upload_mission(waypoints)

        bridge.send_mission_item_int.assert_not_called()
        bridge.send_mission_clear_all.assert_not_called()


class TestSprayInterlocks:
    @pytest.mark.asyncio
    async def test_the_three_conditions_gate_every_pump_command(self) -> None:
        bridge = _bridge()
        pump = PumpDriver(PumpConfig(), bridge)

        allowed, reason = pump.can_spray(_state(), prescription_active=True)
        assert allowed, reason

        # Disarmed
        blocked, reason = pump.can_spray(_state(armed=False), prescription_active=True)
        assert not blocked and "armed" in reason.lower()

        # Too high
        blocked, reason = pump.can_spray(_state(alt_agl_m=8.0), prescription_active=True)
        assert not blocked and "agl" in reason.lower()

        # No prescription pixel
        blocked, reason = pump.can_spray(_state(), prescription_active=False)
        assert not blocked and "prescription" in reason.lower()

    @pytest.mark.asyncio
    async def test_spraying_outside_the_prescription_is_refused_at_the_driver(self) -> None:
        bridge = _bridge()
        pump = PumpDriver(PumpConfig(), bridge)

        # PumpDriver raises SprayError for the three-condition rule (both it and
        # SafetyViolation derive from DroneError; the API maps both to 409).
        with pytest.raises(SprayError, match="prescription"):
            await pump.set_rate(rate_pct=60.0, state=_state(), prescription_active=False)

    @pytest.mark.asyncio
    async def test_a_blocked_nozzle_stops_the_pump(self) -> None:
        """Commanded ON with no flow means a blockage: the monitor must trip and
        the pump must be stopped, not left running dry."""
        bridge = _bridge()
        pump = PumpDriver(PumpConfig(), bridge)
        pump.emergency_stop = AsyncMock()  # type: ignore[method-assign]
        monitor = FlowMonitor(
            FlowConfig(min_flow_lpm=0.5, no_flow_timeout_s=0.05, poll_interval_s=0.01), pump
        )

        monitor.notify_pump_on()
        await asyncio.sleep(0.08)

        with pytest.raises(PumpBlocked):
            await monitor._check_blockage()
        pump.emergency_stop.assert_awaited()


class TestBatteryEscalation:
    @pytest.mark.asyncio
    async def test_battery_drain_escalates_none_then_rtl_then_land(self) -> None:
        bridge = _bridge()
        monitor = BatteryMonitor(BatteryConfig(rtl_pct=25, land_pct=15), bridge)

        assert monitor.evaluate(_state(battery_pct=80)) == BatteryAction.NONE
        assert monitor.evaluate(_state(battery_pct=20)) == BatteryAction.RTL
        assert monitor.evaluate(_state(battery_pct=10)) == BatteryAction.LAND

    @pytest.mark.asyncio
    async def test_a_mission_planned_on_a_low_battery_still_plans(self) -> None:
        """Planning is not gated on battery — the pre-arm check is. This test
        documents that division so it is not mistaken for a missing check."""
        planner = CoveragePlanner(CoverageConfig(swath_width_m=10.0))

        waypoints = planner.plan(SAFE_FIELD)

        assert waypoints
