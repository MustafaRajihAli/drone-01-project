"""Module: drone.mission_planner.wind_compensation

Purpose: Adjust coverage track spacing and spray rate based on wind speed
and direction to ensure uniform spray deposition.

Key rules:
    - Upwind tracks: normal rate, normal spacing
    - Crosswind: adjust spacing to account for drift
    - Downwind: reduce rate (droplets travel further)

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import structlog

log = structlog.get_logger(__name__)

MAX_WIND_MPS = 8.0   # Beyond this, spray is not recommended


@dataclass
class WindConditions:
    speed_mps: float        # Wind speed in m/s
    direction_deg: float    # Wind FROM direction (meteorological: 0=N, 90=E)


@dataclass
class WindCompensationResult:
    adjusted_swath_m: float       # Recommended track spacing
    rate_multiplier: float        # Adjust spray rate by this factor
    spray_recommended: bool       # False if wind is too strong
    notes: str                    # Human-readable explanation


class WindCompensator:
    """Compute wind-adjusted swath width and spray rate multiplier.

    Example:
        ```python
        comp = WindCompensator(base_swath_m=5.0)
        result = comp.compensate(
            wind=WindConditions(speed_mps=3.5, direction_deg=270),
            track_bearing_deg=0.0,  # North-South tracks
        )
        print(result.adjusted_swath_m, result.rate_multiplier)
        ```
    """

    def __init__(self, base_swath_m: float = 5.0) -> None:
        self._base_swath = base_swath_m

    def compensate(
        self,
        wind: WindConditions,
        track_bearing_deg: float,
    ) -> WindCompensationResult:
        """Compute compensation for given wind and track orientation.

        Args:
            wind: Current wind conditions.
            track_bearing_deg: Direction the drone flies along the tracks (0=N).

        Returns:
            WindCompensationResult with adjusted parameters.
        """
        if wind.speed_mps > MAX_WIND_MPS:
            return WindCompensationResult(
                adjusted_swath_m=self._base_swath,
                rate_multiplier=0.0,
                spray_recommended=False,
                notes=f"Wind {wind.speed_mps:.1f} m/s exceeds {MAX_WIND_MPS} m/s limit — abort spray",
            )

        # Angle between wind direction and track direction
        # Cross-component = wind pushing spray sideways
        wind_dir_rad = math.radians(wind.direction_deg)
        track_rad = math.radians(track_bearing_deg)
        cross_angle = wind_dir_rad - track_rad

        crosswind_mps = wind.speed_mps * math.sin(cross_angle)
        headwind_mps = wind.speed_mps * math.cos(cross_angle)

        # Droplet drift estimate: assume droplet falls from 3 m AGL at ~1 m/s
        fall_time_s = 3.0  # meters / (approx 1 m/s settling velocity)
        drift_m = abs(crosswind_mps) * fall_time_s

        # Adjust swath: reduce to account for drift
        adjusted_swath = max(1.0, self._base_swath - drift_m * 0.5)

        # Adjust rate: downwind = reduce (droplets travel further)
        if headwind_mps < -1.0:  # Tailwind
            rate_multiplier = max(0.5, 1.0 - abs(headwind_mps) * 0.05)
        elif headwind_mps > 1.0:  # Headwind
            rate_multiplier = min(1.2, 1.0 + headwind_mps * 0.02)  # Slightly increase
        else:
            rate_multiplier = 1.0

        notes = (
            f"Wind {wind.speed_mps:.1f} m/s from {wind.direction_deg:.0f}°. "
            f"Crosswind {crosswind_mps:.1f} m/s, drift ≈ {drift_m:.1f} m. "
            f"Swath adjusted {self._base_swath:.1f}→{adjusted_swath:.1f} m."
        )

        log.info(
            "wind_compensation",
            speed=wind.speed_mps,
            direction=wind.direction_deg,
            drift_m=round(drift_m, 2),
            adjusted_swath=round(adjusted_swath, 2),
            rate_multiplier=round(rate_multiplier, 3),
        )

        return WindCompensationResult(
            adjusted_swath_m=adjusted_swath,
            rate_multiplier=rate_multiplier,
            spray_recommended=True,
            notes=notes,
        )
