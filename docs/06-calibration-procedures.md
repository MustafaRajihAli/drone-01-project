# Calibration Procedures — Iraq Spray Drone #01

MASTER_PROMPT Phase 9, item 48.

`05-ardupilot-setup.md` §4 covers the flight-controller calibrations you perform
once during build (accelerometer, compass, radio, ESC, RTK). This document covers
the **spray-system** calibrations, which drift with use and must be repeated on a
schedule — a flow meter that reads 10% high applies 10% less chemical than the
prescription map ordered, and nothing in the software can detect that on its own.

> [!IMPORTANT]
> Every procedure here ends in a **recorded number**. A calibration whose result
> was not written down did not happen: the next person has no way to tell drift
> from a bad sensor. Log all results in `logs/calibration/<serial>-<date>.md`.

---

## Schedule

| Procedure | Interval | Also after |
|---|---|---|
| [Flow meter](#1-flow-meter-k-factor) | Every 50 flight hours | Pump, meter, or plumbing change |
| [Pump PWM → flow curve](#2-pump-pwm--flow-curve) | Every 50 flight hours | Nozzle change, pump replacement |
| [Pressure sensor zero](#3-pressure-sensor-zero-and-span) | Every 25 flight hours | Any pressure-line work |
| [Tank level sensor](#4-tank-level-sensor) | Every 100 flight hours | Tank removal |
| [Nozzle droplet size](#5-nozzle-droplet-size-verification) | Every 100 flight hours | Nozzle change, new chemical |
| [Spray swath width](#6-spray-swath-width) | Per crop/nozzle combination | Altitude profile change |
| [AGL altitude source](#7-agl-altitude-source) | Before each field campaign | New field, new terrain |

Safety precondition for **all** procedures: props removed, or motors physically
disconnected. Use clean water only — never calibrate with chemical loaded.

---

## 1. Flow meter K-factor

The K-factor converts flow-sensor pulses into litres. `spray_controller/flow_monitor.py`
uses it for both volume totalling and blockage detection.

1. Fill the tank with a **measured** 10.0 L of clean water.
2. Props off. Power the companion computer and FC; do not arm.
3. Run the pump at 50% until the tank is empty:
   ```bash
   python -m drone.spray_controller.pump_driver --rate 50 --bench-test
   ```
4. Read the pulse count from the log line `flow_calibration_pulses=N`.
5. K-factor = `N / 10.0` pulses per litre.
6. Repeat three times. The three results must agree within **±3%**; if they do
   not, the meter is failing — replace it before flight.
7. Record the mean in `config/spray.yaml` as `flow_k_factor` and in the
   calibration log.

**Pass criteria:** three runs within ±3%, mean within ±5% of the meter's
datasheet figure.

---

## 2. Pump PWM → flow curve

`pump_driver.py` maps a requested rate percentage to a servo PWM value. The
mapping is linear by default, and real pumps are not.

1. For PWM 1100, 1200, 1300, 1400, 1500, 1600, 1700, 1800, 1900:
   - Run for 60 s into a graduated container.
   - Record litres collected → L/min.
2. Plot L/min against PWM. Note the **deadband** (the PWM below which no flow
   occurs) and the **saturation point** (where more PWM adds no flow).
3. Record both in `config/spray.yaml` (`pump_pwm_min`, `pump_pwm_max`).

**Pass criteria:** flow is monotonic with PWM, deadband under 1200, and the
curve's deviation from linear is under 15% across the working range. A
non-monotonic curve means a failing pump or a partial blockage.

---

## 3. Pressure sensor zero and span

1. **Zero:** empty system, pump off, all lines open. The reading must be within
   ±0.05 bar of zero. Record the offset.
2. **Span:** run the pump to the nominal working pressure with a calibrated
   reference gauge on the manifold. Record both readings at 1.0, 2.0, 3.0, and
   4.0 bar.

**Pass criteria:** offset ≤ 0.05 bar; span error ≤ 5% of reading at every point.
A drifting zero is the earliest warning of a clogged pressure port.

---

## 4. Tank level sensor

1. Empty tank → record raw reading (this is 0%).
2. Add water in 2 L steps to full, recording the raw reading at each step.
3. Fit the curve and store the breakpoints in `config/spray.yaml`.

**Pass criteria:** monotonic, and the reading at the **refill trigger level**
(default 10%, see `mission_planner/refill_optimizer.py`) is accurate to ±0.5 L.
Accuracy at the low end matters far more than at the top: that is the reading the
return-to-base decision is made on.

---

## 5. Nozzle droplet size verification

Droplet size governs drift. `nozzle_controller.py` sets a target in microns; this
procedure confirms the nozzle delivers it.

1. Set the nozzle to each of its configured droplet settings.
2. Spray onto water-sensitive paper at the working pressure from §3.
3. Photograph the paper and measure the stain distribution (a phone macro shot
   and ImageJ are sufficient for a field check).

**Pass criteria:** volume median diameter within ±25% of the commanded value, and
under 10% of volume in droplets below 100 µm (the fraction that drifts).

---

## 6. Spray swath width

The planner's `swath_width_m` must match physical reality, or passes overlap
(double dose) or leave gaps (untreated strips).

1. Lay water-sensitive paper in a line perpendicular to the flight path, at 0.5 m
   spacing out to 6 m each side of centre.
2. Fly a single pass at the operational altitude and speed, spraying water.
3. Measure the deposition profile. The **effective swath** is the width where
   deposition is at least 50% of the centreline value.

Record it in `config/mission.yaml` as `swath_width_m`, and re-run
[§7](#7-agl-altitude-source) if the operating altitude changes.

**Pass criteria:** measured effective swath within ±10% of the configured value.
Wind during this test must be under 2 m/s — see
`mission_planner/wind_compensation.py` for how the planner compensates in flight,
which is not a substitute for a calibrated baseline.

---

## 7. AGL altitude source

The three-condition spray interlock in `pump_driver.can_spray()` requires AGL
below 5 m. If the AGL source is wrong, the interlock is wrong.

1. Place the drone on the ground. AGL must read 0.0 ±0.1 m.
2. Raise it to a **measured** 2.0 m (tape measure, tethered). Record the reading.
3. Repeat at 5.0 m — the interlock boundary.
4. Repeat over each surface type in the field campaign: bare soil, crop canopy,
   water. Rangefinders read canopy top, not ground; a 1 m crop makes a 5 m
   interlock trip at a true 6 m.

**Pass criteria:** error ≤ 0.2 m at 0 m and ≤ 0.3 m at 5 m, on every surface the
mission will cross. Note the canopy offset per crop in the field log.

---

## Recording template

```markdown
# Calibration — <airframe serial> — <YYYY-MM-DD>
Operator: <name>       Ambient: <°C>, <% RH>, wind <m/s>
Firmware: <ArduPilot version>    Companion: <git sha>

| Procedure | Result | Pass? | Notes |
|---|---|---|---|
| 1 Flow meter K-factor | ___ pulses/L (runs: ___, ___, ___) | ☐ | |
| 2 Pump PWM curve | deadband ___, saturation ___ | ☐ | |
| 3 Pressure zero/span | offset ___ bar, max span error ___% | ☐ | |
| 4 Tank level | error at 10% = ___ L | ☐ | |
| 5 Droplet size | VMD ___ µm vs ___ commanded | ☐ | |
| 6 Swath width | ___ m effective | ☐ | |
| 7 AGL source | 0 m: ___, 2 m: ___, 5 m: ___ | ☐ | |

Config values updated: ☐ config/spray.yaml  ☐ config/mission.yaml
Signature: ______________________
```

---

## Related

- [`05-ardupilot-setup.md`](./05-ardupilot-setup.md) — flight-controller calibrations
- [`07-safety-protocols.md`](./07-safety-protocols.md) — emergency procedures
- [`09-field-test-checklist.md`](./09-field-test-checklist.md) — the gate these calibrations feed
