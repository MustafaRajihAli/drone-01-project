"""Unit tests for telemetry: flight logging, MQTT offline queueing, uplink loop.

The field-relevant property here is that losing the link loses no data: rural
Iraqi fields have no reliable 4G, so the offline queue and the on-board logs are
the primary record of a flight, not a convenience.
"""

from __future__ import annotations

import asyncio
import csv
import struct
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from drone.core.types import Battery, DroneState, GPSFix, Position, SprayState
from drone.telemetry.log_recorder import (
    _BINARY_MAGIC,
    _BINARY_STRUCT,
    LogConfig,
    LogRecorder,
)
from drone.telemetry.mqtt_publisher import OFFLINE_QUEUE_MAX, MQTTConfig, MQTTPublisher
from drone.telemetry.uplink_manager import UplinkConfig, UplinkManager

# CI selects unit tests by marker (pytest -m unit).
pytestmark = pytest.mark.unit


def _state(armed: bool = True, battery_pct: int = 80) -> DroneState:
    return DroneState(
        timestamp_s=time.time(),
        armed=armed,
        mode="AUTO",
        position=Position(lat=33.31, lon=44.40, alt_msl_m=45.0, alt_agl_m=3.2, heading_deg=90.0),
        battery=Battery(
            voltage_v=48.2, current_a=12.0, percentage=battery_pct, cell_voltages_v=[4.01] * 12
        ),
        gps=GPSFix(fix_type=6, satellites=18, hdop=0.7, vdop=1.0),
        spray=SprayState(
            pump_active=True, flow_rate_lpm=2.4, tank_remaining_l=12.5, pressure_bar=3.1
        ),
    )


class TestLogRecorder:
    @pytest.mark.asyncio
    async def test_start_creates_csv_and_binary_logs(self, tmp_path: Path) -> None:
        recorder = LogRecorder(LogConfig(log_dir=str(tmp_path)))

        await recorder.start()
        await recorder.stop()

        assert list(tmp_path.glob("flight_*.csv"))
        assert list(tmp_path.glob("flight_*.bin"))

    @pytest.mark.asyncio
    async def test_csv_row_carries_the_flight_record(self, tmp_path: Path) -> None:
        recorder = LogRecorder(LogConfig(log_dir=str(tmp_path)))
        await recorder.start()

        await recorder.record(_state())
        await recorder.stop()

        csv_path = next(iter(tmp_path.glob("flight_*.csv")))
        rows = list(csv.DictReader(csv_path.open()))
        assert len(rows) == 1
        assert rows[0]["mode"] == "AUTO"
        assert rows[0]["armed"] == "True"
        assert float(rows[0]["lat"]) == pytest.approx(33.31)
        assert float(rows[0]["tank_l"]) == pytest.approx(12.5)
        assert rows[0]["pump_active"] == "True"

    @pytest.mark.asyncio
    async def test_binary_log_starts_with_the_magic_and_round_trips(self, tmp_path: Path) -> None:
        recorder = LogRecorder(LogConfig(log_dir=str(tmp_path)))
        await recorder.start()

        await recorder.record(_state(battery_pct=77))
        await recorder.stop()

        raw = next(iter(tmp_path.glob("flight_*.bin"))).read_bytes()
        assert raw[:4] == _BINARY_MAGIC
        header = 4 + struct.calcsize("!d")
        timestamp, lat, lon, alt, armed, battery_pct = _BINARY_STRUCT.unpack(
            raw[header : header + _BINARY_STRUCT.size]
        )
        assert lat == pytest.approx(33.31)
        assert lon == pytest.approx(44.40)
        assert alt == pytest.approx(3.2, abs=1e-4)
        assert armed is True
        assert battery_pct == 77
        assert timestamp > 0

    @pytest.mark.asyncio
    async def test_a_state_without_gps_or_battery_still_records(self, tmp_path: Path) -> None:
        """A dropout must not stop the log — the moments around a GPS loss are
        exactly the ones an incident review needs."""
        recorder = LogRecorder(LogConfig(log_dir=str(tmp_path)))
        await recorder.start()

        await recorder.record(DroneState(timestamp_s=time.time(), armed=False, mode="LOITER"))
        await recorder.stop()

        rows = list(csv.DictReader(next(iter(tmp_path.glob("flight_*.csv"))).open()))
        assert rows[0]["lat"] == ""
        assert rows[0]["battery_pct"] == ""

    @pytest.mark.asyncio
    async def test_recording_without_start_is_a_no_op_not_a_crash(self, tmp_path: Path) -> None:
        recorder = LogRecorder(LogConfig(log_dir=str(tmp_path)))

        await recorder.record(_state())  # files never opened

        assert not list(tmp_path.glob("flight_*"))

    @pytest.mark.asyncio
    async def test_oldest_logs_are_pruned_when_over_the_size_cap(self, tmp_path: Path) -> None:
        for index in range(3):
            path = tmp_path / f"flight_2026010{index}_000000.csv"
            path.write_bytes(b"x" * 400)
            # Distinct mtimes so "oldest" is well defined.
            import os

            os.utime(path, (1_700_000_000 + index, 1_700_000_000 + index))

        recorder = LogRecorder(LogConfig(log_dir=str(tmp_path), max_dir_size_bytes=1000))
        await recorder.start()
        await recorder.stop()

        assert not (tmp_path / "flight_20260100_000000.csv").exists()

    @pytest.mark.asyncio
    async def test_record_count_is_tracked(self, tmp_path: Path) -> None:
        recorder = LogRecorder(LogConfig(log_dir=str(tmp_path)))
        await recorder.start()

        for _ in range(5):
            await recorder.record(_state())
        await recorder.stop()

        rows = list(csv.DictReader(next(iter(tmp_path.glob("flight_*.csv"))).open()))
        assert len(rows) == 5


