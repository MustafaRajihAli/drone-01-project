"""Module: drone.mission_planner.refill_optimizer

Purpose: Plan optimal return-to-base for tank refill when spray tank level
drops below threshold. Inserts RTB + refill + resume waypoints into the mission.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import structlog

from drone.mission_planner.coverage_planner import Waypoint
from drone.prescription_map.coordinate_utils import haversine_distance_m

log = structlog.get_logger(__name__)


@dataclass
class RefillConfig:
    refill_trigger_pct: float = 10.0    # Return to base when tank below this %
    tank_capacity_l: float = 20.0       # Full tank capacity
    refill_time_s: float = 120.0        # Expected ground refill duration (seconds)
    base_lat: float = 0.0               # Landing/refill point
    base_lon: float = 0.0
    base_alt_m: float = 0.0
    return_speed_mps: float = 8.0       # Speed during RTB (faster than spray)


@dataclass
class RefillPlan:
    """A mission segment that includes RTB, refill, and resume."""

    pre_refill_waypoints: list[Waypoint]   # Mission up to the refill point
    rtb_waypoint: Waypoint                  # Go to base
    resume_waypoint: Waypoint               # First waypoint after refill
    post_refill_waypoints: list[Waypoint]   # Remaining mission
    refill_count: int                       # How many refills total


class RefillOptimizer:
    """Insert refill stops into a coverage mission.

    Example:
        ```python
        optimizer = RefillOptimizer(RefillConfig(
            base_lat=33.30, base_lon=44.40,
            refill_trigger_pct=10.0,
        ))
        plan = optimizer.optimize(
            waypoints=coverage_waypoints,
            spray_rate_lpha=20.0,
            field_area_ha=50.0,
        )
        ```
    """

    def __init__(self, config: RefillConfig) -> None:
        self._cfg = config

    def optimize(
        self,
        waypoints: list[Waypoint],
        spray_rate_lpha: float,
        field_area_ha: float,
    ) -> RefillPlan:
        """Split mission waypoints with refill stops as needed.

        Args:
            waypoints: Full coverage path from CoveragePlanner.
            spray_rate_lpha: Average spray rate in L/ha.
            field_area_ha: Total field area to be covered.

        Returns:
            RefillPlan with waypoints grouped around refill stops.
        """
        if not waypoints:
            return RefillPlan(
                pre_refill_waypoints=[],
                rtb_waypoint=self._make_rtb_waypoint(),
                resume_waypoint=self._make_rtb_waypoint(),
                post_refill_waypoints=[],
                refill_count=0,
            )

        total_volume_l = spray_rate_lpha * field_area_ha
        refills_needed = max(0, math.ceil(total_volume_l / self._cfg.tank_capacity_l) - 1)

        log.info(
            "refill_plan",
            total_volume_l=round(total_volume_l, 1),
            tank_l=self._cfg.tank_capacity_l,
            refills=refills_needed,
            waypoints=len(waypoints),
        )

        if refills_needed == 0:
            return RefillPlan(
                pre_refill_waypoints=waypoints,
                rtb_waypoint=self._make_rtb_waypoint(),
                resume_waypoint=waypoints[0],
                post_refill_waypoints=[],
                refill_count=0,
            )

        # Split waypoints at refill intervals
        wps_per_tank = max(1, len(waypoints) // (refills_needed + 1))
        split_idx = wps_per_tank

        pre = waypoints[:split_idx]
        post = waypoints[split_idx:]
        resume_wp = post[0] if post else self._make_rtb_waypoint()

        return RefillPlan(
            pre_refill_waypoints=pre,
            rtb_waypoint=self._make_rtb_waypoint(),
            resume_waypoint=resume_wp,
            post_refill_waypoints=post,
            refill_count=refills_needed,
        )

    def _make_rtb_waypoint(self) -> Waypoint:
        return Waypoint(
            lat=self._cfg.base_lat,
            lon=self._cfg.base_lon,
            alt_m=self._cfg.base_alt_m + 20.0,  # 20 m AGL for RTB
            speed_mps=self._cfg.return_speed_mps,
        )

    def estimate_total_flight_time_s(
        self,
        waypoints: list[Waypoint],
        refill_count: int,
    ) -> float:
        """Estimate total mission time including refill stops."""
        total_distance_m = 0.0
        for i in range(1, len(waypoints)):
            total_distance_m += haversine_distance_m(
                waypoints[i - 1].lat, waypoints[i - 1].lon,
                waypoints[i].lat, waypoints[i].lon,
            )

        avg_speed = 5.0  # m/s
        flight_time = total_distance_m / avg_speed
        refill_time = refill_count * self._cfg.refill_time_s

        return flight_time + refill_time
