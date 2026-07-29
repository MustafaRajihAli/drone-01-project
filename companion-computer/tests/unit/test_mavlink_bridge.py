"""Tests for drone.core.mavlink_bridge.

All tests use mocked pymavlink — no real hardware or SITL required.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from drone.core.exceptions import FCConnectionLost, FCNotConnectedError
from drone.core.mavlink_bridge import BridgeConfig, MavlinkBridge
from drone.core.types import Battery, DroneState, GPSFix, Position


# ─── Helpers ───────────────────────────────────────────────────────────────────


def _make_heartbeat_msg(armed: bool = False, custom_mode: int = 0) -> MagicMock:
    msg = MagicMock()
    msg.get_type.return_value = "HEARTBEAT"
    msg.base_mode = 0b10001010 if armed else 0b00001010  # bit 7 = SAFETY_ARMED
    msg.custom_mode = custom_mode
    msg.autopilot = 3  # MAV_AUTOPILOT_ARDUPILOTMEGA
    msg.type = 2       # MAV_TYPE_QUADROTOR
    msg.system_status = 4
    return msg


def _make_global_pos_msg(lat: float = 33.3, lon: float = 44.4) -> MagicMock:
    msg = MagicMock()
    msg.get_type.return_value = "GLOBAL_POSITION_INT"
    msg.lat = int(lat * 1e7)
    msg.lon = int(lon * 1e7)
    msg.alt = 30_000           # 30 m MSL in mm
    msg.relative_alt = 3_000  # 3 m AGL in mm
    msg.hdg = 9000             # 90.00 degrees (East)
    return msg


def _make_battery_msg(voltage_mv: list[int] | None = None) -> MagicMock:
    msg = MagicMock()
    msg.get_type.return_value = "BATTERY_STATUS"
    msg.voltages = voltage_mv or [3800, 3800, 3800, 65535, 65535, 65535, 65535, 65535, 65535, 65535]
    msg.current_battery = 1500  # 15.00 A
    msg.battery_remaining = 75
    return msg


def _make_gps_msg(fix_type: int = 6, sats: int = 14) -> MagicMock:
    msg = MagicMock()
    msg.get_type.return_value = "GPS_RAW_INT"
    msg.fix_type = fix_type
    msg.satellites_visible = sats
    msg.eph = 50   # 0.50 m HDOP
    msg.epv = 80   # 0.80 m VDOP
    return msg


def _make_statustext_msg(text: str = "Test message", severity: int = 4) -> MagicMock:
    msg = MagicMock()
    msg.get_type.return_value = "STATUSTEXT"
    msg.text = text
    msg.severity = severity
    return msg


def _make_bridge_with_mocked_connection() -> tuple[MavlinkBridge, MagicMock]:
    """Return a bridge wired to a mock mavlink connection."""
    config = BridgeConfig(device="udp:127.0.0.1:14550", baud=921600)
    bridge = MavlinkBridge(config)

    mock_conn = MagicMock()
    mock_conn.target_system = 1
    mock_conn.target_component = 1
    mock_conn.mav = MagicMock()
    bridge._connection = mock_conn
    bridge._connected.set()

    return bridge, mock_conn


# ─── BridgeConfig ──────────────────────────────────────────────────────────────


@pytest.mark.unit
class TestBridgeConfig:
    def test_default_values(self) -> None:
        cfg = BridgeConfig()
        assert cfg.device == "/dev/ttyTHS1"
        assert cfg.baud == 921600
        assert cfg.source_system == 255
        assert cfg.source_component == 190
        assert cfg.heartbeat_hz == 1.0
        assert cfg.reconnect_max_backoff_s == 30.0

    def test_custom_device(self) -> None:
        cfg = BridgeConfig(device="udp:127.0.0.1:14550")
        assert cfg.device == "udp:127.0.0.1:14550"

    def test_config_is_frozen(self) -> None:
        cfg = BridgeConfig()
        with pytest.raises((AttributeError, TypeError)):
            cfg.device = "/dev/ttyUSB0"  # type: ignore[misc]


# ─── MavlinkBridge initialization ─────────────────────────────────────────────


@pytest.mark.unit
class TestMavlinkBridgeInit:
    def test_initial_state_is_empty(self) -> None:
        bridge = MavlinkBridge(BridgeConfig(device="udp:127.0.0.1:14550"))
        state = bridge.state
        assert isinstance(state, DroneState)
        assert state.armed is False
        assert state.position is None
        assert state.battery is None
        assert state.gps is None

    def test_not_connected_on_init(self) -> None:
        bridge = MavlinkBridge(BridgeConfig(device="udp:127.0.0.1:14550"))
        assert not bridge._connected.is_set()

    def test_state_listeners_empty_on_init(self) -> None:
        bridge = MavlinkBridge(BridgeConfig(device="udp:127.0.0.1:14550"))
        assert bridge._state_listeners == []


# ─── State listener registration ──────────────────────────────────────────────


@pytest.mark.unit
class TestStateListeners:
    def test_register_listener(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        received: list[DroneState] = []
        bridge.on_state_update(received.append)
        assert len(bridge._state_listeners) == 1

    def test_multiple_listeners(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        calls: list[str] = []
        bridge.on_state_update(lambda s: calls.append("a"))
        bridge.on_state_update(lambda s: calls.append("b"))
        assert len(bridge._state_listeners) == 2

    def test_listener_called_on_message(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        received: list[DroneState] = []
        bridge.on_state_update(received.append)
        bridge._handle_message(_make_heartbeat_msg())
        assert len(received) == 1

    def test_faulty_listener_does_not_crash_bridge(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge.on_state_update(lambda s: (_ for _ in ()).throw(RuntimeError("boom")))
        # Should log error but not raise
        bridge._handle_message(_make_heartbeat_msg())


# ─── Message parsing — HEARTBEAT ──────────────────────────────────────────────


@pytest.mark.unit
class TestHeartbeatParsing:
    def test_heartbeat_updates_armed_true(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_heartbeat_msg(armed=True))
        assert bridge.state.armed is True

    def test_heartbeat_updates_armed_false(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_heartbeat_msg(armed=False))
        assert bridge.state.armed is False

    def test_heartbeat_updates_last_rx_time(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        before = bridge._last_heartbeat_rx
        bridge._handle_message(_make_heartbeat_msg())
        assert bridge._last_heartbeat_rx > before

    def test_heartbeat_updates_timestamp(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        before = bridge.state.timestamp_s
        bridge._handle_message(_make_heartbeat_msg())
        assert bridge.state.timestamp_s >= before


# ─── Message parsing — GLOBAL_POSITION_INT ────────────────────────────────────


@pytest.mark.unit
class TestPositionParsing:
    def test_position_lat_lon(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_global_pos_msg(lat=33.3152, lon=44.3661))
        pos = bridge.state.position
        assert pos is not None
        assert abs(pos.lat - 33.3152) < 1e-5
        assert abs(pos.lon - 44.3661) < 1e-5

    def test_position_altitude_msl(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_global_pos_msg())
        assert bridge.state.position is not None
        assert bridge.state.position.alt_msl_m == pytest.approx(30.0, abs=0.01)

    def test_position_altitude_agl(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_global_pos_msg())
        assert bridge.state.position is not None
        assert bridge.state.position.alt_agl_m == pytest.approx(3.0, abs=0.01)

    def test_position_heading(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_global_pos_msg())
        assert bridge.state.position is not None
        assert bridge.state.position.heading_deg == pytest.approx(90.0, abs=0.1)

    def test_position_is_immutable_type(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_global_pos_msg())
        assert isinstance(bridge.state.position, Position)


# ─── Message parsing — BATTERY_STATUS ─────────────────────────────────────────


@pytest.mark.unit
class TestBatteryParsing:
    def test_battery_voltage_summed_from_cells(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        # 3 cells at 3800 mV = 11.4 V total
        bridge._handle_message(_make_battery_msg([3800, 3800, 3800, 65535, 65535, 65535, 65535, 65535, 65535, 65535]))
        batt = bridge.state.battery
        assert batt is not None
        assert batt.voltage_v == pytest.approx(11.4, abs=0.01)

    def test_battery_invalid_cells_filtered(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_battery_msg([65535, 65535, 65535, 65535, 65535, 65535, 65535, 65535, 65535, 65535]))
        batt = bridge.state.battery
        assert batt is not None
        assert batt.voltage_v == pytest.approx(0.0)

    def test_battery_current(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_battery_msg())
        assert bridge.state.battery is not None
        assert bridge.state.battery.current_a == pytest.approx(15.0, abs=0.01)

    def test_battery_percentage(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_battery_msg())
        assert bridge.state.battery is not None
        assert bridge.state.battery.percentage == 75

    def test_battery_is_battery_type(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_battery_msg())
        assert isinstance(bridge.state.battery, Battery)


# ─── Message parsing — GPS_RAW_INT ────────────────────────────────────────────


@pytest.mark.unit
class TestGPSParsing:
    def test_gps_fix_type(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_gps_msg(fix_type=6))
        assert bridge.state.gps is not None
        assert bridge.state.gps.fix_type == 6

    def test_gps_satellite_count(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_gps_msg(sats=14))
        assert bridge.state.gps is not None
        assert bridge.state.gps.satellites == 14

    def test_gps_hdop(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_gps_msg())
        assert bridge.state.gps is not None
        assert bridge.state.gps.hdop == pytest.approx(0.50, abs=0.01)

    def test_gps_is_rtk_fixed(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_gps_msg(fix_type=6))
        assert bridge.state.gps is not None
        assert bridge.state.gps.is_rtk_fixed is True

    def test_gps_not_rtk_fixed(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_gps_msg(fix_type=3))
        assert bridge.state.gps is not None
        assert bridge.state.gps.is_rtk_fixed is False

    def test_gps_is_gpsfix_type(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_gps_msg())
        assert isinstance(bridge.state.gps, GPSFix)


# ─── STATUSTEXT ───────────────────────────────────────────────────────────────


@pytest.mark.unit
class TestStatustextParsing:
    def test_statustext_does_not_crash(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_statustext_msg("ArduPilot ready", severity=4))
        # No crash — logged but state unchanged from heartbeat perspective


# ─── Link dead detection ───────────────────────────────────────────────────────


@pytest.mark.unit
class TestLinkDeadDetection:
    def test_link_is_dead_when_no_heartbeat(self) -> None:
        bridge = MavlinkBridge(BridgeConfig(device="udp:127.0.0.1:14550"))
        bridge._last_heartbeat_rx = 0.0  # Never received
        # Should not be considered dead immediately (last_ping = 0 means uninitialized)
        # After a heartbeat is received and then lost, it's dead
        import time
        bridge._last_heartbeat_rx = time.monotonic() - 5.0  # 5 seconds ago
        assert bridge._is_link_dead() is True

    def test_link_is_alive_with_recent_heartbeat(self) -> None:
        import time
        bridge = MavlinkBridge(BridgeConfig(device="udp:127.0.0.1:14550"))
        bridge._last_heartbeat_rx = time.monotonic()
        assert bridge._is_link_dead() is False


# ─── send_command_long ────────────────────────────────────────────────────────


@pytest.mark.unit
class TestSendCommandLong:
    @pytest.mark.asyncio
    async def test_send_command_long_when_connected(self) -> None:
        bridge, mock_conn = _make_bridge_with_mocked_connection()
        from pymavlink import mavutil
        await bridge.send_command_long(
            command=mavutil.mavlink.MAV_CMD_DO_SET_SERVO,
            params=(7, 1500, 0, 0, 0, 0, 0),
        )
        mock_conn.mav.command_long_send.assert_called_once()

    @pytest.mark.asyncio
    async def test_send_command_long_when_disconnected_raises(self) -> None:
        bridge = MavlinkBridge(BridgeConfig(device="udp:127.0.0.1:14550"))
        # _connected not set → disconnected
        from pymavlink import mavutil
        with pytest.raises(FCConnectionLost):
            await bridge.send_command_long(
                command=mavutil.mavlink.MAV_CMD_DO_SET_SERVO,
                params=(7, 1500, 0, 0, 0, 0, 0),
            )

    @pytest.mark.asyncio
    async def test_send_command_long_logs_command(self) -> None:
        bridge, mock_conn = _make_bridge_with_mocked_connection()
        from pymavlink import mavutil
        with patch("drone.core.mavlink_bridge.log") as mock_log:
            await bridge.send_command_long(command=400, params=(0, 0, 0, 0, 0, 0, 0))
            mock_log.info.assert_called()


# ─── Stream state ─────────────────────────────────────────────────────────────


@pytest.mark.unit
class TestStreamState:
    @pytest.mark.asyncio
    async def test_stream_state_yields_current_state(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_heartbeat_msg(armed=True))

        states: list[DroneState] = []
        bridge._stop.set()  # Only yield once (stops stream)
        async for state in bridge.stream_state(hz=100.0):
            states.append(state)
            break

        assert len(states) == 1
        assert states[0].armed is True


# ─── DroneState immutability ──────────────────────────────────────────────────


@pytest.mark.unit
class TestDroneStateImmutability:
    def test_state_updates_produce_new_object(self) -> None:
        bridge, _ = _make_bridge_with_mocked_connection()
        old_state = bridge.state
        bridge._handle_message(_make_heartbeat_msg(armed=True))
        new_state = bridge.state
        assert old_state is not new_state
        assert old_state.armed is False
        assert new_state.armed is True

    def test_multiple_messages_accumulate(self) -> None:
        """Position and battery should both be set after processing their messages."""
        bridge, _ = _make_bridge_with_mocked_connection()
        bridge._handle_message(_make_global_pos_msg(lat=33.3, lon=44.4))
        bridge._handle_message(_make_battery_msg())
        bridge._handle_message(_make_gps_msg())
        state = bridge.state
        assert state.position is not None
        assert state.battery is not None
        assert state.gps is not None
