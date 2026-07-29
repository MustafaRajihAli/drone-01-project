"""Module: drone.telemetry.mqtt_publisher

Purpose: Publish drone telemetry to an MQTT broker (Mosquitto) for cloud uplink.
Handles offline queuing when connectivity is unavailable.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

import structlog

log = structlog.get_logger(__name__)

OFFLINE_QUEUE_MAX = 1000  # Max messages to buffer when broker is unreachable


@dataclass
class MQTTConfig:
    broker_host: str = "localhost"
    broker_port: int = 1883
    client_id: str = "drone-01"
    keepalive_s: int = 60
    qos: int = 1
    topic_prefix: str = "iraq/drone/01"
    reconnect_delay_s: float = 5.0


class MQTTPublisher:
    """Async MQTT publisher with offline queue.

    Example:
        ```python
        pub = MQTTPublisher(MQTTConfig(broker_host="192.168.1.100"))
        await pub.start()
        await pub.publish("state", {"armed": True, "lat": 33.3})
        ```
    """

    def __init__(self, config: MQTTConfig) -> None:
        self._cfg = config
        self._client: Any = None
        self._connected = False
        self._offline_queue: deque[tuple[str, str]] = deque(maxlen=OFFLINE_QUEUE_MAX)
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        """Start MQTT client and connection loop."""
        self._task = asyncio.create_task(self._connection_loop())
        log.info("mqtt_publisher_starting", broker=f"{self._cfg.broker_host}:{self._cfg.broker_port}")

    async def stop(self) -> None:
        """Disconnect and stop."""
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self._client is not None:
            try:
                await self._client.disconnect()
            except Exception:
                pass

    async def publish(self, subtopic: str, payload: dict[str, Any]) -> None:
        """Publish a JSON payload to the given subtopic.

        Args:
            subtopic: e.g., "state", "gps", "spray"
            payload: dict to serialize as JSON
        """
        topic = f"{self._cfg.topic_prefix}/{subtopic}"
        payload["_ts"] = time.time()
        message = json.dumps(payload, default=str)

        if self._connected and self._client is not None:
            try:
                await self._client.publish(topic, message, qos=self._cfg.qos)
                log.debug("mqtt_published", topic=topic)
            except Exception as e:
                log.warning("mqtt_publish_failed_queuing", error=str(e))
                self._offline_queue.append((topic, message))
        else:
            self._offline_queue.append((topic, message))
            log.debug("mqtt_offline_queued", queue_size=len(self._offline_queue))

    async def _connection_loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self._connect()
                if not self._connected:
                    # _connect() reports stub mode (no asyncio_mqtt) without
                    # raising. Without this wait the loop would spin at full CPU
                    # re-attempting the import forever — on a battery-powered
                    # companion computer that is a flight-duration problem.
                    await asyncio.sleep(self._cfg.reconnect_delay_s)
                    continue
                await self._drain_offline_queue()
                # Stay connected until stop
                while not self._stop.is_set() and self._connected:
                    await asyncio.sleep(1.0)
            except Exception as e:
                log.warning("mqtt_connection_failed", error=str(e), retry_s=self._cfg.reconnect_delay_s)
                self._connected = False
                await asyncio.sleep(self._cfg.reconnect_delay_s)

    async def _connect(self) -> None:
        try:
            import asyncio_mqtt as aiomqtt  # type: ignore[import]
            self._client = aiomqtt.Client(
                hostname=self._cfg.broker_host,
                port=self._cfg.broker_port,
                identifier=self._cfg.client_id,
                keepalive=self._cfg.keepalive_s,
            )
            await self._client.__aenter__()
            self._connected = True
            log.info("mqtt_connected", broker=self._cfg.broker_host)
        except ImportError:
            log.warning("asyncio_mqtt_not_installed_running_in_stub_mode")
            self._connected = False
        except Exception as e:
            self._connected = False
            raise

    async def _drain_offline_queue(self) -> None:
        if not self._offline_queue:
            return
        count = 0
        while self._offline_queue and self._connected:
            topic, message = self._offline_queue.popleft()
            try:
                await self._client.publish(topic, message, qos=self._cfg.qos)
                count += 1
            except Exception as e:
                log.warning("mqtt_drain_failed", error=str(e))
                self._offline_queue.appendleft((topic, message))
                break
        if count:
            log.info("mqtt_offline_queue_drained", count=count)
