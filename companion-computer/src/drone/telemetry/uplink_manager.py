"""Module: drone.telemetry.uplink_manager

Purpose: Coordinate log recorder and MQTT publisher. Publishes telemetry
at 5 Hz when connected, buffers when offline.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import structlog

from drone.core.types import DroneState
from drone.telemetry.log_recorder import LogConfig, LogRecorder
from drone.telemetry.mqtt_publisher import MQTTConfig, MQTTPublisher

log = structlog.get_logger(__name__)


@dataclass
class UplinkConfig:
    publish_hz: float = 5.0
    log: LogConfig = None  # type: ignore[assignment]
    mqtt: MQTTConfig = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.log is None:
            self.log = LogConfig()
        if self.mqtt is None:
            self.mqtt = MQTTConfig()


class UplinkManager:
    """Coordinates telemetry logging and MQTT publishing.

    Example:
        ```python
        mgr = UplinkManager(UplinkConfig(), bridge)
        await mgr.start()
        ```
    """

    def __init__(self, config: UplinkConfig, bridge: Any) -> None:
        self._cfg = config
        self._bridge = bridge
        self._recorder = LogRecorder(config.log)
        self._mqtt = MQTTPublisher(config.mqtt)
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        await self._recorder.start()
        await self._mqtt.start()
        self._task = asyncio.create_task(self._publish_loop())
        log.info("uplink_manager_started", hz=self._cfg.publish_hz)

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        await self._recorder.stop()
        await self._mqtt.stop()
        log.info("uplink_manager_stopped")

    async def _publish_loop(self) -> None:
        interval = 1.0 / self._cfg.publish_hz
        while not self._stop.is_set():
            try:
                state: DroneState = self._bridge.state
                await self._recorder.record(state)
                await self._mqtt.publish("state", state.summary())
            except Exception as e:
                log.error("uplink_publish_error", error=str(e))
            await asyncio.sleep(interval)
