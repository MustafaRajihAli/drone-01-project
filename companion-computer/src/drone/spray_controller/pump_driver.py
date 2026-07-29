"""Module: drone.spray_controller.pump_driver

Purpose: Low-level driver for the two brushless spray pumps via MAVLink servo commands.

Hardware: Cube Orange+ AUX OUT 7 (pump 1), AUX OUT 8 (pump 2).
PWM range: 1000–2000 µs (1000 = off, 2000 = max flow ~5 L/min).
MAVLink: MAV_CMD_DO_SET_SERVO (SERIAL7_FUNCTION=73, SERIAL8_FUNCTION=74).

Safety:
    - THREE conditions MUST all be true to allow pump activation:
        1. Drone is ARMED
        2. AGL altitude < 5 m
        3. A valid prescription pixel is present at current GPS location
    - Pump runs > 3 s without flow → emergency stop (enforced by flow_monitor.py)
    - All pump state changes are logged with timestamps.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import structlog
from pymavlink import mavutil

from drone.core.exceptions import SprayError
from drone.core.types import DroneState

log = structlog.get_logger(__name__)

PWM_OFF = 1000
PWM_MAX = 2000
PUMP1_SERVO_CHANNEL = 7  # FC AUX 7 → SERVO7_FUNCTION=73
PUMP2_SERVO_CHANNEL = 8  # FC AUX 8 → SERVO8_FUNCTION=74
MAX_AGL_FOR_SPRAY_M = 5.0   # Safety rule: spray only below 5 m AGL


@dataclass
class PumpConfig:
    pwm_min: int = PWM_OFF
    pwm_max: int = PWM_MAX
    default_rate_pct: float = 80.0  # SPRAY_PUMP_RATE param
    command_timeout_s: float = 1.0


class PumpDriver:
    """Controls the two spray pumps via MAVLink servo PWM commands.

    Enforces the three-condition arming rule on every activation attempt.

    Example:
        ```python
        pump = PumpDriver(PumpConfig(), bridge)
        await pump.set_rate(rate_pct=70.0, state=drone_state, prescription_active=True)
        await pump.emergency_stop()
        ```
    """

    def __init__(self, config: PumpConfig, bridge: Any) -> None:
        self._cfg = config
        self._bridge = bridge
        self._current_pwm = PWM_OFF
        self._active = False
        self._lock = asyncio.Lock()

    # ─── Three-condition arming check ──────────────────────────────────────

    def can_spray(
        self,
        state: DroneState,
        prescription_active: bool,
    ) -> tuple[bool, str]:
        """Check all three conditions required for pump activation.

        Args:
            state: Current drone state.
            prescription_active: True if prescription map has a non-zero spray
                                 rate at the current GPS position.

        Returns:
            (allowed: bool, reason: str)
        """
        if not state.armed:
            return False, "Drone is not armed"

        if state.position is None:
            return False, "No GPS position — cannot verify AGL altitude"

        if state.position.alt_agl_m >= MAX_AGL_FOR_SPRAY_M:
            return (
                False,
                f"AGL altitude {state.position.alt_agl_m:.1f}m >= {MAX_AGL_FOR_SPRAY_M}m limit",
            )

        if not prescription_active:
            return False, "No valid prescription pixel at current position"

        return True, "OK"

    # ─── Pump control ──────────────────────────────────────────────────────

    async def set_rate(
        self,
        rate_pct: float,
        state: DroneState,
        prescription_active: bool = False,
    ) -> None:
        """Set pump flow rate as a percentage of maximum.

        Args:
            rate_pct: Target flow rate 0–100%.
            state: Current drone state (used for three-condition check).
            prescription_active: Whether prescription map is active at this position.

        Raises:
            SprayError: if the three-condition arming check fails.
        """
        rate_pct = max(0.0, min(100.0, rate_pct))

        if rate_pct > 0.0:
            allowed, reason = self.can_spray(state, prescription_active)
            if not allowed:
                raise SprayError(f"Pump activation refused: {reason}")

        pwm = self._rate_to_pwm(rate_pct)
        async with self._lock:
            await self._set_pwm(pwm)
            self._active = rate_pct > 0.0

    async def emergency_stop(self) -> None:
        """Immediately cut power to both pumps. No conditions checked."""
        log.critical("pump_emergency_stop")
        async with self._lock:
            await self._set_pwm(PWM_OFF)
            self._active = False

    async def stop(self) -> None:
        """Gracefully stop both pumps."""
        async with self._lock:
            await self._set_pwm(PWM_OFF)
            self._active = False
        log.info("pump_stopped")

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def current_pwm(self) -> int:
        return self._current_pwm

    @property
    def current_rate_pct(self) -> float:
        return self._pwm_to_rate(self._current_pwm)

    # ─── Internals ────────────────────────────────────────────────────────

    def _rate_to_pwm(self, rate_pct: float) -> int:
        """Convert 0–100% to PWM 1000–2000."""
        return int(self._cfg.pwm_min + (rate_pct / 100.0) * (self._cfg.pwm_max - self._cfg.pwm_min))

    def _pwm_to_rate(self, pwm: int) -> float:
        """Convert PWM 1000–2000 back to 0–100%."""
        span = self._cfg.pwm_max - self._cfg.pwm_min
        if span == 0:
            return 0.0
        return (pwm - self._cfg.pwm_min) / span * 100.0

    async def _set_pwm(self, pwm: int) -> None:
        """Send MAV_CMD_DO_SET_SERVO for both pump channels."""
        self._current_pwm = pwm
        log.info("pump_pwm_set", pwm=pwm, rate_pct=self._pwm_to_rate(pwm))

        for channel in (PUMP1_SERVO_CHANNEL, PUMP2_SERVO_CHANNEL):
            await self._bridge.send_command_long(
                command=mavutil.mavlink.MAV_CMD_DO_SET_SERVO,
                params=(float(channel), float(pwm), 0, 0, 0, 0, 0),
            )
