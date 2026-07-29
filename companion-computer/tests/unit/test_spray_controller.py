"""Unit tests for spray controller: pump_driver, flow_monitor, pressure_pid, nozzle_controller."""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from drone.core.exceptions import PumpBlocked, SprayError
from drone.core.types import Battery, DroneState, GPSFix, Position, SprayState
from drone.spray_controller.flow_monitor import FlowConfig, FlowMonitor
from drone.spray_controller.nozzle_controller import NozzleConfig, NozzleController
from drone.spray_controller.pressure_pid import PIDConfig, PressurePID
from drone.spray_controller.pump_driver import PumpConfig, PumpDriver


# ─── Helpers ───────────────────────────────────────────────────────────────────

def _armed_state(alt_agl_m: float = 2.0) -> DroneState:
    return DroneState(
        timestamp_s=time.time(),
        armed=True,
        mode="AUTO",
        position=Position(lat=33.3, lon=44.4, alt_msl_m=35.0, alt_agl_m=alt_agl_m, heading_deg=0.0),
        battery=Battery(voltage_v=46.0, current_a=5.0, percentage=80, cell_voltages_v=[3.83] * 12),
        gps=GPSFix(fix_type=6, satellites=14, hdop=0.8, vdop=1.2),
        spray=SprayState(tank_remaining_l=15.0),
    )


def _make_bridge_mock() -> MagicMock:
    bridge = MagicMock()
    bridge.send_command_long = AsyncMock()
    return bridge


# ─── PumpDriver ────────────────────────────────────────────────────────────────


@pytest.mark.unit
class TestPumpDriverThreeConditions:
    def test_allows_spray_when_all_conditions_met(self) -> None:
        bridge = _make_bridge_mock()
        pump = PumpDriver(PumpConfig(), bridge)
        state = _armed_state(alt_agl_m=2.0)
        allowed, reason = pump.can_spray(state, prescription_active=True)
        assert allowed is True
        assert reason == "OK"

    def test_denies_when_not_armed(self) -> None:
        bridge = _make_bridge_mock()
        pump = PumpDriver(PumpConfig(), bridge)
        state = DroneState(
            timestamp_s=time.time(), armed=False, mode="STABILIZE",
            position=Position(lat=33.3, lon=44.4, alt_msl_m=35.0, alt_agl_m=2.0, heading_deg=0.0),
        )
        allowed, reason = pump.can_spray(state, prescription_active=True)
        assert allowed is False
        assert "not armed" in reason.lower()

    def test_denies_when_altitude_too_high(self) -> None:
        bridge = _make_bridge_mock()
        pump = PumpDriver(PumpConfig(), bridge)
        state = _armed_state(alt_agl_m=8.0)  # Above 5 m limit
        allowed, reason = pump.can_spray(state, prescription_active=True)
        assert allowed is False
        assert "alt" in reason.lower() or "5" in reason

    def test_denies_when_no_prescription(self) -> None:
        bridge = _make_bridge_mock()
        pump = PumpDriver(PumpConfig(), bridge)
        state = _armed_state(alt_agl_m=2.0)
        allowed, reason = pump.can_spray(state, prescription_active=False)
        assert allowed is False
        assert "prescription" in reason.lower()

    def test_denies_when_no_position(self) -> None:
        bridge = _make_bridge_mock()
        pump = PumpDriver(PumpConfig(), bridge)
        state = DroneState(timestamp_s=time.time(), armed=True, mode="AUTO")
        allowed, reason = pump.can_spray(state, prescription_active=True)
        assert allowed is False

    @pytest.mark.asyncio
    async def test_set_rate_sends_servo_commands(self) -> None:
        bridge = _make_bridge_mock()
        pump = PumpDriver(PumpConfig(), bridge)
        state = _armed_state(alt_agl_m=2.0)
        await pump.set_rate(70.0, state, prescription_active=True)
        assert bridge.send_command_long.call_count == 2  # Both pump channels
        assert pump.is_active is True

    @pytest.mark.asyncio
    async def test_set_rate_raises_when_conditions_not_met(self) -> None:
        bridge = _make_bridge_mock()
        pump = PumpDriver(PumpConfig(), bridge)
        state = _armed_state(alt_agl_m=2.0)
        with pytest.raises(SprayError):
            await pump.set_rate(70.0, state, prescription_active=False)

    @pytest.mark.asyncio
    async def test_emergency_stop_always_works(self) -> None:
        bridge = _make_bridge_mock()
        pump = PumpDriver(PumpConfig(), bridge)
        await pump.emergency_stop()
        assert pump.is_active is False
        assert pump.current_pwm == 1000

    @pytest.mark.asyncio
    async def test_set_rate_zero_turns_off_without_condition_check(self) -> None:
        bridge = _make_bridge_mock()
        pump = PumpDriver(PumpConfig(), bridge)
        state = _armed_state()
        # Rate 0 = turn off, should not check conditions
        await pump.set_rate(0.0, state, prescription_active=False)
        assert pump.is_active is False


