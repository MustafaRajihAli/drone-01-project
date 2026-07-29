"""Module: drone.safety.watchdog

Purpose: Central watchdog that monitors all critical modules and triggers
emergency procedures when any module fails to send a heartbeat.

Hardware: Software-only. Operates on the companion computer.

Safety:
    - Every safety-critical module MUST register with this watchdog at startup.
    - Modules MUST call `ping(module_name)` at >= 2 Hz.
    - If a module misses 3 consecutive heartbeats (1.5 seconds default), the
      watchdog enters EMERGENCY state and notifies all subscribers.
    - In EMERGENCY state, the spray system MUST shut off immediately.
    - The flight controller's own failsafes remain authoritative for flight safety.

Critical modules registered by default:
    - mavlink_bridge
    - spray_controller
    - ai_vision
    - mission_planner

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum

import structlog

from drone.core.exceptions import WatchdogTimeout

log = structlog.get_logger(__name__)


class WatchdogState(Enum):
    """Overall system state as determined by the watchdog."""

    HEALTHY = "healthy"
    DEGRADED = "degraded"      # One non-critical module dead
    EMERGENCY = "emergency"    # A critical module is dead → spray off, RTL


@dataclass
class ModuleHealth:
    """Tracked health for a single registered module."""

    name: str
    is_critical: bool
    expected_period_s: float
    last_ping_s: float = 0.0
    missed_count: int = 0
    total_pings: int = 0

    def is_dead(self, now_s: float, max_missed: int = 3) -> bool:
        if self.last_ping_s == 0.0:
            return False  # Module hasn't registered its first ping yet
        elapsed = now_s - self.last_ping_s
        return elapsed > (self.expected_period_s * max_missed)


@dataclass
class WatchdogConfig:
    """Configuration."""

    check_interval_s: float = 0.5     # How often we evaluate health
    max_missed_pings: int = 3          # Misses before declaring death
    auto_emergency_actions: bool = True


class Watchdog:
    """Central health monitor for the companion computer.

    Example:
        ```python
        wd = Watchdog(WatchdogConfig())
        wd.register("spray_controller", critical=True, expected_period_s=0.5)
        wd.on_emergency(lambda mod: spray.emergency_stop())
        await wd.start()

        # In the spray module's main loop:
        while True:
            wd.ping("spray_controller")
            ...
        ```
    """

    def __init__(self, config: WatchdogConfig | None = None) -> None:
        self._config = config or WatchdogConfig()
        self._modules: dict[str, ModuleHealth] = {}
        self._state = WatchdogState.HEALTHY
        self._emergency_callbacks: list[Callable[[str], None]] = []
        self._state_callbacks: list[Callable[[WatchdogState], None]] = []
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    # ───────────────────────── Registration ─────────────────────────

    def register(
        self,
        name: str,
        *,
        critical: bool = True,
        expected_period_s: float = 0.5,
    ) -> None:
        """Register a module for health tracking.

        Args:
            name: Unique module identifier.
            critical: If True, this module's death triggers EMERGENCY state.
            expected_period_s: Module must ping at least every X seconds.
        """
        if name in self._modules:
            raise ValueError(f"Module already registered: {name}")
        self._modules[name] = ModuleHealth(
            name=name,
            is_critical=critical,
            expected_period_s=expected_period_s,
        )
        log.info("watchdog_registered", module=name, critical=critical)

    def ping(self, name: str) -> None:
        """Record a heartbeat from a module.

        Modules call this in their main loops to prove they're alive.
        """
        if name not in self._modules:
            log.warning("watchdog_ping_from_unregistered", module=name)
            return
        m = self._modules[name]
        m.last_ping_s = time.monotonic()
        m.missed_count = 0
        m.total_pings += 1

    # ───────────────────────── Lifecycle ─────────────────────────

    async def start(self) -> None:
        """Start the background monitoring loop."""
        log.info("watchdog_starting", modules=list(self._modules.keys()))
        self._task = asyncio.create_task(self._monitor_loop())

    async def stop(self) -> None:
        """Stop the monitoring loop."""
        self._stop.set()
        if self._task is not None:
            await self._task
        log.info("watchdog_stopped")

    async def _monitor_loop(self) -> None:
        """Periodically evaluate the health of all registered modules."""
        while not self._stop.is_set():
            try:
                self._evaluate()
            except Exception as e:
                log.error("watchdog_evaluate_failed", error=str(e))
            await asyncio.sleep(self._config.check_interval_s)

    def _evaluate(self) -> None:
        """Check every module and update overall state."""
        now = time.monotonic()
        dead_critical: list[str] = []
        dead_non_critical: list[str] = []

        for name, m in self._modules.items():
            if m.is_dead(now, self._config.max_missed_pings):
                if m.is_critical:
                    dead_critical.append(name)
                else:
                    dead_non_critical.append(name)

        new_state = WatchdogState.HEALTHY
        if dead_critical:
            new_state = WatchdogState.EMERGENCY
        elif dead_non_critical:
            new_state = WatchdogState.DEGRADED

        if new_state != self._state:
            log.warning(
                "watchdog_state_change",
                old=self._state.value,
                new=new_state.value,
                dead_critical=dead_critical,
                dead_non_critical=dead_non_critical,
            )
            self._state = new_state

            # Fire callbacks
            for cb in self._state_callbacks:
                try:
                    cb(new_state)
                except Exception as e:
                    log.error("watchdog_state_callback_failed", error=str(e))

            if new_state == WatchdogState.EMERGENCY and self._config.auto_emergency_actions:
                for dead in dead_critical:
                    for cb in self._emergency_callbacks:
                        try:
                            cb(dead)
                        except Exception as e:
                            log.error("emergency_callback_failed", error=str(e))

    # ───────────────────────── Public API ─────────────────────────

    @property
    def state(self) -> WatchdogState:
        return self._state

    def on_emergency(self, callback: Callable[[str], None]) -> None:
        """Register a callback fired when any critical module dies.

        The callback receives the name of the dead module.
        """
        self._emergency_callbacks.append(callback)

    def on_state_change(self, callback: Callable[[WatchdogState], None]) -> None:
        """Register a callback fired on any state change."""
        self._state_callbacks.append(callback)

    def health_report(self) -> dict[str, dict[str, float | int | bool]]:
        """Return a dict summary of all module health for logging/API."""
        now = time.monotonic()
        return {
            name: {
                "critical": m.is_critical,
                "alive": not m.is_dead(now, self._config.max_missed_pings),
                "last_ping_s_ago": now - m.last_ping_s if m.last_ping_s else -1.0,
                "total_pings": m.total_pings,
                "expected_period_s": m.expected_period_s,
            }
            for name, m in self._modules.items()
        }

    def assert_healthy(self, module: str) -> None:
        """Raise WatchdogTimeout if a specific module is unhealthy."""
        if module not in self._modules:
            raise ValueError(f"Unknown module: {module}")
        if self._modules[module].is_dead(time.monotonic(), self._config.max_missed_pings):
            raise WatchdogTimeout(f"Module {module} is not responding")
