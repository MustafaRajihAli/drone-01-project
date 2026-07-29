"""Iraq Smart Agriculture Drone — Companion Computer Software Stack.

Package: drone

Submodules:
    core             — MAVLink bridge, types, exceptions, shared utilities.
    ai_vision        — Pest detection, crop monitoring (YOLOv8 + TensorRT).
    spray_controller — Pump, nozzle, and flow management.
    prescription_map — Variable-rate application engine.
    mission_planner  — Autonomous flight path generation.
    safety           — Failsafes, watchdogs, geofencing.
    telemetry        — Cloud uplink and log recording.
    ota_updater      — Over-the-air firmware updates.
    api              — FastAPI server for the ground station.
"""

__version__ = "0.1.0"
__author__ = "Iraq Smart Agriculture Initiative"
__license__ = "MIT"