@pytest.mark.unit
class TestPumpPWMConversion:
    def test_rate_to_pwm_zero_gives_min(self) -> None:
        pump = PumpDriver(PumpConfig(pwm_min=1000, pwm_max=2000), _make_bridge_mock())
        assert pump._rate_to_pwm(0.0) == 1000

    def test_rate_to_pwm_100_gives_max(self) -> None:
        pump = PumpDriver(PumpConfig(pwm_min=1000, pwm_max=2000), _make_bridge_mock())
        assert pump._rate_to_pwm(100.0) == 2000

    def test_rate_to_pwm_50_gives_midpoint(self) -> None:
        pump = PumpDriver(PumpConfig(pwm_min=1000, pwm_max=2000), _make_bridge_mock())
        assert pump._rate_to_pwm(50.0) == 1500

    def test_pwm_to_rate_roundtrip(self) -> None:
        pump = PumpDriver(PumpConfig(pwm_min=1000, pwm_max=2000), _make_bridge_mock())
        for rate in (0, 25, 50, 75, 100):
            pwm = pump._rate_to_pwm(float(rate))
            assert abs(pump._pwm_to_rate(pwm) - rate) < 0.1


# ─── FlowMonitor ───────────────────────────────────────────────────────────────


@pytest.mark.unit
class TestFlowMonitor:
    def test_flow_rate_zero_with_no_pulses(self) -> None:
        pump = MagicMock()
        pump.emergency_stop = AsyncMock()
        monitor = FlowMonitor(FlowConfig(sample_window_s=1.0), pump)
        assert monitor.current_lpm == pytest.approx(0.0)

    def test_flow_rate_calculated_from_pulses(self) -> None:
        pump = MagicMock()
        pump.emergency_stop = AsyncMock()
        monitor = FlowMonitor(FlowConfig(liters_per_pulse=1.0 / 450.0, sample_window_s=1.0), pump)
        # Simulate 450 pulses in 1 second = 1 L/s = 60 L/min
        for _ in range(450):
            monitor.record_pulse()
        assert monitor.current_lpm > 0.0

    def test_total_liters_accumulates(self) -> None:
        pump = MagicMock()
        pump.emergency_stop = AsyncMock()
        monitor = FlowMonitor(FlowConfig(liters_per_pulse=0.01), pump)
        for _ in range(100):
            monitor.record_pulse()
        assert monitor.total_liters == pytest.approx(1.0, abs=0.01)

    @pytest.mark.asyncio
    async def test_blockage_triggers_emergency_stop(self) -> None:
        pump = MagicMock()
        pump.emergency_stop = AsyncMock()
        cfg = FlowConfig(no_flow_timeout_s=0.1, min_flow_lpm=0.5, poll_interval_s=0.05)
        monitor = FlowMonitor(cfg, pump)
        monitor.notify_pump_on()
        # Simulate pump on but no pulses → blockage
        await asyncio.sleep(0.05)  # Give pump time to "ramp up" (> 1.0s NOT needed here due to short timeout)

        # Force elapsed > timeout by back-dating pump_on_since
        import time as _time
        monitor._pump_on_since = _time.monotonic() - 0.5  # 0.5s > 0.1s timeout

        with pytest.raises(PumpBlocked):
            await monitor._check_blockage()

        pump.emergency_stop.assert_called_once()

    def test_notify_pump_off_resets_timer(self) -> None:
        pump = MagicMock()
        monitor = FlowMonitor(FlowConfig(), pump)
        monitor.notify_pump_on()
        assert monitor._pump_on_since is not None
        monitor.notify_pump_off()
        assert monitor._pump_on_since is None


