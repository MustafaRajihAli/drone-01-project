"""Unit tests for the mission planner: coverage, wind, refill, waypoint upload.

Phase 6 shipped without tests. These cover the geometry that decides where the
drone flies and the geofence gate that decides whether a mission reaches the
flight controller at all.
"""

from __future__ import annotations

import math
from unittest.mock import AsyncMock, MagicMock

import pytest
from drone.core.exceptions import CoveragePlanningError, GeofenceViolation, MissionError
from drone.mission_planner.coverage_planner import CoverageConfig, CoveragePlanner, Waypoint
from drone.mission_planner.refill_optimizer import RefillConfig, RefillOptimizer
from drone.mission_planner.waypoint_generator import (
    MAX_WAYPOINTS,
    WaypointConfig,
    WaypointGenerator,
)
from drone.mission_planner.wind_compensation import (
    MAX_WIND_MPS,
    WindCompensator,
    WindConditions,
)
from drone.safety.geofence_checker import GeofenceChecker

# CI selects unit tests by marker (pytest -m unit).
pytestmark = pytest.mark.unit

# ~100 m x 100 m field near Baghdad (1e-3 deg latitude ~ 111 m).
SQUARE_FIELD = [
    (33.3000, 44.4000),
    (33.3010, 44.4000),
    (33.3010, 44.4012),
    (33.3000, 44.4012),
]


class TestCoveragePlanner:
    def test_plans_a_field_into_waypoints(self) -> None:
        planner = CoveragePlanner(CoverageConfig(swath_width_m=10.0, altitude_m=3.0))

        waypoints = planner.plan(SQUARE_FIELD)

        assert len(waypoints) >= 4
        assert all(isinstance(wp, Waypoint) for wp in waypoints)
        # Every waypoint sits at the configured spray altitude.
        assert {round(wp.alt_m, 3) for wp in waypoints} == {3.0}

    def test_waypoints_stay_inside_the_field_bounds(self) -> None:
        planner = CoveragePlanner(CoverageConfig(swath_width_m=10.0))

        waypoints = planner.plan(SQUARE_FIELD)

        lats = [lat for lat, _ in SQUARE_FIELD]
        lons = [lon for _, lon in SQUARE_FIELD]
        tolerance = 1e-4  # ~11 m, covers NED round-trip error
        for wp in waypoints:
            assert min(lats) - tolerance <= wp.lat <= max(lats) + tolerance
            assert min(lons) - tolerance <= wp.lon <= max(lons) + tolerance

    def test_narrower_swath_produces_more_waypoints(self) -> None:
        wide = CoveragePlanner(CoverageConfig(swath_width_m=20.0)).plan(SQUARE_FIELD)
        narrow = CoveragePlanner(CoverageConfig(swath_width_m=5.0)).plan(SQUARE_FIELD)

        assert len(narrow) > len(wide)

    def test_boustrophedon_alternates_track_direction(self) -> None:
        """Consecutive tracks must run in opposite directions, otherwise the
        drone flies an empty return leg between every pass."""
        planner = CoveragePlanner(CoverageConfig(swath_width_m=10.0, entry_bearing_deg=0.0))

        waypoints = planner.plan(SQUARE_FIELD)

        # Tracks are pairs of endpoints; compare the sign of successive legs.
        assert len(waypoints) >= 4
        first_leg = waypoints[1].lat - waypoints[0].lat
        second_leg = waypoints[3].lat - waypoints[2].lat
        assert first_leg * second_leg < 0, "tracks did not alternate direction"

    def test_polygon_with_fewer_than_three_vertices_is_rejected(self) -> None:
        planner = CoveragePlanner()

        with pytest.raises(CoveragePlanningError, match="at least 3"):
            planner.plan([(33.30, 44.40), (33.31, 44.40)])

    def test_field_too_small_to_fly_is_rejected(self) -> None:
        planner = CoveragePlanner()
        # ~5 m x 5 m — under the 100 m^2 floor.
        tiny = [(33.3000, 44.4000), (33.30005, 44.4000), (33.30005, 44.40005)]

        with pytest.raises(CoveragePlanningError, match="too small"):
            planner.plan(tiny)

    def test_explicit_bearing_overrides_optimization(self) -> None:
        planner = CoveragePlanner(CoverageConfig(entry_bearing_deg=90.0, swath_width_m=10.0))

        # Should not raise, and should honour the requested direction by
        # producing east-west rather than north-south tracks.
        waypoints = planner.plan(SQUARE_FIELD)

        assert len(waypoints) >= 4
        first_track_dlat = abs(waypoints[1].lat - waypoints[0].lat)
        first_track_dlon = abs(waypoints[1].lon - waypoints[0].lon)
        assert first_track_dlon > first_track_dlat

    def test_reference_altitude_offsets_every_waypoint(self) -> None:
        planner = CoveragePlanner(CoverageConfig(swath_width_m=10.0, altitude_m=3.0))

        waypoints = planner.plan(SQUARE_FIELD, ref_alt_m=40.0)

        assert {round(wp.alt_m, 3) for wp in waypoints} == {43.0}


