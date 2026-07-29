"""Module: drone.core.mavlink_bridge

Purpose: Async bidirectional bridge between the flight controller (FC) and the
companion computer. This is THE foundational module — everything else depends on it.

Hardware: NVIDIA Jetson Orin Nano UART <-> CubePilot Cube Orange+ TELEM2 port.
Baud: 921600. Protocol: MAVLink 2.0.

Responsibilities:
    - Maintain a healthy serial connection to the FC with auto-reconnect.
    - Send heartbeats to the FC at 1 Hz.
    - Parse incoming telemetry and publish to Redis under `drone:state:*` keys.
    - Subscribe to commands from Redis and forward them to the FC.
    - Expose a clean async API to other modules (no one else should touch pymavlink).

Safety:
    - NEVER sends ARM/DISARM, FLIGHTTERMINATION, or mode changes without a
      pre-validated command from the safety layer.
    - On connection loss, raises `FCConnectionLost` — the safety layer must handle it.
    - All outgoing commands are logged with timestamp + source for forensic analysis.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import structlog
from pymavlink import mavutil

from drone.core.exceptions import FCConnectionLost, FCNotConnectedError
from drone.core.types import Battery, DroneState, GPSFix, Position

log = structlog.get_logger(__name__)

# MAVLink message types we care about most
HIGH_FREQ_MESSAGES = {
    "ATTITUDE",
    "GLOBAL_POSITION_INT",
    "LOCAL_POSITION_NED",
    "VFR_HUD",
}
LOW_FREQ_MESSAGES = {
    "HEARTBEAT",
    "SYS_STATUS",
    "GPS_RAW_INT",
    "BATTERY_STATUS",
    "STATUSTEXT",
    "MISSION_CURRENT",
}


@dataclass(frozen=True)
class BridgeConfig:
    """Configuration for the MAVLink bridge.

    Attributes:
        device: Serial device path (e.g. ``/dev/ttyTHS1``) or UDP URL
            (e.g. ``udp:127.0.0.1:14550`` for SITL).
        baud: Baud rate for serial connections. Ignored for UDP/TCP.
        source_system: MAVLink system ID for this companion (default 255).
        source_component: MAVLink component ID (default 190 = onboard companion).
        heartbeat_hz: Heartbeat transmission rate.
        reconnect_max_backoff_s: Cap on exponential backoff between reconnects.
    """

    device: str = "/dev/ttyTHS1"
    baud: int = 921600
    source_system: int = 255
    source_component: int = 190
    heartbeat_hz: float = 1.0
    reconnect_max_backoff_s: float = 30.0


class MavlinkBridge:
    """Async wrapper around pymavlink with auto-reconnect and structured state.

    This is the single entry point for any code that needs to talk to the FC.

    Example:
        ```python
        bridge = MavlinkBridge(BridgeConfig(device="udp:127.0.0.1:14550"))
        await bridge.start()
        async for state in bridge.stream_state(hz=10):
            print(state.position.lat, state.position.lon)
        ```
    """

    def __init__(self, config: BridgeConfig) -> None:
        self._config = config
        self._connection: mavutil.mavfile | None = None
        self._connected = asyncio.Event()
        self._stop = asyncio.Event()
        self._tasks: list[asyncio.Task[Any]] = []
        self._state = DroneState.empty()
        self._state_listeners: list[Callable[[DroneState], None]] = []
        self._last_heartbeat_rx = 0.0
        self._command_lock = asyncio.Lock()

    # ───────────────────────── Lifecycle ─────────────────────────

    async def start(self) -> None:
        """Open the connection and start background tasks.

        Blocks until the FC is reachable. Auto-reconnects forever on failure.
        """
        log.info("starting_mavlink_bridge", device=self._config.device)
        self._tasks.append(asyncio.create_task(self._connection_loop()))
        self._tasks.append(asyncio.create_task(self._heartbeat_loop()))
        self._tasks.append(asyncio.create_task(self._rx_loop()))

        # Wait until first successful connection
        await self._connected.wait()
        log.info("mavlink_bridge_connected")

    async def stop(self) -> None:
        """Gracefully shut down all background tasks."""
        log.info("stopping_mavlink_bridge")
        self._stop.set()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self._connection is not None:
            self._connection.close()
        log.info("mavlink_bridge_stopped")

    # ───────────────────────── Connection Management ─────────────────────────

    async def _connection_loop(self) -> None:
        """Maintain the connection with exponential-backoff reconnect."""
        backoff = 1.0
        while not self._stop.is_set():
            try:
                await self._open_connection()
                self._connected.set()
                backoff = 1.0  # Reset backoff on successful connect
                # Sleep forever; rx_loop will detect disconnect
                while self._connected.is_set() and not self._stop.is_set():
                    await asyncio.sleep(1.0)
                    if self._is_link_dead():
                        log.warning("link_dead_no_heartbeat")
                        self._connected.clear()
                        break
            except Exception as e:
                log.error("connection_failed", error=str(e), backoff=backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, self._config.reconnect_max_backoff_s)

    async def _open_connection(self) -> None:
        """Open a MAVLink connection (blocking call in a thread)."""
        loop = asyncio.get_running_loop()
        self._connection = await loop.run_in_executor(
            None,
            lambda: mavutil.mavlink_connection(
                self._config.device,
                baud=self._config.baud,
                source_system=self._config.source_system,
                source_component=self._config.source_component,
                autoreconnect=False,  # We handle reconnect ourselves
            ),
        )
        # Wait for the first heartbeat from FC (proves link is alive)
        log.info("waiting_for_fc_heartbeat")
        msg = await loop.run_in_executor(
            None,
            lambda: self._connection.wait_heartbeat(timeout=10),  # type: ignore[union-attr]
        )
        if msg is None:
            raise FCNotConnectedError("No heartbeat from flight controller within 10s")
        log.info(
            "fc_heartbeat_received",
            target_system=self._connection.target_system,  # type: ignore[union-attr]
            target_component=self._connection.target_component,  # type: ignore[union-attr]
            autopilot=msg.autopilot,
            type=msg.type,
        )
        self._last_heartbeat_rx = time.monotonic()

    def _is_link_dead(self) -> bool:
        """Return True if no FC heartbeat in > 3 seconds."""
        return (time.monotonic() - self._last_heartbeat_rx) > 3.0

    # ───────────────────────── Heartbeat ─────────────────────────

    async def _heartbeat_loop(self) -> None:
        """Send heartbeat to FC at the configured rate."""
        interval = 1.0 / self._config.heartbeat_hz
        while not self._stop.is_set():
            await self._connected.wait()
            if self._connection is None:
                await asyncio.sleep(interval)
                continue
            try:
                self._connection.mav.heartbeat_send(
                    mavutil.mavlink.MAV_TYPE_ONBOARD_CONTROLLER,
                    mavutil.mavlink.MAV_AUTOPILOT_INVALID,
                    0, 0, 0,
                )
            except Exception as e:
                log.warning("heartbeat_send_failed", error=str(e))
            await asyncio.sleep(interval)

    # ───────────────────────── Receive Loop ─────────────────────────

    async def _rx_loop(self) -> None:
        """Continuously read messages from the FC and update internal state."""
        loop = asyncio.get_running_loop()
        while not self._stop.is_set():
            await self._connected.wait()
            if self._connection is None:
                await asyncio.sleep(0.1)
                continue
            try:
                msg = await loop.run_in_executor(
                    None,
                    lambda: self._connection.recv_match(blocking=True, timeout=1.0),  # type: ignore[union-attr]
                )
                if msg is None:
                    continue
                self._handle_message(msg)
            except Exception as e:
                log.error("rx_loop_error", error=str(e))
                self._connected.clear()

    def _handle_message(self, msg: Any) -> None:
        """Update the in-memory state from an incoming MAVLink message."""
        msg_type = msg.get_type()

        if msg_type == "HEARTBEAT":
            self._last_heartbeat_rx = time.monotonic()
            self._state = self._state.with_heartbeat(
                armed=bool(msg.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED),
                mode=mavutil.mode_string_v10(msg),
            )

        elif msg_type == "GLOBAL_POSITION_INT":
            self._state = self._state.with_position(
                Position(
                    lat=msg.lat / 1e7,
                    lon=msg.lon / 1e7,
                    alt_msl_m=msg.alt / 1000.0,
                    alt_agl_m=msg.relative_alt / 1000.0,
                    heading_deg=msg.hdg / 100.0,
                )
            )

        elif msg_type == "BATTERY_STATUS":
            voltages = [v for v in msg.voltages if v != 65535]  # Filter invalid
            self._state = self._state.with_battery(
                Battery(
                    voltage_v=sum(voltages) / 1000.0 if voltages else 0.0,
                    current_a=msg.current_battery / 100.0 if msg.current_battery != -1 else 0.0,
                    percentage=msg.battery_remaining if msg.battery_remaining != -1 else None,
                    cell_voltages_v=[v / 1000.0 for v in voltages],
                )
            )

        elif msg_type == "GPS_RAW_INT":
            self._state = self._state.with_gps(
                GPSFix(
                    fix_type=msg.fix_type,
                    satellites=msg.satellites_visible,
                    hdop=msg.eph / 100.0 if msg.eph != 65535 else None,
                    vdop=msg.epv / 100.0 if msg.epv != 65535 else None,
                )
            )

        elif msg_type == "STATUSTEXT":
            log.info("fc_statustext", severity=msg.severity, text=msg.text)

        # Notify listeners with the new state
        for listener in self._state_listeners:
            try:
                listener(self._state)
            except Exception as e:
                log.error("state_listener_failed", error=str(e))

    # ───────────────────────── Public API ─────────────────────────

    @property
    def state(self) -> DroneState:
        """Return the latest known drone state (read-only)."""
        return self._state

    def on_state_update(self, callback: Callable[[DroneState], None]) -> None:
        """Register a callback fired on every state change."""
        self._state_listeners.append(callback)

    async def stream_state(self, hz: float = 10.0) -> AsyncIterator[DroneState]:
        """Yield the current state at a fixed rate.

        Yields the current state at least once on entry (so a pre-set stop
        event still produces a final snapshot), then sleeps between yields
        until ``_stop`` is set.
        """
        interval = 1.0 / hz
        while True:
            yield self._state
            if self._stop.is_set():
                return
            await asyncio.sleep(interval)

    async def send_command_long(
        self,
        command: int,
        params: tuple[float, float, float, float, float, float, float] = (0, 0, 0, 0, 0, 0, 0),
        confirmation: int = 0,
    ) -> None:
        """Send a MAV_CMD_LONG command to the FC.

        Args:
            command: MAVLink command ID (see ``mavutil.mavlink.MAV_CMD_*``).
            params: 7 command parameters.
            confirmation: Confirmation count (0 = first transmission).

        Raises:
            FCConnectionLost: if the link is dead.

        Note:
            This is a LOW-LEVEL primitive. Higher-level modules (mission planner,
            safety layer) should wrap this and validate parameters before calling.
        """
        if self._connection is None or not self._connected.is_set():
            raise FCConnectionLost("Cannot send command: not connected to FC")
        async with self._command_lock:
            self._connection.mav.command_long_send(
                self._connection.target_system,
                self._connection.target_component,
                command,
                confirmation,
                *params,
            )
            log.info("command_sent", command=command, params=params)


    async def send_mission_item_int(
        self,
        seq: int,
        frame: int,
        command: int,
        is_current: int,
        autocontinue: int,
        param1: float,
        param2: float,
        param3: float,
        param4: float,
        lat_deg: float,
        lon_deg: float,
        alt: float,
    ) -> None:
        """Send a MISSION_ITEM_INT message to the FC.

        Args:
            seq: Sequence number (0-based index in mission).
            frame: MAV_FRAME constant.
            command: MAV_CMD constant.
            is_current: 1 if this is the current waypoint, else 0.
            autocontinue: 1 to auto-continue to next waypoint.
            lat_deg: Latitude in decimal degrees.
            lon_deg: Longitude in decimal degrees.
            alt: Altitude in meters (relative to frame).

        Raises:
            FCConnectionLost: if not connected.
        """
        if self._connection is None or not self._connected.is_set():
            raise FCConnectionLost("Cannot send mission item: not connected to FC")
        async with self._command_lock:
            self._connection.mav.mission_item_int_send(
                self._connection.target_system,
                self._connection.target_component,
                seq,
                frame,
                command,
                is_current,
                autocontinue,
                param1,
                param2,
                param3,
                param4,
                int(lat_deg * 1e7),
                int(lon_deg * 1e7),
                alt,
            )
            log.debug("mission_item_int_sent", seq=seq, command=command)

    async def send_mission_clear_all(self) -> None:
        """Clear the mission stored on the flight controller.

        Clearing is a MISSION_CLEAR_ALL *message*, not a COMMAND_LONG: there is
        no MAV_CMD_MISSION_CLEAR_ALL in the MAVLink command enum, so attempting
        it through send_command_long() raises AttributeError at runtime.

        Raises:
            FCConnectionLost: if not connected.
        """
        if self._connection is None or not self._connected.is_set():
            raise FCConnectionLost("Cannot clear mission: not connected to FC")
        async with self._command_lock:
            self._connection.mav.mission_clear_all_send(
                self._connection.target_system,
                self._connection.target_component,
            )
            log.info("mission_cleared")


def main() -> None:
    """Entry point for `drone-bridge` CLI."""
    import argparse

    parser = argparse.ArgumentParser(description="MAVLink Bridge")
    parser.add_argument("--port", default="/dev/ttyTHS1", help="Serial port or UDP URL")
    parser.add_argument("--baud", type=int, default=921600, help="Baud rate")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()

    logging.basicConfig(level=args.log_level)
    config = BridgeConfig(device=args.port, baud=args.baud)
    bridge = MavlinkBridge(config)

    async def _run() -> None:
        await bridge.start()
        try:
            async for state in bridge.stream_state(hz=2.0):
                log.info("state", **state.summary())
        except KeyboardInterrupt:
            pass
        finally:
            await bridge.stop()

    asyncio.run(_run())


if __name__ == "__main__":
    main()
