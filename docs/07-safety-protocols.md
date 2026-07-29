# Safety Protocols — Iraq Spray Drone #01

**READ THIS BEFORE ANY FLIGHT TEST. NO EXCEPTIONS.**

---

## Emergency Procedures

### Immediate Actions (memorize these)

| Situation | Action |
|-----------|--------|
| Drone drifts unexpectedly | Switch RC to STABILIZE immediately |
| Spray pump won't stop | Press EMERGENCY ABORT on ground station, then flip RC CH7 kill switch |
| GPS lost in flight | Drone RTLs automatically — clear the area |
| Battery warning alert | Land immediately, do not continue mission |
| Loss of RC signal | Drone RTLs automatically (FS_THR_ENABLE=1) |
| Companion computer crash | FC continues autonomously; abort via RC |
| Fire / smoke | Switch to STABILIZE, bring drone down immediately, extinguish with CO₂ |

### Emergency Spray Abort

1. Ground station: click **EMERGENCY SPRAY ABORT** button
2. RC: flip CH7 (mapped to spray enable) to OFF
3. If pump still running: disconnect pump PWM cable from FC AUX

---

## Pre-Flight Checklist

### Day Before
- [ ] Charge all batteries to storage voltage (3.8 V/cell) then to full before flight
- [ ] Check Iraq NOTAM for temporary restrictions
- [ ] Verify `iraq_nofly_zones.geojson` is current — contact ICAA if needed
- [ ] Review weather forecast: wind < 8 m/s, no rain, visibility > 1 km

### Day Of (1 Hour Before)
- [ ] Inspect airframe: cracks in carbon fiber arms, loose bolts, prop condition
- [ ] Check all 8 motor mounts are tight (4 Nm torque)
- [ ] Verify all 8 propellers are secure and undamaged
- [ ] Check spray system: nozzle condition, hose connections, tank seal
- [ ] Fill tank with clean water (initial test) or approved pesticide
- [ ] Inspect wiring harness for chafing or loose connectors

### Power On Sequence
1. Place drone in open area, minimum 20 m from people
2. Power on RC controller
3. Power on ground station tablet
4. Connect main battery (12S LiPo) — ensure correct polarity
5. Wait for Jetson companion to boot (~30 seconds)
6. Verify green LED on MAVLink bridge
7. Check ground station: GPS fix = RTK Fixed, sats ≥ 10
8. Run pre-arm checks via ground station API `/health`

### Pre-Arm Checks (software enforced, verify manually too)
- [ ] Battery ≥ 30% (≥ 43.2 V pack, all cells ≥ 3.6 V)
- [ ] GPS: RTK Float or Fixed, ≥ 10 satellites, HDOP < 1.5
- [ ] Tank level ≥ 1 L
- [ ] All watchdog modules: HEALTHY
- [ ] Geofence loaded: `zone_count` > 0
- [ ] ArduPilot pre-arm: green status in Mission Planner

### First Hover Test (NEW DRONE ONLY)
1. Arm in STABILIZE mode
2. Throttle up slowly to 30% hover
3. Check all motors spinning correctly
4. Land immediately
5. Check motor temperatures (should not exceed 60°C)
6. Verify no vibration issues in logs

---

## Operating Rules

### Environmental Limits
| Parameter | Limit |
|-----------|-------|
| Wind speed | ≤ 8 m/s |
| Temperature | ≤ 50°C (fan cooling required above 40°C) |
| Visibility | ≥ 500 m |
| Max altitude | 120 m AGL (Iraq civilian limit) |
| Spray altitude | 2–5 m AGL |
| Min distance from people | 30 m |
| Min distance from roads | 50 m |
| Min distance from power lines | 100 m |

### Personnel Requirements
- Minimum 2 people on site: 1 pilot (RC), 1 observer
- Both must have read this document
- Pilot must have line of sight to drone at all times
- Observer watches for people/animals entering the spray area

### Spray Chemical Safety
- Use only approved pesticides registered in Iraq
- Wear PPE: nitrile gloves, safety glasses, face mask
- Keep antidote information on site for the specific chemical
- Do not spray within 50 m of water bodies
- Record chemical name, dilution, and volume in flight log

---

## Post-Flight