class TestMQTTPublisher:
    @pytest.mark.asyncio
    async def test_publishing_while_disconnected_queues_instead_of_dropping(self) -> None:
        publisher = MQTTPublisher(MQTTConfig())

        await publisher.publish("state", {"armed": True})

        assert len(publisher._offline_queue) == 1
        topic, message = publisher._offline_queue[0]
        assert topic == "iraq/drone/01/state"
        assert '"armed": true' in message

    @pytest.mark.asyncio
    async def test_every_payload_is_timestamped(self) -> None:
        publisher = MQTTPublisher(MQTTConfig())

        await publisher.publish("state", {"armed": False})

        assert '"_ts"' in publisher._offline_queue[0][1]

    @pytest.mark.asyncio
    async def test_offline_queue_is_bounded_and_drops_oldest(self) -> None:
        """An unbounded queue on a long flight without signal is an OOM; the cap
        keeps the newest OFFLINE_QUEUE_MAX messages."""
        publisher = MQTTPublisher(MQTTConfig())

        for index in range(OFFLINE_QUEUE_MAX + 50):
            await publisher.publish("state", {"seq": index})

        assert len(publisher._offline_queue) == OFFLINE_QUEUE_MAX
        assert '"seq": 49' not in publisher._offline_queue[0][1]

    @pytest.mark.asyncio
    async def test_reconnecting_drains_the_queue_in_order(self) -> None:
        publisher = MQTTPublisher(MQTTConfig())
        for index in range(3):
            await publisher.publish("state", {"seq": index})

        client = MagicMock()
        client.publish = AsyncMock()
        publisher._client = client
        publisher._connected = True
        await publisher._drain_offline_queue()

        assert not publisher._offline_queue
        sent = [call.args[1] for call in client.publish.await_args_list]
        assert ['"seq": 0' in sent[0], '"seq": 2' in sent[2]] == [True, True]

    @pytest.mark.asyncio
    async def test_a_failed_publish_is_requeued_not_lost(self) -> None:
        publisher = MQTTPublisher(MQTTConfig())
        client = MagicMock()
        client.publish = AsyncMock(side_effect=RuntimeError("broker gone"))
        publisher._client = client
        publisher._connected = True

        await publisher.publish("state", {"armed": True})

        assert len(publisher._offline_queue) == 1

    @pytest.mark.asyncio
    async def test_drain_stops_and_restores_the_message_on_failure(self) -> None:
        publisher = MQTTPublisher(MQTTConfig())
        await publisher.publish("state", {"seq": 0})
        await publisher.publish("state", {"seq": 1})
        client = MagicMock()
        client.publish = AsyncMock(side_effect=RuntimeError("broker gone"))
        publisher._client = client
        publisher._connected = True

        await publisher._drain_offline_queue()

        assert len(publisher._offline_queue) == 2
        assert '"seq": 0' in publisher._offline_queue[0][1]

    @pytest.mark.asyncio
    async def test_stub_mode_does_not_spin_the_cpu(self) -> None:
        """Without asyncio_mqtt, _connect() returns without raising and without
        connecting. The loop must back off rather than re-attempt at full speed."""
        publisher = MQTTPublisher(MQTTConfig(reconnect_delay_s=0.05))
        attempts = 0

        async def _count_attempts() -> None:
            nonlocal attempts
            attempts += 1
            publisher._connected = False

        publisher._connect = _count_attempts  # type: ignore[method-assign]

        await publisher.start()
        await asyncio.sleep(0.16)
        await publisher.stop()

        # ~3 attempts in 0.16 s at a 0.05 s backoff; an unthrottled loop would
        # run thousands.
        assert 1 <= attempts <= 10

    @pytest.mark.asyncio
    async def test_stop_is_safe_before_start(self) -> None:
        publisher = MQTTPublisher(MQTTConfig())

        await publisher.stop()  # must not raise


