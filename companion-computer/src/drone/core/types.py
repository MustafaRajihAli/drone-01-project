"""Module: drone.core.types

Purpose: Shared, immutable, type-safe data models used across all modules.

These are the contract between modules — never pass raw dicts. Always use these.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from enum import IntEnum


class GPSFixType(IntEnum):
    """MAVLink GPS_FIX_TYPE enum."""

    NO_GPS = 0
    NO_FIX = 1
    FIX_2D = 2
    FIX_3D = 3
    DGPS = 4
    RTK_FLOAT = 5
    RTK_FIXED = 6  # Best — required for spray missions

    @property
    def is_acceptable_for_spray(self) -> bool:
        """Return True if fix quality is good enough for autonomous spraying."""
        return self.value >= GPSFixType.RTK_FLOAT


@dataclass(frozen=True)
class Position:
    """Geodetic position with both MSL and AGL altitude."""

    lat: float                # Latitude in decimal degrees (WGS84)
    lon: float                # Longitude in decimal degrees (WGS84)
    alt_msl_m: float          # Altitude above mean sea level (meters)
    alt_agl_m: float          # Altitude above ground level (meters)
    heading_deg: float        # 0–360, 0 = North


@dataclass(frozen=True)
class Battery:
    """Battery telemetry from BATTERY_STATUS message."""

    voltage_v: float          # Total pack voltage
    current_a: float          # Instantaneous current draw
    percentage: int | None    # Remaining 0–100 (None if FC can't estimate)
    cell_voltages_v: list[float] = field(default_factory=list)

    @property
    def min_cell_v(self) -> float:
        """Return the lowest cell voltage (most critical for LiPo safety)."""
        return min(self.cell_voltages_v) if self.cell_voltages_v else 0.0


@dataclass(frozen=True)
class GPSFix:
    """GPS fix quality."""

    fix_type: int             # See GPSFixType enum
    satellites: int           # Number of visible satellites
    hdop: float | None        # Horizontal dilution of precision (lower = better)
    vdop: float | None        # Vertical dilution of precision

    @property
    def is_rtk_fixed(self) -> bool:
        return self.fix_type >= GPSFixType.RTK_FIXED.value


@dataclass(frozen=True)
class SprayState:
    """Spray system telemetry."""

    pump_active: bool = False
    pump_pwm: int = 1000              # Current PWM 1000–2000
    flow_rate_lpm: float = 0.0        # Liters per minute (from flow meter)
    tank_remaining_l: float = 20.0    # Tank fill level
    pressure_bar: float = 0.0
    nozzle_droplet_um: int = 200      # Current droplet size setting


@dataclass(frozen=True)
class DroneState:
    """Complete, immutable snapshot of the drone state.

    Use the ``.with_*`` methods to produce updated copies (functional style).
    """

    timestamp_s: float = 0.0
    armed: bool = False
    mode: str = "UNKNOWN"
    position: Position | None = None
    battery: Battery | None = None
    gps: GPSFix | None = None
    spray: SprayState = field(default_factory=SprayState)

    @classmethod
    def empty(cls) -> DroneState:
        return cls(timestamp_s=time.time())

    def with_heartbeat(self, armed: bool, mode: str) -> DroneState:
        return replace(self, timestamp_s=time.time(), armed=armed, mode=mode)

    def with_position(self, position: Position) -> DroneState:
        return replace(self, timestamp_s=time.time(), position=position)

    def with_battery(self, battery: Battery) -> DroneState:
        return replace(self, timestamp_s=time.time(), battery=battery)

    def with_gps(self, gps: GPSFix) -> DroneState:
        return replace(self, timestamp_s=time.time(), gps=gps)

    def with_spray(self, spray: SprayState) -> DroneState:
        return replace(self, timestamp_s=time.time(), spray=spray)

    def summary(self) -> dict[str, str | float | int | bool | None]:
        """Return a flat dict for logging."""
        return {
            "armed": self.armed,
            "mode": self.mode,
            "lat": self.position.lat if self.position else None,
            "lon": self.position.lon if self.position else None,
            "alt_agl_m": self.position.alt_agl_m if self.position else None,
            "battery_v": self.battery.voltage_v if self.battery else None,
            "battery_pct": self.battery.percentage if self.battery else None,
            "gps_fix": self.gps.fix_type if self.gps else None,
            "spray_pump": self.spray.pump_active,
        }
