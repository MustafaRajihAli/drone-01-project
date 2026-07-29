# Field Test Readiness Checklist — Iraq Spray Drone #01

MASTER_PROMPT Phase 9, items 50–51.

> [!CAUTION]
> **Tethered hover only at this stage.** No free flight until three independent
> engineers have signed §5 of this document. An 80 kg octocopter carrying 20 L of
> agricultural chemical is not a prototype you debug in the air.

This is the gate between "the software passes its tests" and "the aircraft
leaves the ground". Work through it in order; every box is a physical check or a
recorded number, not a judgement call.

---

## 1. Software gate

Run from `companion-computer/`:

```bash
PYTHONPATH=src pytest tests -v
```

- [ ] **All tests pass, zero failures.** 308 tests, 80%+ coverage enforced by
      `--cov-fail-under=80`.
- [ ] **No skipped SITL tests.** `tests/sitl/` skips when `DRONE_SITL_ENDPOINT`
      is unset. A green run full of skips is *not* SITL validation:
      ```bash
      sim_vehicle.py -v ArduCopter --custom-location=33.3175,44.3750,34,0 \
          --out=udp:127.0.0.1:14550
      DRONE_SITL_ENDPOINT=udp:127.0.0.1:14550 PYTHONPATH=src pytest tests/sitl -v
      ```
      Confirm the report shows them **passed**, not skipped.
- [ ] `python -m compileall src` is clean.
- [ ] `ruff check src tests` is clean.
- [ ] Companion computer git SHA recorded below.

### Known coverage exclusions

These are deliberately untested in CI and must be validated on the target
hardware instead. Sign-off requires an explicit note for each:

| Module | Why untested | Hardware validation |
|---|---|---|
| `ai_vision/inference.py` | needs Ultralytics + CUDA + trained weights | Bench-run on the Jetson against a recorded frame set; record FPS and detection counts |
| `ai_vision/camera_node.py` | needs a physical Arducam | Confirm 30 FPS capture at 640×640 for 10 minutes without a dropped frame |
| `core/ros_interface.py` | needs a ROS 2 install | Confirm topics publish under `ros2 topic hz` |

---

## 2. Configuration gate

- [ ] `config/` values match the calibration log from
      [`06-calibration-procedures.md`](./06-calibration-procedures.md) — flow
      K-factor, pump PWM limits, tank curve, swath width.
- [ ] `iraq_nofly_zones.geojson` is present and loads: `zone_count > 0`.
      A geofence that loads zero zones passes every waypoint.
- [ ] Zones are **polygons**, not points. `GeofenceChecker` uses the raw geometry
      with no buffering, so a Point feature produces a zero-area zone that
      contains nothing.
- [ ] Geofence rejects a known-bad mission: plan a field over Baghdad
      International (33.2625, 44.2346) and confirm the upload is refused.
- [ ] OTA public key is **not** the all-zero placeholder in
      `ota_updater/signature_verify.py`. With the placeholder in place the
      verifier refuses every bundle by design — provision the real key or leave
      OTA disabled.
- [ ] `cryptography` is installed on the target. Without it the updater refuses
      all bundles (fail-closed).

---

## 3. Hardware gate

- [ ] All items in [`05-ardupilot-setup.md`](./05-ardupilot-setup.md) §4 complete.
- [ ] All items in [`06-calibration-procedures.md`](./06-calibration-procedures.md) complete and signed.
- [ ] Motor order and direction verified with props **off** (§5 of 05-).
- [ ] Props torqued to spec, tracked, and inspected for cracks.
- [ ] Battery: cell voltages within 0.05 V of each other, no puffing.
- [ ] Tank plumbing pressure-tested with water at 1.5× working pressure, no weeps.
- [ ] Physical e-stop / kill switch reachable by the safety pilot, tested.
- [ ] Tether rated ≥ 3× airframe weight, anchored, length limited to 3 m.

---

## 4. Tethered hover test

Personnel: pilot in command, safety observer, spray operator. Fire extinguisher
and first-aid kit on site. Clean water in the tank only — **no chemical**.

| Step | Action | Expected | Pass |
|---|---|---|---|
| 4.1 | Power on, wait for pre-arm | All pre-arm checks pass, each with a reason if not | ☐ |
| 4.2 | Arm, no throttle | Motors spin at idle, no vibration | ☐ |
| 4.3 | Lift to 1 m, hold 60 s | Stable, tether slack, no oscillation | ☐ |
| 4.4 | Check AGL telemetry | Matches tape measure ±0.3 m | ☐ |
| 4.5 | Command spray at 30% (water) | Pump runs, flow meter reads within 10% of §2 curve | ☐ |
| 4.6 | `POST /spray/abort` | Pump stops **immediately**; response says "aborted" | ☐ |
| 4.7 | Repeat 4.6 with the API's pump unwired | Response is **503**, not "aborted" | ☐ |
| 4.8 | Raise to 6 m AGL, command spray | Pump **refuses** — above the 5 m interlock | ☐ |
| 4.9 | Disarm mid-hover via kill switch | Immediate motor stop | ☐ |
| 4.10 | Simulate heartbeat loss (unplug telemetry) | Watchdog trips within 2 s, motion halts | ☐ |
| 4.11 | Drain tank to below 10% | Refill trigger fires, RTB commanded | ☐ |
| 4.12 | Battery to RTL threshold (bench, or forced state) | RTL commanded, not LAND | ☐ |
| 4.13 | Battery to LAND threshold | LAND commanded — verifies the escalation ordering | ☐ |

> [!NOTE]
> Steps 4.7, 4.8, 4.10 and 4.13 are regression checks for defects found during
> Phase 9. Each one previously behaved incorrectly: the abort endpoint reported
> success with nothing wired, and the battery monitor could not escalate to LAND
> through the percentage path. Do not skip them.

---

## 5. Sign-off

Free flight is authorised only when three engineers who did **not** write the
code being signed off have each verified §§1–4 independently.

| # | Name | Role | Date | Signature | Notes / exceptions |
|---|---|---|---|---|---|
| 1 | | | | | |
| 2 | | | | | |
| 3 | | | | | |

**Recorded at sign-off:**

- Companion computer git SHA: `________________`
- ArduPilot firmware version: `________________`
- Test run: `____ passed, ____ skipped, ____% coverage`
- SITL tests executed (not skipped): ☐ yes  ☐ no — *if no, sign-off is void*
- Calibration log reference: `________________`

Any unchecked box above voids this sign-off. Re-run the whole checklist after any
change to `safety/`, `spray_controller/`, or the flight-controller parameters.