class TestWindCompensation:
    def test_wind_above_the_limit_aborts_spray(self) -> None:
        compensator = WindCompensator(base_swath_m=5.0)

        result = compensator.compensate(
            WindConditions(speed_mps=MAX_WIND_MPS + 0.1, direction_deg=270), 0.0
        )

        assert result.spray_recommended is False
        assert result.rate_multiplier == 0.0
        assert "abort" in result.notes.lower()

    def test_calm_wind_leaves_swath_and_rate_untouched(self) -> None:
        compensator = WindCompensator(base_swath_m=5.0)

        result = compensator.compensate(WindConditions(speed_mps=0.0, direction_deg=0), 0.0)

        assert result.spray_recommended is True
        assert result.adjusted_swath_m == pytest.approx(5.0)
        assert result.rate_multiplier == pytest.approx(1.0)

    def test_crosswind_narrows_the_swath(self) -> None:
        """A pure crosswind blows droplets off the track, so passes must overlap
        more than in still air."""
        compensator = WindCompensator(base_swath_m=5.0)

        crosswind = compensator.compensate(
            WindConditions(speed_mps=4.0, direction_deg=90), track_bearing_deg=0.0
        )

        assert crosswind.adjusted_swath_m < 5.0
        assert crosswind.spray_recommended is True

    def test_swath_never_collapses_below_one_metre(self) -> None:
        compensator = WindCompensator(base_swath_m=2.0)

        result = compensator.compensate(
            WindConditions(speed_mps=MAX_WIND_MPS, direction_deg=90), track_bearing_deg=0.0
        )

        assert result.adjusted_swath_m >= 1.0

    def test_tailwind_reduces_rate_and_headwind_raises_it(self) -> None:
        compensator = WindCompensator(base_swath_m=5.0)

        # Wind FROM 180 while flying toward 0 (north) => tailwind component.
        tailwind = compensator.compensate(
            WindConditions(speed_mps=5.0, direction_deg=180), track_bearing_deg=0.0
        )
        # Wind FROM 0 while flying toward 0 => headwind component.
        headwind = compensator.compensate(
            WindConditions(speed_mps=5.0, direction_deg=0), track_bearing_deg=0.0
        )

        assert tailwind.rate_multiplier < 1.0
        assert headwind.rate_multiplier > 1.0
        assert tailwind.rate_multiplier >= 0.5  # clamped floor
        assert headwind.rate_multiplier <= 1.2  # clamped ceiling


class TestRefillOptimizer:
    @staticmethod
    def _waypoints(count: int) -> list[Waypoint]:
        return [
            Waypoint(lat=33.30 + i * 0.0001, lon=44.40, alt_m=3.0, speed_mps=5.0)
            for i in range(count)
        ]

    def test_mission_within_one_tank_needs_no_refill(self) -> None:
        optimizer = RefillOptimizer(RefillConfig(tank_capacity_l=20.0))

        plan = optimizer.optimize(self._waypoints(10), spray_rate_lpha=2.0, field_area_ha=5.0)

        assert plan.refill_count == 0
        assert len(plan.pre_refill_waypoints) == 10
        assert plan.post_refill_waypoints == []

    def test_volume_beyond_tank_capacity_inserts_refills(self) -> None:
        optimizer = RefillOptimizer(RefillConfig(tank_capacity_l=20.0))

        # 20 L/ha over 5 ha = 100 L => 5 tanks => 4 refills.
        plan = optimizer.optimize(self._waypoints(20), spray_rate_lpha=20.0, field_area_ha=5.0)

        assert plan.refill_count == 4
        assert plan.pre_refill_waypoints
        assert plan.post_refill_waypoints
        # No waypoint is lost or duplicated across the split.
        assert len(plan.pre_refill_waypoints) + len(plan.post_refill_waypoints) == 20

    def test_rtb_waypoint_uses_the_configured_base_and_climbs(self) -> None:
        optimizer = RefillOptimizer(
            RefillConfig(base_lat=33.1, base_lon=44.2, base_alt_m=30.0, return_speed_mps=8.0)
        )

        plan = optimizer.optimize(self._waypoints(4), spray_rate_lpha=1.0, field_area_ha=1.0)

        assert (plan.rtb_waypoint.lat, plan.rtb_waypoint.lon) == (33.1, 44.2)
        assert plan.rtb_waypoint.alt_m == pytest.approx(50.0)  # base + 20 m AGL
        assert plan.rtb_waypoint.speed_mps == pytest.approx(8.0)

    def test_empty_mission_is_handled_without_crashing(self) -> None:
        optimizer = RefillOptimizer(RefillConfig())

        plan = optimizer.optimize([], spray_rate_lpha=20.0, field_area_ha=10.0)

        assert plan.refill_count == 0
        assert plan.pre_refill_waypoints == []
        assert plan.post_refill_waypoints == []

    def test_flight_time_estimate_includes_refill_ground_time(self) -> None:
        optimizer = RefillOptimizer(RefillConfig(refill_time_s=120.0))
        waypoints = self._waypoints(5)

        without = optimizer.estimate_total_flight_time_s(waypoints, refill_count=0)
        with_two = optimizer.estimate_total_flight_time_s(waypoints, refill_count=2)

        assert without > 0
        assert with_two == pytest.approx(without + 240.0)


