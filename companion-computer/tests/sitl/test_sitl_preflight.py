"""SITL tests — MASTER_PROMPT Phase 9 item 50.

These require a running ArduPilot SITL instance. They skip with an explanatory
message when one is not reachable rather than passing silently, so a green run
on a machine without SITL is never mistaken for SITL validation. Item 50 ("full
SITL suite must pass 100% before any flight") is satisfied only by a run where
these tests actually execute — check the report for "skipped".

Start SITL first:

    sim_vehicle.py -v ArduCopter --console \\
        --custom-location=33.3175,44.3750,34,0 --out=udp:127.0.0.1:14550

then point the tests at it:

    DRONE_SITL_ENDPOINT=udp:127.0.0.1:14550 pytest tests/sitl -v
"""

from __future__ import annotations

import asyncio
import os
import socket
from urllib.parse import urlparse

import pytest
from drone.core.mavlink_bridge import BridgeConfig, MavlinkBridge
from drone.core.types import GPSFixType
from drone.safety.prearm_checks import PrearmChecker, PrearmConfig

pytestmark = [pytest.mark.sitl, pytest.mark.slow]

SITL_ENDPOINT_ENV = "DRONE_SITL_ENDPOINT"
CONNECT_TIMEOUT_S = 20.0


def _endpoint() -> str | None:
    return os.environ.get(SITL_ENDPOINT_ENV)


def _is_reachable(endpoint: str) -> bool:
    """Best-effort check that something is listening, so an unreachable endpoint
    skips rather than hanging for the full connect timeout."""
    parsed = urlparse(endpoint if "://" in endpoint else f"//{endpoint}")
    host, port = parsed.hostname, parsed.port
    if endpoint.startswith("udp") or host is None or port is None:
        return True  # UDP is connectionless; let the bridge decide
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(2.0)
        return probe.connect_ex((host, port)) == 0


requires_sitl = pytest.mark.skipif(
    _endpoint() is None,
    reason=(
        f"SITL tests need a running ArduPilot SITL instance. Set {SITL_ENDPOINT_ENV} "
        "(e.g. udp:127.0.0.1:14550) after starting sim_vehicle.py — see this "
        "module's docstring and docs/09-field-test-checklist.md."
    ),
)


@pytest.fixture
async def bridge():
    endpoint = _endpoint()
    assert endpoint is not None  # guarded by requires_sitl
    if not _is_reachable(endpoint):
        pytest.skip(f"nothing listening on {endpoint}")

    bridge = MavlinkBridge(BridgeConfig(connection_string=endpoint))
    await bridge.start()
    try:
        deadline = asyncio.get_running_loop().time() + CONNECT_TIMEOUT_S
        while asyncio.get_running_loop().time() < deadline:
            if bridge.state.mode != "UNKNOWN":
                break
            await asyncio.sleep(0.5)
        else:
            pytest.skip(f"no heartbeat from {endpoint} within {CONNECT_TIMEOUT_S}s")
        yield bridge
    finally:
        await bridge.stop()


@requires_sitl
@pytest.mark.asyncio
async def test_heartbeat_populates_state(bridge) -> None:
    """The bridge must track mode and arm state from the FC heartbeat."""
    assert bridge.state.mode != "UNKNOWN"
    assert isinstance(bridge.state.armed, bool)


@requires_sitl
@pytest.mark.asyncio
async def test_gps_reaches_a_usable_fix(bridge) -> None:
    """SITL reports a 3D fix within a few seconds of boot; without one the
    pre-arm check below cannot be meaningfully evaluated."""
    deadline = asyncio.get_running_loop().time() + 30.0
    while asyncio.get_running_loop().time() < deadline:
        if bridge.state.gps is not None and bridge.state.gps.fix_type >= GPSFixType.FIX_3D:
            break
        await asyncio.sleep(0.5)

    assert bridge.state.gps is not None, "no GPS_RAW_INT received"
    assert bridge.state.gps.fix_type >= GPSFixType.FIX_3D


@requires_sitl
@pytest.mark.asyncio
async def test_prearm_checks_run_against_a_live_flight_controller(bridge) -> None:
    """Pre-arm must produce a decision from real telemetry. SITL's simulated
    battery may or may not pass, so the assertion is on a reasoned result, not
    on success — a check that cannot fail proves nothing."""
    checker = PrearmChecker(PrearmConfig(), bridge)

    report = checker.run(bridge.state)

    assert report.outcomes, "pre-arm produced no checks at all"
    assert all(outcome.name for outcome in report.outcomes)
    if not report.all_passed:
        # Every failure must explain itself — an unexplained refusal to arm is
        # what makes crews bypass the check.
        assert all(outcome.message for outcome in report.failures)


@requires_sitl
@pytest.mark.asyncio
async def test_mission_clear_is_accepted_by_the_flight_controller(bridge) -> None:
    """Regression guard for the MISSION_CLEAR_ALL fix: this used to raise
    AttributeError before reaching the FC at all."""
    await bridge.send_mission_clear_all()  # must not raise


def test_sitl_suite_is_wired_even_when_skipped() -> None:
    """Always runs: proves the module imports and the endpoint contract is
    documented, so a missing SITL shows as skips rather than a silent no-op."""
    assert SITL_ENDPOINT_ENV == "DRONE_SITL_ENDPOINT"
    assert requires_sitl.kwargs["reason"]
