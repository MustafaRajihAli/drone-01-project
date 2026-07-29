"""Module: drone.telemetry.log_recorder

Purpose: Write binary + CSV flight logs to disk, rotated daily, max 10 GB.
Logs are the primary forensic tool after a crash — log EVERYTHING.

Hardware: Companion computer storage (eMMC or SD card).

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import asyncio
import csv
import json
import struct
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import structlog

from drone.core.types import DroneState

log = structlog.get_logger(__name__)

MAX_LOG_DIR_BYTES = 10 * 1024 ** 3   # 10 GB


@dataclass
class LogConfig:
    log_dir: str = "/app/logs"
    csv_interval_s: float = 0.2       # 5 Hz CSV logging
    binary_interval_s: float = 0.05   # 20 Hz binary logging
    max_dir_size_bytes: int = MAX_LOG_DIR_BYTES
    rotate_daily: bool = True


# Binary record format: timestamp(d) lat(d) lon(d) alt_agl(f) armed(?) battery_pct(B)
_BINARY_STRUCT = struct.Struct("!dddf?B")
_BINARY_MAGIC = b"DRON"


class LogRecorder:
    """Records flight data in both binary and CSV formats.

    Example:
        ```python
        recorder = LogRecorder(LogConfig())
        await recorder.start()
        await recorder.record(drone_state)
        ```
    """

    def __init__(self, config: LogConfig | None = None) -> None:
        self._cfg = config or LogConfig()
        self._log_dir = Path(self._cfg.log_dir)
        self._csv_file: Any = None
        self._csv_writer: Any = None
        self._bin_file: Any = None
        self._session_id: str = ""
        self._record_count = 0
        self._stop = asyncio.Event()

    async def start(self) -> None:
        """Open log files for the current session."""
        self._log_dir.mkdir(parents=True, exist_ok=True)
        self._check_disk_space()
        self._session_id = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        self._open_files()
        log.info("log_recorder_started", session=self._session_id, dir=str(self._log_dir))

    async def stop(self) -> None:
        """Flush and close log files."""
        self._stop.set()
        self._close_files()
        log.info("log_recorder_stopped", records=self._record_count)

    async def record(self, state: DroneState) -> None:
        """Write a drone state record to both binary and CSV logs."""
        now = time.time()

        # CSV record
        if self._csv_writer is not None:
            row = {
                "timestamp": now,
                "armed": state.armed,
                "mode": state.mode,
                "lat": state.position.lat if state.position else "",
                "lon": state.position.lon if state.position else "",
                "alt_agl_m": state.position.alt_agl_m if state.position else "",
                "heading_deg": state.position.heading_deg if state.position else "",
                "battery_v": state.battery.voltage_v if state.battery else "",
                "battery_pct": state.battery.percentage if state.battery else "",
                "gps_fix": state.gps.fix_type if state.gps else "",
                "gps_sats": state.gps.satellites if state.gps else "",
                "pump_active": state.spray.pump_active,
                "flow_lpm": state.spray.flow_rate_lpm,
                "tank_l": state.spray.tank_remaining_l,
                "pressure_bar": state.spray.pressure_bar,
            }
            self._csv_writer.writerow(row)

        # Binary record
        if self._bin_file is not None:
            lat = state.position.lat if state.position else 0.0
            lon = state.position.lon if state.position else 0.0
            alt = state.position.alt_agl_m if state.position else 0.0
            armed = state.armed
            batt_pct = state.battery.percentage if (state.battery and state.battery.percentage) else 0
            packed = _BINARY_STRUCT.pack(now, lat, lon, float(alt), armed, int(batt_pct))
            self._bin_file.write(packed)

        self._record_count += 1

        if self._record_count % 1000 == 0:
            self._flush()

    def _open_files(self) -> None:
        csv_path = self._log_dir / f"flight_{self._session_id}.csv"
        bin_path = self._log_dir / f"flight_{self._session_id}.bin"

        self._csv_file = csv_path.open("w", newline="")
        fieldnames = [
            "timestamp", "armed", "mode", "lat", "lon", "alt_agl_m", "heading_deg",
            "battery_v", "battery_pct", "gps_fix", "gps_sats",
            "pump_active", "flow_lpm", "tank_l", "pressure_bar",
        ]
        self._csv_writer = csv.DictWriter(self._csv_file, fieldnames=fieldnames)
        self._csv_writer.writeheader()

        self._bin_file = bin_path.open("wb")
        self._bin_file.write(_BINARY_MAGIC)
        self._bin_file.write(struct.pack("!d", time.time()))  # Session start time

        log.info("log_files_opened", csv=str(csv_path), binary=str(bin_path))

    def _close_files(self) -> None:
        if self._csv_file:
            self._csv_file.flush()
            self._csv_file.close()
            self._csv_file = None
        if self._bin_file:
            self._bin_file.flush()
            self._bin_file.close()
            self._bin_file = None

    def _flush(self) -> None:
        if self._csv_file:
            self._csv_file.flush()
        if self._bin_file:
            self._bin_file.flush()

    def _check_disk_space(self) -> None:
        """Prune oldest logs if directory exceeds max size."""
        try:
            total = sum(f.stat().st_size for f in self._log_dir.rglob("*") if f.is_file())
            if total > self._cfg.max_dir_size_bytes:
                files = sorted(self._log_dir.glob("flight_*"), key=lambda f: f.stat().st_mtime)
                while total > self._cfg.max_dir_size_bytes * 0.8 and files:
                    oldest = files.pop(0)
                    size = oldest.stat().st_size
                    oldest.unlink()
                    total -= size
                    log.warning("log_file_pruned", file=oldest.name, freed_mb=size // 1024 // 1024)
        except Exception as e:
            log.warning("disk_space_check_failed", error=str(e))
