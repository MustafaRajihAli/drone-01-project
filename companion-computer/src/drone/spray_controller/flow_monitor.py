"""Module: drone.spray_controller.flow_monitor

Purpose: Monitor the Hall-effect flow meter and detect pump blockages.
If the pump is commanded ON but no flow is detected for > 3 seconds → emergency stop.

Hardware: Hall-effect flow meter, pulse output to FC (SERIAL5 or analog input).
         Flow rate derived from pulse frequency: pulses/L configurable.

Safety:
    - Blockage detection is MANDATORY per Section 2, Rule 8.
    - No-flow-when-commanded timeout defaults to 3 seconds (configurable).
    - On blockage, PumpBlocked is raised and emergency_stop is called on the pump driver.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

import structlog

from drone.core.exceptions import PumpBlocked

log = structlog.get_logger(__name__)

LITERS_PER_PULSE = 1.0 / 450.0  # Typical flow meter: 450 pulses/L


@dataclass
class FlowConfig:
    liters_per_pulse: float = LITERS_PER_PULSE
    no_flow_timeout_s: float = 3.0       # Emergency stop if no flow after this
    min_flow_lpm: float = 0.5            # Below this when commanded ON = blockage
    sample_window_s: float = 1.0         # Window for flow rate calculation
    poll_interval_s: float = 0.1


class FlowMonitor:
    """Monitors flow sensor and enforces pump blockage detection.

    Example:
        ```python
        flow = FlowMonitor(FlowConfig(), pump_driver)
        flow.record_pulse()           # Called by FC pulse input handler
        await flow.start()
        flow_lpm = flow.current_lpm
        ```
    """

    def __init__(self, config: FlowConfig, pump_driver: Any) -> None:
        self._cfg = config
        self._pump = pump_driver
        self._pulse_times: deque[float] = deque()
        self._total_pulses = 0
        self._pump_on_since: float | None = None
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def record_pulse(self) -> None:
        """Record a single pulse from the Hall-effect sensor.

        Call this from the FC input interrupt or polling routine.
        """
        now = time.monotonic()
        self._pulse_times.append(now)
        self._total_pulses += 1
        # Prune old pulses outside the sample window
        cutoff = now - self._cfg.sample_window_s
        while self._pulse_times and self._pulse_times[0] < cutoff:
            self._pulse_times.popleft()

    @property
    def current_lpm(self) -> float:
        """Return current flow rate in liters per minute."""
        now = time.monotonic()
        cutoff = now - self._cfg.sample_window_s
        recent_pulses = sum(1 for t in self._pulse_times if t >= cutoff)
        pulses_per_second = recent_pulses / self._cfg.sample_window_s
        liters_per_second = pulses_per_second * self._cfg.liters_per_pulse
        return liters_per_second * 60.0

    @property
    def total_liters(self) -> float:
        """Return total volume dispensed since start."""
        return self._total_pulses * self._cfg.liters_per_pulse

    async def start(self) -> None:
        """Start the background blockage detection loop."""
        self._task = asyncio.create_task(self._monitor_loop())
        log.info("flow_monitor_started", timeout_s=self._cfg.no_flow_timeout_s)

    async def stop(self) -> None:
        """Stop monitoring."""
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    def notify_pump_on(self) -> None:
        """Call when pump is commanded ON — starts the blockage timer."""
        self._pump_on_since = time.monotonic()

    def notify_pump_off(self) -> None:
        """Call when pump is commanded OFF — resets the blockage timer."""
        self._pump_on_since = None

    async def _monitor_loop(self) -> None:
        while not self._stop.is_set():
            await self._check_blockage()
            await asyncio.sleep(self._cfg.poll_interval_s)

    async def _check_blockage(self) -> None:
        if self._pump_on_since is None:
            return  # Pump is off

        elapsed = time.monotonic() - self._pump_on_since
        # Give the pump time to ramp up — default 1.0 s in production, but
        # never longer than the configured no-flow timeout (so tests with
        # short timeouts still trip the blockage check).
        if elapsed < min(1.0, self._cfg.no_flow_timeout_s):
            return

        lpm = self.current_lpm
        if lpm < self._cfg.min_flow_lpm and elapsed > self._cfg.no_flow_timeout_s:
            log.critical(
                "pump_blockage_detected",
                elapsed_s=elapsed,
                flow_lpm=lpm,
                total_L=self.total_liters,
            )
            await self._pump.emergency_stop()
            raise PumpBlocked(
                f"Pump commanded ON for {elapsed:.1f}s but flow is {lpm:.2f} L/min "
                f"(threshold {self._cfg.min_flow_lpm} L/min)"
            )
emergency_stop()
            raise PumpBlocked(
                f"Pump commanded ON for {elapsed:.1f}s but flow is {lpm:.2f} L/min "
                f"(threshold {self._cfg.min_flow_lpm} L/min)"
            )
