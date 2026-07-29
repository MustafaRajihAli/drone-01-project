"""Module: drone.safety.battery_monitor

Purpose: Continuously monitor battery state and trigger automated safety actions
(RTL at low battery, LAND at critical battery) via the MAVLink bridge.

Hardware: Reads BATTERY_STATUS from drone.core.mavlink_bridge.
          Sends MAV_CMD_NAV_RETURN_TO_LAUNCH / MAV_CMD_NAV_LAND via MAVLink.

Safety:
    - RTL threshold (default 25%) triggers Return-To-Launch.
    - LAND threshold (default 15%) triggers immediate landing.
    - Once an action is triggered, it is NOT retriggered for the same charge cycle
      (avoids command flooding).
    - All actions are logged with timestamps for post-incident analysis.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import Enum
from typing import Any

import structlog
from pymavlink import mavutil

from drone.core.exceptions import BatteryCritical
from drone.core.types import DroneState

log = structlog.get_logger(__name__)


class BatteryAction(Enum):
    NONE = "none"
    RTL = "rtl"          # Return to launch (25% by default)
    LAND = "land"        # Land immediately (15% by default)

    @property
    def severity(self) -> int:
        """Escalation rank. Never compare these actions by `.value`: the values
        are strings, and alphabetically "land" < "none" < "rtl", so a max() over
        them silently prefers NONE to LAND — the drone would not be told to land."""
        return {BatteryAction.NONE: 0, BatteryAction.RTL: 1, BatteryAction.LAND: 2}[self]

    def escalate(self, other: BatteryAction) -> BatteryAction:
        """Return whichever action is more severe."""
        return self if self.severity >= other.severity else other


@dataclass
class BatteryConfig:
    """Thresholds and polling rate for battery monitoring."""

    rtl_pct: int = 25           # Trigger RTL at this battery %
    land_pct: int = 15          # Trigger LAND at this battery %
    rtl_cell_v: float = 3.5     # Trigger RTL if any cell falls below this
    land_cell_v: float = 3.4    # Trigger LAND if any cell falls below this
    poll_interval_s: float = 1.0
    require_armed: bool = True  # Only trigger actions when drone is armed


class BatteryMonitor:
    """Async battery health monitor with automated failsafe actions.

    Example:
        ```python
        monitor = BatteryMonitor(BatteryConfig(), bridge)
        monitor.on_action(lambda action, state: print(f"Battery action: {action}"))
        await monitor.start()
        ```
    """

    def __init__(
        self,
        config: BatteryConfig,
        bridge: Any,
    ) -> None:
        self._cfg = config
        self._bridge = bridge
        self._action_callbacks: list[Any] = []
        self._last_action = BatteryAction.NONE
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        """Start the background monitoring loop."""
        log.info("battery_monitor_starting", rtl_pct=self._cfg.rtl_pct, land_pct=self._cfg.land_pct)
        self._task = asyncio.create_task(self._monitor_loop())

    async def stop(self) -> None:
        """Stop the monitoring loop."""
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        log.info("battery_monitor_stopped")

    def on_action(self, callback: Any) -> None:
        """Register a callback fired when a battery action is triggered.

        Callback signature: ``(action: BatteryAction, state: DroneState) -> None``
        """
        self._action_callbacks.append(callback)

    def evaluate(self, state: DroneState) -> BatteryAction:
        """Determine what action (if any) the current state requires.

        Args:
            state: Current drone state.

        Returns:
            BatteryAction the system should take (may be NONE).
        """
        if state.battery is None:
            return BatteryAction.NONE

        batt = state.battery
        action = BatteryAction.NONE

        # Check cell voltage first (more reliable indicator than %)
        if batt.cell_voltages_v:
            min_cell = batt.min_cell_v
            if min_cell <= self._cfg.land_cell_v:
                action = BatteryAction.LAND
            elif min_cell <= self._cfg.rtl_cell_v:
                action = BatteryAction.RTL

        # Also check percentage (belt-and-suspenders). Escalation is by
        # severity, so whichever indicator is worse wins.
        if batt.percentage is not None:
            if batt.percentage <= self._cfg.land_pct:
                action = action.escalate(BatteryAction.LAND)
            elif batt.percentage <= self._cfg.rtl_pct:
                action = action.escalate(BatteryAction.RTL)

        return action

    async def _monitor_loop(self) -> None:
        """Poll state and issue failsafe commands when thresholds are crossed."""
        while not self._stop.is_set():
            try:
                state = self._bridge.state
                await self._process_state(state)
            except Exception as e:
                log.error("battery_monitor_error", error=str(e))
            await asyncio.sleep(self._cfg.poll_interval_s)

    async def _process_state(self, state: DroneState) -> None:
        if self._cfg.require_armed and not state.armed:
            self._last_action = BatteryAction.NONE  # Reset on disarm
            return

        action = self.evaluate(state)

        # Escalation only — never downgrade (RTL → LAND is OK, LAND → RTL is not)
        if action == BatteryAction.NONE or action == self._last_action:
            return
        if action == BatteryAction.RTL and self._last_action == BatteryAction.LAND:
            return  # Already at higher severity

        pct = state.battery.percentage if state.battery else "?"
        log.warning(
            "battery_failsafe_triggered",
            action=action.value,
            battery_pct=pct,
            min_cell_v=state.battery.min_cell_v if state.battery and state.battery.cell_voltages_v else None,
        )

        self._last_action = action

        # Fire user callbacks
        for cb in self._action_callbacks:
            try:
                cb(action, state)
            except Exception as e:
                log.error("battery_action_callback_failed", error=str(e))

        # Execute the action via MAVLink
        await self._execute_action(action)

    async def _execute_action(self, action: BatteryAction) -> None:
        """Send the appropriate MAVLink command."""
        try:
            if action == BatteryAction.RTL:
                log.critical("BATTERY_RTL_COMMAND_SENT")
                await self._bridge.send_command_long(
                    command=mavutil.mavlink.MAV_CMD_NAV_RETURN_TO_LAUNCH,
                    params=(0, 0, 0, 0, 0, 0, 0),
                )
            elif action == BatteryAction.LAND:
                log.critical("BATTERY_LAND_COMMAND_SENT")
                await self._bridge.send_command_long(
                    command=mavutil.mavlink.MAV_CMD_NAV_LAND,
                    params=(0, 0, 0, float("nan"), 0, 0, 0),
                )
        except Exception as e:
            log.critical("battery_failsafe_command_failed", error=str(e), action=action.value)
            raise BatteryCritical(f"Failed to execute {action.value}: {e}") from e
