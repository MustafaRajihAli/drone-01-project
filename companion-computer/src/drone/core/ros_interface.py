"""Module: drone.core.ros_interface

Purpose: Thin abstraction layer for ROS 2 pub/sub. Provides a consistent API so
the rest of the codebase never imports rclpy directly — making unit tests possible
without a full ROS 2 installation.

Design notes:
    - All ROS 2 imports are guarded behind TYPE_CHECKING or lazy imports.
    - When running outside ROS 2 (e.g., in unit tests), the module falls back to
      stub implementations that use asyncio queues.
    - Topics follow the convention /drone/<module>/<message_type>.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Generic, TypeVar

import structlog

if TYPE_CHECKING:
    pass  # rclpy types only for type checkers

log = structlog.get_logger(__name__)

T = TypeVar("T")

# Set to True when rclpy is available on this system
_ROS2_AVAILABLE = False
try:
    import rclpy  # noqa: F401
    _ROS2_AVAILABLE = True
except ImportError:
    log.debug("rclpy_not_available_using_stub_mode")


# ─── Topic names ─────────────────────────────────────────────────────────────


class Topics:
    """Canonical ROS 2 topic paths for this system."""

    DRONE_STATE = "/drone/state"
    DRONE_POSITION = "/drone/position"
    SPRAY_COMMAND = "/drone/spray/command"
    SPRAY_STATE = "/drone/spray/state"
    AI_DETECTIONS = "/drone/ai/detections"
    MISSION_WAYPOINT = "/drone/mission/waypoint"
    WATCHDOG_PING = "/drone/watchdog/ping"
    TELEMETRY_UPLINK = "/drone/telemetry/uplink"


# ─── Stub implementations (used in tests / non-ROS environments) ──────────────


@dataclass
class StubMessage(Generic[T]):
    """Wraps a message payload for pub/sub in stub mode."""
    data: T


class StubPublisher(Generic[T]):
    """In-process publisher that writes to an asyncio queue."""

    def __init__(self, topic: str, queue: asyncio.Queue[T]) -> None:
        self._topic = topic
        self._queue = queue

    def publish(self, msg: T) -> None:
        try:
            self._queue.put_nowait(msg)
        except asyncio.QueueFull:
            log.warning("stub_publisher_queue_full", topic=self._topic)


class StubSubscription(Generic[T]):
    """In-process subscription that reads from an asyncio queue."""

    def __init__(self, topic: str, queue: asyncio.Queue[T]) -> None:
        self._topic = topic
        self._queue = queue

    async def recv(self) -> T:
        return await self._queue.get()

    def recv_nowait(self) -> T | None:
        try:
            return self._queue.get_nowait()
        except asyncio.QueueEmpty:
            return None


# ─── ROS 2 implementations ────────────────────────────────────────────────────


class RosPublisher(Generic[T]):
    """Thin wrapper around rclpy.Publisher."""

    def __init__(self, ros_pub: Any) -> None:
        self._pub = ros_pub

    def publish(self, msg: T) -> None:
        self._pub.publish(msg)


class RosSubscription(Generic[T]):
    """Thin wrapper around rclpy.Subscription (callback-based)."""

    def __init__(self, queue: asyncio.Queue[T]) -> None:
        self._queue = queue

    def _callback(self, msg: T) -> None:
        try:
            self._queue.put_nowait(msg)
        except asyncio.QueueEmpty:
            log.warning("ros_subscription_queue_full")

    async def recv(self) -> T:
        return await self._queue.get()


# ─── RosInterface factory ──────────────────────────────────────────────────────


class RosInterface:
    """Factory + lifecycle manager for ROS 2 pub/sub.

    In ROS 2 environments, creates real rclpy publishers/subscribers.
    In stub mode (no ROS 2), creates asyncio queue-based equivalents.

    Example:
        ```python
        ros = RosInterface(node_name="spray_controller")
        await ros.init()

        pub = ros.create_publisher(str, Topics.SPRAY_COMMAND, queue_size=10)
        pub.publish("on")

        sub = ros.create_subscription(str, Topics.SPRAY_STATE, queue_size=10)
        msg = await sub.recv()
        ```
    """

    def __init__(self, node_name: str) -> None:
        self._node_name = node_name
        self._node: Any = None
        self._stub_mode = not _ROS2_AVAILABLE
        self._queues: dict[str, asyncio.Queue[Any]] = {}

    async def init(self) -> None:
        """Initialize the ROS 2 node (or confirm stub mode)."""
        if self._stub_mode:
            log.info("ros_interface_stub_mode", node=self._node_name)
            return

        import rclpy
        from rclpy.node import Node  # type: ignore[import]
        if not rclpy.ok():
            rclpy.init()
        self._node = Node(self._node_name)
        log.info("ros2_node_created", node=self._node_name)

    async def shutdown(self) -> None:
        """Destroy the ROS 2 node."""
        if self._node is not None:
            self._node.destroy_node()
            self._node = None

    def _get_queue(self, topic: str, queue_size: int) -> asyncio.Queue[Any]:
        if topic not in self._queues:
            self._queues[topic] = asyncio.Queue(maxsize=queue_size)
        return self._queues[topic]

    def create_publisher(
        self,
        msg_type: Any,
        topic: str,
        queue_size: int = 10,
    ) -> StubPublisher[Any] | RosPublisher[Any]:
        """Create a publisher for the given topic."""
        if self._stub_mode:
            q = self._get_queue(topic, queue_size)
            return StubPublisher(topic, q)

        from std_msgs.msg import String  # type: ignore[import]
        ros_pub = self._node.create_publisher(msg_type, topic, queue_size)
        return RosPublisher(ros_pub)

    def create_subscription(
        self,
        msg_type: Any,
        topic: str,
        queue_size: int = 10,
    ) -> StubSubscription[Any] | RosSubscription[Any]:
        """Create a subscription for the given topic."""
        if self._stub_mode:
            q = self._get_queue(topic, queue_size)
            return StubSubscription(topic, q)

        q: asyncio.Queue[Any] = asyncio.Queue(maxsize=queue_size)
        sub = RosSubscription(q)
        self._node.create_subscription(msg_type, topic, sub._callback, queue_size)
        return sub

    @property
    def is_stub_mode(self) -> bool:
        """True when running without ROS 2 (e.g., in unit tests)."""
        return self._stub_mode