class TestWaypointGenerator:
    @staticmethod
    def _generator(geofence: MagicMock | None = None) -> tuple[WaypointGenerator, MagicMock]:
        bridge = MagicMock()
        bridge.send_command_long = AsyncMock()
        bridge.send_mission_item_int = AsyncMock()
        bridge.send_mission_clear_all = AsyncMock()
        # spec= is required: MagicMock rejects plain attributes whose names start
        # with "assert", and the geofence gate is assert_waypoints_safe().
        fence = geofence or MagicMock(spec=GeofenceChecker)
        return WaypointGenerator(WaypointConfig(), bridge, fence), bridge

    @staticmethod
    def _waypoints(count: int = 3) -> list[Waypoint]:
        return [
            Waypoint(lat=33.30 + i * 0.001, lon=44.40, alt_m=3.0, speed_mps=5.0)
            for i in range(count)
        ]

    @pytest.mark.asyncio
    async def test_empty_mission_is_refused(self) -> None:
        generator, _ = self._generator()

        with pytest.raises(MissionError, match="empty"):
            await generator.upload_mission([])

    @pytest.mark.asyncio
    async def test_oversized_mission_is_refused_before_upload(self) -> None:
        generator, bridge = self._generator()

        with pytest.raises(MissionError, match=str(MAX_WAYPOINTS)):
            await generator.upload_mission(self._waypoints(MAX_WAYPOINTS + 1))

        bridge.send_mission_item_int.assert_not_called()

    @pytest.mark.asyncio
    async def test_geofence_is_checked_before_the_fc_is_touched(self) -> None:
        """The fence check must gate the upload, not run alongside it — a
        rejected mission must leave the flight controller untouched."""
        fence = MagicMock(spec=GeofenceChecker)
        fence.assert_waypoints_safe.side_effect = GeofenceViolation("inside BIAP")
        generator, bridge = self._generator(fence)

        with pytest.raises(GeofenceViolation):
            await generator.upload_mission(self._waypoints())

        bridge.send_mission_clear_all.assert_not_called()
        bridge.send_mission_item_int.assert_not_called()

    @pytest.mark.asyncio
    async def test_upload_sends_home_takeoff_waypoints_and_rtl(self) -> None:
        generator, bridge = self._generator()
        waypoints = self._waypoints(3)

        count = await generator.upload_mission(waypoints)

        # home + takeoff + 3 coverage + RTL
        assert count == 6
        assert bridge.send_mission_item_int.await_count == 6
        from pymavlink import mavutil

        commands = [c.kwargs["command"] for c in bridge.send_mission_item_int.await_args_list]
        assert commands[1] == mavutil.mavlink.MAV_CMD_NAV_TAKEOFF
        assert commands[-1] == mavutil.mavlink.MAV_CMD_NAV_RETURN_TO_LAUNCH

    @pytest.mark.asyncio
    async def test_existing_mission_is_cleared_first(self) -> None:
        """Stale waypoints left on the FC would be flown alongside the new
        mission, so the clear must happen before any item is sent."""
        generator, bridge = self._generator()
        order: list[str] = []
        bridge.send_mission_clear_all.side_effect = lambda: order.append("clear")
        bridge.send_mission_item_int.side_effect = lambda **_: order.append("item")

        await generator.upload_mission(self._waypoints(2))

        bridge.send_mission_clear_all.assert_awaited_once()
        assert order[0] == "clear"

    @pytest.mark.asyncio
    async def test_clear_uses_the_mission_protocol_not_a_command(self) -> None:
        """MAV_CMD_MISSION_CLEAR_ALL is not a real MAVLink command; routing the
        clear through send_command_long() made every upload raise
        AttributeError at runtime."""
        generator, bridge = self._generator()

        await generator.upload_mission(self._waypoints(2))

        bridge.send_command_long.assert_not_called()

    @pytest.mark.asyncio
    async def test_bridge_failure_is_reported_as_a_mission_error(self) -> None:
        generator, bridge = self._generator()
        bridge.send_mission_item_int.side_effect = RuntimeError("serial closed")

        with pytest.raises(MissionError, match="Failed to send mission item"):
            await generator.upload_mission(self._waypoints(2))

    @pytest.mark.asyncio
    async def test_sequence_numbers_are_contiguous_from_zero(self) -> None:
        generator, bridge = self._generator()

        await generator.upload_mission(self._waypoints(4))

        sequences = [c.kwargs["seq"] for c in bridge.send_mission_item_int.await_args_list]
        assert sequences == list(range(len(sequences)))


def test_boustrophedon_path_has_no_zero_length_legs() -> None:
    """A duplicated waypoint makes the FC hold position; the planner must not
    emit consecutive identical points."""
    waypoints = CoveragePlanner(CoverageConfig(swath_width_m=8.0)).plan(SQUARE_FIELD)

    for previous, current in zip(waypoints, waypoints[1:], strict=False):
        separation = math.hypot(current.lat - previous.lat, current.lon - previous.lon)
        assert separation > 1e-9
