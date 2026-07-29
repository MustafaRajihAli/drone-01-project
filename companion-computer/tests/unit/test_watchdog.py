"""Tests for drone.safety.watchdog."""

from __future__ import annotations

import asyncio

import pytest

from drone.core.exceptions import WatchdogTimeout
from drone.safety.watchdog import Watchdog, WatchdogConfig, WatchdogState


@pytest.mark.unit
class TestWatchdogRegistration:
    """Tests for module registration."""

    def test_register_module(self) -> None:
        wd = Watchdog()
        wd.register("test_module", critical=True, expected_period_s=0.5)
        assert "test_module" in wd._modules

    def test_register_duplicate_raises(self) -> None:
        wd = Watchdog()
        wd.register("test_module")
        with pytest.raises(ValueError, match="already registered"):
            wd.register("test_module")

    def test_ping_unregistered_module_warns_but_does_not_raise(self) -> None:
        wd = Watchdog()
        wd.ping("unknown_module")  # Should log warning but not crash


@pytest.mark.unit
class TestWatchdogStateTransitions:
    """Tests for HEALTHY → DEGRADED → EMERGENCY transitions."""

    @pytest.mark.asyncio
    async def test_starts_healthy(self) -> None:
        wd = Watchdog()
        assert wd.state == WatchdogState.HEALTHY

    @pytest.mark.asyncio
    async def test_pinged_module_stays_alive(self) -> None:
        wd = Watchdog(WatchdogConfig(check_interval_s=0.05, max_missed_pings=3))
        wd.register("test", critical=True, expected_period_s=0.1)

        await wd.start()
        try:
            # Ping faster than required
            for _ in range(20):
                wd.ping("test")
                await asyncio.sleep(0.05)
            assert wd.state == WatchdogState.HEALTHY
        finally:
            await wd.stop()

    @pytest.mark.asyncio
    async def test_critical_module_death_triggers_emergency(self) -> None:
        wd = Watchdog(WatchdogConfig(check_interval_s=0.05, max_missed_pings=3))
        wd.register("critical_test", critical=True, expected_period_s=0.1)

        emergency_triggered: list[str] = []
        wd.on_emergency(lambda mod: emergency_triggered.append(mod))

        await wd.start()
        try:
            # Send initial ping then go silent
            wd.ping("critical_test")
            await asyncio.sleep(0.05)
            # Wait > 3 * expected_period_s without pinging
            await asyncio.sleep(0.5)
            assert wd.state == WatchdogState.EMERGENCY
            assert "critical_test" in emergency_triggered
        finally:
            await wd.stop()

    @pytest.mark.asyncio
    async def test_non_critical_module_death_triggers_degraded_not_emergency(self) -> None:
        wd = Watchdog(WatchdogConfig(check_interval_s=0.05, max_missed_pings=3))
        wd.register("noncritical_test", critical=False, expected_period_s=0.1)

        await wd.start()
        try:
            wd.ping("noncritical_test")
            await asyncio.sleep(0.05)
            await asyncio.sleep(0.5)
            assert wd.state == WatchdogState.DEGRADED
        finally:
            await wd.stop()


@pytest.mark.unit
class TestWatchdogHealthReport:
    """Tests for health reporting API."""

    @pytest.mark.asyncio
    async def test_health_report_lists_all_modules(self) -> None:
        wd = Watchdog()
        wd.register("module_a", critical=True, expected_period_s=0.5)
        wd.register("module_b", critical=False, expected_period_s=1.0)

        wd.ping("module_a")
        report = wd.health_report()

        assert "module_a" in report
        assert "module_b" in report
        assert report["module_a"]["critical"] is True
        assert report["module_b"]["critical"] is False
        assert report["module_a"]["total_pings"] == 1
        assert report["module_b"]["total_pings"] == 0

    @pytest.mark.asyncio
    async def test_assert_healthy_passes_when_alive(self) -> None:
        wd = Watchdog(WatchdogConfig(max_missed_pings=3))
        wd.register("alive_module", critical=True, expected_period_s=1.0)
        wd.ping("alive_module")
        wd.assert_healthy("alive_module")  # Should not raise

    @pytest.mark.asyncio
    async def test_assert_healthy_raises_when_dead(self) -> None:
        wd = Watchdog(WatchdogConfig(max_missed_pings=3))
        wd.register("dead_module", critical=True, expected_period_s=0.05)
        wd.ping("dead_module")
        await asyncio.sleep(0.5)  # Far longer than 3 * 0.05 = 0.15s
        with pytest.raises(WatchdogTimeout, match="dead_module"):
            wd.assert_healthy("dead_module")

    def test_assert_healthy_unknown_module_raises_value_error(self) -> None:
        wd = Watchdog()
        with pytest.raises(ValueError, match="Unknown module"):
            wd.assert_healthy("nonexistent")
