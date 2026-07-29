"""Module: drone.spray_controller.nozzle_controller

Purpose: Control the 4 centrifugal atomizer nozzles via I²C to achieve the target
droplet size (VMD: Volume Median Diameter in micrometers).

Hardware: 4× TeeJet-equivalent centrifugal atomizers. I²C nozzle control board.
         Droplet size range: 50–500 µm. Controlled by nozzle spin RPM.
         Higher RPM → finer droplets. Lower RPM → coarser droplets.

Safety:
    - Nozzles MUST stop when pump stops (no dry spinning with liquid residue).
    - RPM limits enforced to prevent nozzle damage.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import structlog

log = structlog.get_logger(__name__)

# Empirical RPM ↔ droplet size (VMD µm) calibration table
# Source: manufacturer characterization data
_RPM_VMD_TABLE: list[tuple[int, float]] = [
    (3000, 500),
    (4000, 350),
    (5000, 250),
    (6000, 200),
    (7000, 150),
    (8000, 100),
    (9000, 80),
    (10000, 60),
    (11000, 50),
]

MIN_RPM = 3000
MAX_RPM = 11000


@dataclass
class NozzleConfig:
    target_droplet_um: float = 200.0  # Target VMD
    num_nozzles: int = 4
    ramp_time_s: float = 1.0          # Time to reach target RPM


class NozzleController:
    """Controls centrifugal atomizer nozzles to achieve target droplet size.

    Example:
        ```python
        nozzle = NozzleController(NozzleConfig(target_droplet_um=150))
        await nozzle.set_droplet_size(150.0)
        await nozzle.stop()
        ```
    """

    def __init__(self, config: NozzleConfig | None = None, i2c_bus: Any = None) -> None:
        self._cfg = config or NozzleConfig()
        self._i2c = i2c_bus  # None = simulated / unit test mode
        self._current_rpm = 0
        self._running = False

    def droplet_size_to_rpm(self, target_um: float) -> int:
        """Interpolate RPM from droplet size using calibration table."""
        # Table is sorted descending by VMD (higher VMD = lower RPM)
        if target_um >= _RPM_VMD_TABLE[0][1]:
            return _RPM_VMD_TABLE[0][0]
        if target_um <= _RPM_VMD_TABLE[-1][1]:
            return _RPM_VMD_TABLE[-1][0]

        for i in range(len(_RPM_VMD_TABLE) - 1):
            rpm_lo, vmd_hi = _RPM_VMD_TABLE[i]
            rpm_hi, vmd_lo = _RPM_VMD_TABLE[i + 1]
            if vmd_lo <= target_um <= vmd_hi:
                ratio = (vmd_hi - target_um) / (vmd_hi - vmd_lo)
                return int(rpm_lo + ratio * (rpm_hi - rpm_lo))

        return MAX_RPM

    async def set_droplet_size(self, target_um: float) -> None:
        """Adjust nozzle RPM to achieve the target droplet size.

        Args:
            target_um: Target VMD droplet size in micrometers (50–500).
        """
        target_um = max(50.0, min(500.0, target_um))
        rpm = self.droplet_size_to_rpm(target_um)
        await self._set_rpm(rpm)

    async def start(self) -> None:
        """Start nozzles at configured default droplet size."""
        await self.set_droplet_size(self._cfg.target_droplet_um)
        self._running = True

    async def stop(self) -> None:
        """Stop all nozzles immediately."""
        await self._set_rpm(0)
        self._running = False

    @property
    def current_rpm(self) -> int:
        return self._current_rpm

    @property
    def current_droplet_um(self) -> float:
        """Estimate current droplet size from RPM (reverse lookup)."""
        if self._current_rpm == 0:
            return 0.0
        for i in range(len(_RPM_VMD_TABLE) - 1):
            rpm_lo, vmd_hi = _RPM_VMD_TABLE[i]
            rpm_hi, vmd_lo = _RPM_VMD_TABLE[i + 1]
            if rpm_lo <= self._current_rpm <= rpm_hi:
                ratio = (self._current_rpm - rpm_lo) / max(rpm_hi - rpm_lo, 1)
                return vmd_hi - ratio * (vmd_hi - vmd_lo)
        return _RPM_VMD_TABLE[-1][1]

    async def _set_rpm(self, rpm: int) -> None:
        rpm = max(0, min(MAX_RPM, rpm))
        self._current_rpm = rpm
        log.info("nozzle_rpm_set", rpm=rpm, droplet_um=self.current_droplet_um if rpm > 0 else 0)

        if self._i2c is not None:
            # Write RPM to I²C nozzle control board (device-specific protocol)
            # High byte and low byte of RPM to register 0x01
            high = (rpm >> 8) & 0xFF
            low = rpm & 0xFF
            self._i2c.write_byte_data(0x40, 0x01, high)
            self._i2c.write_byte_data(0x40, 0x02, low)
        # else: simulated mode (unit tests)