class TestUplinkManager:
    @pytest.mark.asyncio
    async def test_publish_loop_records_and_publishes_state(self, tmp_path: Path) -> None:
        bridge = MagicMock()
        bridge.state = _state()
        manager = UplinkManager(
            UplinkConfig(publish_hz=50.0, log=LogConfig(log_dir=str(tmp_path))), bridge
        )
        manager._mqtt = MagicMock()
        manager._mqtt.start = AsyncMock()
        manager._mqtt.stop = AsyncMock()
        manager._mqtt.publish = AsyncMock()

        await manager.start()
        await asyncio.sleep(0.1)
        await manager.stop()

        assert manager._mqtt.publish.await_count >= 1
        assert manager._mqtt.publish.await_args.args[0] == "state"
        rows = list(csv.DictReader(next(iter(tmp_path.glob("flight_*.csv"))).open()))
        assert rows

    @pytest.mark.asyncio
    async def test_a_bridge_error_does_not_kill_the_loop(self, tmp_path: Path) -> None:
        """Telemetry is best-effort: one bad read must not end logging for the
        rest of the flight."""
        bridge = MagicMock()
        type(bridge).state = property(lambda _self: (_ for _ in ()).throw(RuntimeError("no link")))
        manager = UplinkManager(
            UplinkConfig(publish_hz=100.0, log=LogConfig(log_dir=str(tmp_path))), bridge
        )
        manager._mqtt = MagicMock()
        manager._mqtt.start = AsyncMock()
        manager._mqtt.stop = AsyncMock()
        manager._mqtt.publish = AsyncMock()

        await manager.start()
        await asyncio.sleep(0.05)
        still_running = manager._task is not None and not manager._task.done()
        await manager.stop()

        assert still_running

    def test_config_defaults_are_materialised(self) -> None:
        config = UplinkConfig()

        assert isinstance(config.log, LogConfig)
        assert isinstance(config.mqtt, MQTTConfig)