# ─── PressurePID ───────────────────────────────────────────────────────────────


@pytest.mark.unit
class TestPressurePID:
    def test_output_is_positive_when_below_setpoint(self) -> None:
        pid = PressurePID(PIDConfig(setpoint_bar=2.0, kp=1.0, ki=0.0, kd=0.0))
        output = pid.compute(measured_pressure_bar=1.0)
        assert output > 0.0

    def test_output_is_negative_when_above_setpoint(self) -> None:
        pid = PressurePID(PIDConfig(setpoint_bar=2.0, kp=1.0, ki=0.0, kd=0.0, output_min=-100.0))
        output = pid.compute(measured_pressure_bar=3.0)
        assert output < 0.0

    def test_output_clamped_to_max(self) -> None:
        pid = PressurePID(PIDConfig(setpoint_bar=10.0, kp=100.0, ki=0.0, kd=0.0, output_max=100.0))
        output = pid.compute(measured_pressure_bar=0.0)
        assert output <= 100.0

    def test_output_clamped_to_min(self) -> None:
        pid = PressurePID(PIDConfig(setpoint_bar=0.0, kp=100.0, ki=0.0, kd=0.0, output_min=0.0))
        output = pid.compute(measured_pressure_bar=5.0)
        assert output >= 0.0

    def test_reset_clears_integrator(self) -> None:
        pid = PressurePID(PIDConfig(setpoint_bar=2.0, kp=0.0, ki=1.0, kd=0.0))
        pid.compute(1.0)   # Build up integral
        pid.reset()
        assert pid._integral == 0.0

    def test_at_setpoint_output_near_zero(self) -> None:
        pid = PressurePID(PIDConfig(setpoint_bar=2.0, kp=1.0, ki=0.0, kd=0.0))
        output = pid.compute(2.0)
        assert abs(output) < 0.1


# ─── NozzleController ──────────────────────────────────────────────────────────


@pytest.mark.unit
class TestNozzleController:
    def test_droplet_size_to_rpm_at_min(self) -> None:
        nozzle = NozzleController()
        rpm = nozzle.droplet_size_to_rpm(50.0)
        assert rpm == 11000  # Finest droplet → highest RPM

    def test_droplet_size_to_rpm_at_max(self) -> None:
        nozzle = NozzleController()
        rpm = nozzle.droplet_size_to_rpm(500.0)
        assert rpm == 3000  # Coarsest droplet → lowest RPM

    def test_droplet_size_to_rpm_midrange(self) -> None:
        nozzle = NozzleController()
        rpm_200 = nozzle.droplet_size_to_rpm(200.0)
        rpm_100 = nozzle.droplet_size_to_rpm(100.0)
        assert rpm_100 > rpm_200  # Finer droplet → higher RPM

    @pytest.mark.asyncio
    async def test_stop_sets_rpm_zero(self) -> None:
        nozzle = NozzleController()
        await nozzle.start()
        await nozzle.stop()
        assert nozzle.current_rpm == 0
        assert nozzle._running is False

    @pytest.mark.asyncio
    async def test_set_droplet_size_clamps_to_range(self) -> None:
        nozzle = NozzleController()
        await nozzle.set_droplet_size(1000.0)   # Way above 500 µm — should clamp
        assert nozzle.current_rpm == 3000        # Min RPM = max droplet
