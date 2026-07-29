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
