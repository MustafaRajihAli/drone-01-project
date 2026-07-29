"""Module: drone.safety.prearm_checks

Purpose: Validate that the drone is safe to arm before any mission begins.
All checks must pass before the companion sends ARM command or uploads a mission.

Hardware: Reads state from drone.core.mavlink_bridge. No direct hardware access.

Safety:
    - If ANY check fails, arming is REFUSED.
    - Checks are designed to be conservative — false negatives are preferred
      over false positives (better to refuse a safe drone than arm an unsafe one).
    - See `safety_review.md` for failure mode analysis.

Author: Iraq Smart Agriculture Initiative
License: MIT
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum

import structlog

from drone.core.exceptions import PrearmCheckFailed
from drone.core.types import DroneState, GPSFixType

log = structlog.get_logger(__name__)


class CheckResult(Enum):
    PASS = "pass"
    FAIL = "fail"
    WARN = "warn"


@dataclass(frozen=True)
class CheckOutcome:
    """Result of a single pre-arm check."""

    name: str
    result: CheckResult
    message: str

    @property
    def passed(self) -> bool:
        return self.result == CheckResult.PASS

    @property
    def failed(self) -> bool:
        return self.result == CheckResult.FAIL


@dataclass
class PrearmConfig:
    """Thresholds for pre-arm checks. Load from YAML in production."""

    min_battery_pct: int = 30          # Minimum battery % to allow mission start
    min_battery_v: float = 43.2        # Minimum pack voltage (12S × 3.6 V/cell)
    min_cell_v: float = 3.6            # Minimum per-cell voltage
    min_gps_fix: int = GPSFixType.RTK_FLOAT.value  # Minimum fix type
    min_satellites: int = 10           # Minimum visible satellites
    max_hdop: float = 1.5              # Maximum HDOP for spray missions
    min_tank_l: float = 1.0            # Minimum tank level to start (liters)
    max_age_s: float = 5.0             # Max age of telemetry data (seconds)


@dataclass
class PrearmReport:
    """Aggregated result of all pre-arm checks."""

    outcomes: list[CheckOutcome] = field(default_factory=list)

    @property
    def all_passed(self) -> bool:
        return all(o.passed for o in self.outcomes)

    @property
    def failures(self) -> list[CheckOutcome]:
        return [o for o in self.outcomes if o.failed]

    @property
    def warnings(self) -> list[CheckOutcome]:
        return [o for o in self.outcomes if o.result == CheckResult.WARN]

    def summary(self) -> str:
        status = "PASS" if self.all_passed else "FAIL"
        lines = [f"Pre-arm check: {status}"]
        for o in self.outcomes:
            icon = "✓" if o.passed else "✗" if o.failed else "⚠"
            lines.append(f"  {icon} [{o.name}] {o.message}")
        return "\n".join(lines)


class PrearmChecker:
    """Validates drone state against all pre-arm safety checks.

    Example:
        ```python
        checker = PrearmChecker(PrearmConfig())
        report = checker.run(state)
        if not report.all_passed:
            raise PrearmCheckFailed(report.summary())
        ```
    """

    def __init__(self, config: PrearmConfig | None = None) -> None:
        self._cfg = config or PrearmConfig()

    def run(self, state: DroneState) -> PrearmReport:
        """Run all pre-arm checks against the given drone state.

        Args:
            state: Current drone state snapshot from the MAVLink bridge.

        Returns:
            PrearmReport with outcomes for each check.
        """
        report = PrearmReport()
        checks = [
            self._check_telemetry_fresh,
            self._check_not_already_armed,
            self._check_battery_percentage,
            self._check_battery_voltage,
            self._check_cell_voltage,
            self._check_gps_fix_type,
            self._check_gps_satellites,
            self._check_gps_hdop,
            self._check_tank_level,
        ]
        for check in checks:
            outcome = check(state)
            report.outcomes.append(outcome)
            log.debug("prearm_check", name=outcome.name, result=outcome.result.value, msg=outcome.message)

        if report.all_passed:
            log.info("prearm_all_passed")
        else:
            log.warning("prearm_failed", failures=[o.name for o in report.failures])

        return report

    def assert_safe(self, state: DroneState) -> None:
        """Run all checks and raise PrearmCheckFailed if any fail.

        Args:
            state: Current drone state.

        Raises:
            PrearmCheckFailed: if any check fails.
        """
        report = self.run(state)
        if not report.all_passed:
            raise PrearmCheckFailed(report.summary())

    # ─── Individual checks ──────────────────────────────────────────────────

    def _check_telemetry_fresh(self, state: DroneState) -> CheckOutcome:
        age = time.time() - state.timestamp_s
        if age > self._cfg.max_age_s:
            return CheckOutcome(
                "telemetry_fresh",
                CheckResult.FAIL,
                f"Telemetry is {age:.1f}s old (max {self._cfg.max_age_s}s) — FC link may be down",
            )
        return CheckOutcome("telemetry_fresh", CheckResult.PASS, f"Telemetry age {age:.1f}s OK")

    def _check_not_already_armed(self, state: DroneState) -> CheckOutcome:
        if state.armed:
            return CheckOutcome(
                "not_armed",
                CheckResult.FAIL,
                "Drone is already armed — disarm before running pre-arm checks",
            )
        return CheckOutcome("not_armed", CheckResult.PASS, "Drone is disarmed")

    def _check_battery_percentage(self, state: DroneState) -> CheckOutcome:
        if state.battery is None:
            return CheckOutcome("battery_pct", CheckResult.FAIL, "No battery telemetry received")
        if state.battery.percentage is None:
            return CheckOutcome("battery_pct", CheckResult.WARN, "FC cannot estimate battery %; check power module")
        pct = state.battery.percentage
        if pct < self._cfg.min_battery_pct:
            return CheckOutcome(
                "battery_pct",
                CheckResult.FAIL,
                f"Battery {pct}% below minimum {self._cfg.min_battery_pct}% — charge before flight",
            )
        return CheckOutcome("battery_pct", CheckResult.PASS, f"Battery {pct}% OK")

    def _check_battery_voltage(self, state: DroneState) -> CheckOutcome:
        if state.battery is None:
            return CheckOutcome("battery_voltage", CheckResult.FAIL, "No battery telemetry")
        v = state.battery.voltage_v
        if v < self._cfg.min_battery_v:
            return CheckOutcome(
                "battery_voltage",
                CheckResult.FAIL,
                f"Pack voltage {v:.1f}V below minimum {self._cfg.min_battery_v}V",
            )
        return CheckOutcome("battery_voltage", CheckResult.PASS, f"Pack voltage {v:.1f}V OK")

    def _check_cell_voltage(self, state: DroneState) -> CheckOutcome:
        if state.battery is None:
            return CheckOutcome("cell_voltage", CheckResult.FAIL, "No battery telemetry")
        if not state.battery.cell_voltages_v:
            return CheckOutcome("cell_voltage", CheckResult.WARN, "Cell voltages not reported by FC")
        min_v = state.battery.min_cell_v
        if min_v < self._cfg.min_cell_v:
            return CheckOutcome(
                "cell_voltage",
                CheckResult.FAIL,
                f"Lowest cell {min_v:.3f}V below {self._cfg.min_cell_v}V — possible damaged cell",
            )
        return CheckOutcome("cell_voltage", CheckResult.PASS, f"Min cell {min_v:.3f}V OK")

    def _check_gps_fix_type(self, state: DroneState) -> CheckOutcome:
        if state.gps is None:
            return CheckOutcome("gps_fix", CheckResult.FAIL, "No GPS telemetry received")
        fix = state.gps.fix_type
        if fix < self._cfg.min_gps_fix:
            fix_name = GPSFixType(fix).name if fix in [e.value for e in GPSFixType] else str(fix)
            min_name = GPSFixType(self._cfg.min_gps_fix).name
            return CheckOutcome(
                "gps_fix",
                CheckResult.FAIL,
                f"GPS fix {fix_name} insufficient — need {min_name} for spray missions",
            )
        return CheckOutcome("gps_fix", CheckResult.PASS, f"GPS fix type {GPSFixType(fix).name} OK")

    def _check_gps_satellites(self, state: DroneState) -> CheckOutcome:
        if state.gps is None:
            return CheckOutcome("gps_sats", CheckResult.FAIL, "No GPS telemetry")
        sats = state.gps.satellites
        if sats < self._cfg.min_satellites:
            return CheckOutcome(
                "gps_sats",
                CheckResult.FAIL,
                f"Only {sats} satellites visible (need {self._cfg.min_satellites})",
            )
        return CheckOutcome("gps_sats", CheckResult.PASS, f"{sats} satellites OK")

    def _check_gps_hdop(self, state: DroneState) -> CheckOutcome:
        if state.gps is None:
            return CheckOutcome("gps_hdop", CheckResult.FAIL, "No GPS telemetry")
        if state.gps.hdop is None:
            return CheckOutcome("gps_hdop", CheckResult.WARN, "HDOP not reported")
        hdop = state.gps.hdop
        if hdop > self._cfg.max_hdop:
            return CheckOutcome(
                "gps_hdop",
                CheckResult.FAIL,
                f"HDOP {hdop:.2f} too high (max {self._cfg.max_hdop}) — poor GPS geometry",
            )
        return CheckOutcome("gps_hdop", CheckResult.PASS, f"HDOP {hdop:.2f} OK")

    def _check_tank_level(self, state: DroneState) -> CheckOutcome:
        level = state.spray.tank_remaining_l
        if level < self._cfg.min_tank_l:
            return CheckOutcome(
                "tank_level",
                CheckResult.FAIL,
                f"Tank {level:.1f}L below minimum {self._cfg.min_tank_l}L — refill before mission",
            )
        return CheckOutcome("tank_level", CheckResult.PASS, f"Tank {level:.1f}L OK")
