"""Module: drone.core.exceptions

Purpose: Custom exception hierarchy for the entire drone codebase.

ALL exceptions raised by this codebase inherit from `DroneError`.
This lets external code catch with `except DroneError` to handle any drone issue.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations


class DroneError(Exception):
    """Base for all drone-related exceptions."""


# ─── Connection & communication ───
class CommunicationError(DroneError):
    """Anything related to MAVLink, MQTT, or network."""


class FCNotConnectedError(CommunicationError):
    """Could not establish connection to the flight controller."""


class FCConnectionLost(CommunicationError):
    """Lost an established connection to the flight controller."""


class TimeoutError(CommunicationError):  # noqa: A001
    """A command did not receive an ACK in time."""


# ─── Safety violations ───
class SafetyViolation(DroneError):
    """ANY safety rule was violated. Treat as critical."""


class GeofenceViolation(SafetyViolation):
    """A planned or current position is outside the allowed geofence."""


class BatteryCritical(SafetyViolation):
    """Battery voltage dropped below critical threshold."""


class PrearmCheckFailed(SafetyViolation):
    """A pre-arm safety check did not pass."""


class WatchdogTimeout(SafetyViolation):
    """A module failed to send a heartbeat within the timeout."""


# ─── Mission errors ───
class MissionError(DroneError):
    """Anything about mission planning or execution."""


class InvalidPrescriptionMap(MissionError):
    """Prescription map is malformed, out of bounds, or unsafe."""


class CoveragePlanningError(MissionError):
    """Could not generate a valid coverage plan for the requested field."""


# ─── Spray system ───
class SprayError(DroneError):
    """Anything related to pumps, nozzles, or tank."""


class PumpBlocked(SprayError):
    """Pump commanded ON but flow sensor reports zero flow."""


class TankEmpty(SprayError):
    """Tank reservoir level below operational minimum."""


# ─── AI / vision ───
class VisionError(DroneError):
    """Camera or AI inference errors."""


class ModelLoadFailed(VisionError):
    """Could not load AI model weights."""