- [ ] Land in STABILIZE, disarm
- [ ] Disconnect battery before approaching drone
- [ ] Check motor temperatures
- [ ] Flush spray system with clean water after each chemical use
- [ ] Download and archive flight logs from `/app/logs/`
- [ ] Note any anomalies in the mission log database

---

## Incident Reporting

Any crash, near-miss, or safety system activation MUST be reported to:
1. The team lead (immediately)
2. The ICAA (within 24 hours if damage or injury occurred)
3. Log the incident in the PostgreSQL `safety_events` table

**Contact: Iraq Civil Aviation Authority (ICAA) — Baghdad**

---

## Emergency Procedures — Detailed

The memorised actions at the top of this document are the first five seconds.
These are what follows, per failure mode. Print this section and keep it at the
ground station.

### E1. Spray will not stop

The pump is a chemical hazard on the ground and a weight-shift hazard in the air.

1. Press the **physical kill switch** — it cuts pump power independently of the
   companion computer and the flight controller.
2. If the pump still runs: **RTL** and land. A running pump empties in minutes;
   a crash does not.
3. If `POST /spray/abort` returned **503**, no pump driver was wired to the API —
   the abort never reached hardware. Use the kill switch and treat the API path as
   inoperative until re-wired (see `09-field-test-checklist.md` step 4.7).
4. After landing: disconnect the battery **before** approaching, then flush the
   system with clean water.

**Never** approach a drone with a running pump to reach the switch by hand.

### E2. Telemetry link lost

1. The FC failsafe (`FS_THR_ENABLE=1`) triggers RTL on RC loss — wait 5 s for it.
2. The companion `watchdog.py` halts actuation within 2 s of heartbeat loss.
3. If the aircraft does neither, it is flying its uploaded mission with no
   supervision: clear the area downrange along the remaining track and prepare
   for a fence-triggered RTL at the boundary.
4. Do not power-cycle the ground station — that removes your only telemetry.

### E3. Geofence breach

1. `FENCE_ACTION=1` commands RTL automatically.
2. If the aircraft continues, switch to **LAND** immediately, regardless of what
   is beneath it. Ground damage is preferable to leaving controlled airspace
   limits.
3. Report to the ICAA within 24 hours — a breach is reportable even without
   damage.

### E4. Battery critical

1. `BATT_FS_CRT_ACT=1` lands the aircraft where it is.
2. Do not attempt to bring it home on a critical battery. A 12S pack that sags
   under hover load will not survive a 500 m transit.
3. If the companion commanded RTL but not LAND after the threshold was crossed,
   record it: this was a defect in `battery_monitor.py` fixed in Phase 9, and a
   recurrence means the fix regressed (checklist step 4.13).

### E5. Blocked nozzle / pump running dry

`flow_monitor.py` raises `PumpBlocked` and calls `emergency_stop()` after
`no_flow_timeout_s` with the pump commanded on and no flow.

1. Confirm the pump stopped. If not, see E1.
2. Land normally, then clear the nozzle on the ground with water.
3. Running a diaphragm pump dry damages it — log the duration for maintenance.

### E6. Loss of AGL (rangefinder failure)

The 5 m spray interlock depends on AGL. Without it:

1. Spray is no longer safely gated — **abort the spray run**.
2. Return and land. Do not continue on barometric altitude: the barometer is
   MSL-referenced and will read metres high over a crop canopy.

### E7. Uncommanded motion / fly-away

1. Switch to **LAND**, then kill throttle if the aircraft does not respond.
2. Alert anyone downrange by voice, not radio — assume the radio path is the
   failure.
3. Note the last known position and heading; the on-board logs
   (`telemetry/log_recorder.py`, 20 Hz binary) survive a crash and are the
   primary evidence.

---

## Post-Incident Preservation

Before touching anything:

1. **Photograph** the wreckage in place, including the tank and plumbing.
2. **Do not** power-cycle the companion computer — the log files are flushed
   every 1000 records and the tail may be unwritten.
3. Copy `/app/logs/flight_*.bin` and `flight_*.csv` off the device, plus the FC
   `.bin` dataflash log.
4. Record the git SHA of the running software and the loaded parameter file.
5. Only then begin recovery.
