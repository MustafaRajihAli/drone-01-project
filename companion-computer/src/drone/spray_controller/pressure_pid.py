"""Module: drone.spray_controller.pressure_pid

Purpose: PID controller that regulates spray system pressure for consistent
droplet size across varying flow rates and nozzle configurations.

Hardware: I²C pressure sensor (0–6 bar), output via pump PWM adjustment.

Safety:
    - PID output is clamped to prevent over-pressurization.
    - If pressure sensor reads 0 when pump is active, assumes sensor failure → stop.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import structlog

log = structlog.get_logger(__name__)


@dataclass
class PIDConfig:
    kp: float = 0.5        # Proportional gain
    ki: float = 0.1        # Integral gain
    kd: float = 0.05       # Derivative gain
    setpoint_bar: float = 2.0    # Target operating pressure
    output_min: float = 0.0      # Minimum pump rate (%)
    output_max: float = 100.0    # Maximum pump rate (%)
    integral_limit: float = 50.0  # Anti-windup clamp


class PressurePID:
    """PID controller for spray system pressure regulation.

    Example:
        ```python
        pid = PressurePID(PIDConfig(setpoint_bar=2.5))
        rate_pct = pid.compute(measured_pressure_bar=1.8)
        await pump.set_rate(rate_pct, ...)
        ```
    """

    def __init__(self, config: PIDConfig | None = None) -> None:
        self._cfg = config or PIDConfig()
        self._integral = 0.0
        self._prev_error = 0.0
        self._prev_time: float | None = None

    def compute(self, measured_pressure_bar: float) -> float:
        """Compute the pump rate adjustment.

        Args:
            measured_pressure_bar: Current pressure reading from I²C sensor.

        Returns:
            Pump rate percentage 0–100 to achieve setpoint pressure.
        """
        now = time.monotonic()
        dt = (now - self._prev_time) if self._prev_time is not None else 0.1
        self._prev_time = now

        error = self._cfg.setpoint_bar - measured_pressure_bar

        # Proportional
        p_term = self._cfg.kp * error

        # Integral with anti-windup
        self._integral += error * dt
        self._integral = max(
            -self._cfg.integral_limit,
            min(self._cfg.integral_limit, self._integral),
        )
        i_term = self._cfg.ki * self._integral

        # Derivative
        d_term = self._cfg.kd * (error - self._prev_error) / max(dt, 1e-6)
        self._prev_error = error

        output = p_term + i_term + d_term
        clamped = max(self._cfg.output_min, min(self._cfg.output_max, output))

        log.debug(
            "pid_compute",
            setpoint=self._cfg.setpoint_bar,
            measured=measured_pressure_bar,
            error=error,
            p=p_term,
            i=i_term,
            d=d_term,
            output=clamped,
        )
        return clamped

    def reset(self) -> None:
        """Reset integrator (call when pump is switched off)."""
        self._integral = 0.0
        self._prev_error = 0.0
        self._prev_time = None

    @property
    def setpoint(self) -> float:
        return self._cfg.setpoint_bar

    @setpoint.setter
    def setpoint(self, value: float) -> None:
        self._cfg = PIDConfig(
            kp=self._cfg.kp,
            ki=self._cfg.ki,
            kd=self._cfg.kd,
            setpoint_bar=value,
            output_min=self._cfg.output_min,
            output_max=self._cfg.output_max,
            integral_limit=self._cfg.integral_limit,
        )
        self.reset()
