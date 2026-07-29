# ArduPilot Setup — Iraq Spray Drone #01

## 1. Firmware

Flash **ArduPilot Copter 4.5.x** (do NOT use PX4).

```bash
# Via Mission Planner: Install Firmware → Custom Firmware → copter-4.5.x.apj
# Or via command line:
python3 -m pip install ardupilot-methodic-configurator
```

## 2. Frame Configuration

1. Mission Planner → Initial Setup → Mandatory Hardware → Frame Type
2. Select: **Octo Quad X** (FRAME_CLASS=3, FRAME_TYPE=1)
3. Reboot FC

## 3. Load Parameters

Load the full parameter set from `ardupilot-config/full-params.param`:

Mission Planner → Config → Full Parameter List → Load from File → `full-params.param`

Key parameters verified:

| Parameter | Value | Purpose |
|-----------|-------|---------|
| `FRAME_CLASS` | 3 | Octocopter |
| `FRAME_TYPE` | 1 | X layout |
| `SERIAL2_PROTOCOL` | 2 | MAVLink2 on TELEM2 |
| `SERIAL2_BAUD` | 921 | 921600 baud |
| `FENCE_ENABLE` | 1 | Geofence MANDATORY |
| `FENCE_ALT_MAX` | 120 | Iraq ceiling |
| `ARMING_CHECK` | 1 | All checks enabled |
| `SERVO7_FUNCTION` | 73 | Pump 1 |
| `SERVO8_FUNCTION` | 74 | Pump 2 |
| `SPRAY_ENABLE` | 1 | Spray system enabled |

## 4. Calibrations (in order)

### 4.1 Accelerometer
Initial Setup → Mandatory Hardware → Accel Calibration → Calibrate Accel
- Perform all 6 positions as instructed
- Reboot after

### 4.2 Compass
Initial Setup → Mandatory Hardware → Compass
- Use external compass (Holybro M9N)
- Set `COMPASS_USE=1`, `COMPASS_USE2=0` (disable internal)
- Onboard Mag Calibration: Start → rotate drone in all axes for 60 seconds

### 4.3 Radio Calibration
Initial Setup → Mandatory Hardware → Radio Calibration
- Move all sticks to extremes
- Set CH7 as spray enable switch

### 4.4 ESC Calibration
- **DShot600** — no PWM calibration needed
- Verify DShot is set: `MOT_PWM_TYPE=6` (DShot600)
- Verify all 8 motors spin and respond to throttle

### 4.5 RTK GPS
Config → Full Parameter List:
- `GPS_TYPE=17` (u-blox RTK)
- Connect base station NTRIP or Emlid Reach RS+ via Bluetooth
- Wait for RTK Fixed status (green in Mission Planner HUD)

## 5. Motor Order Verification

ArduPilot Octo-X layout — top view:

```
     Front
  1     2
8   3   3   6
  7     5
     Rear

Motor numbering (looking from above, CW/CCW):
1: Front-Left  (CCW)   5: Rear-Left  (CW)
2: Front-Right (CW)    6: Rear-Right (CCW)
3: Right-Front (CCW)   7: Left-Rear  (CW)
4: Right-Rear  (CW)    8: Left-Front (CCW)
```

Verify with: Initial Setup → Optional Hardware → Motor Test
- Test each motor individually at 5% throttle
- Confirm rotation direction matches diagram

## 6. PID Tuning (initial values, tune after hover test)

Starting PIDs for ~25 kg copter (50 kg MTOW):

| Parameter | Value |
|-----------|-------|
| `ATC_RAT_RLL_P` | 0.08 |
| `ATC_RAT_RLL_I` | 0.08 |
| `ATC_RAT_RLL_D` | 0.003 |
| `ATC_RAT_PIT_P` | 0.08 |
| `ATC_RAT_PIT_I` | 0.08 |
| `ATC_RAT_PIT_D` | 0.003 |
| `ATC_RAT_YAW_P` | 0.2 |
| `ATC_RAT_YAW_I` | 0.02 |

Use AutoTune after first stable hover: MODE → AUTOTUNE

## 7. Terrain Following

- `TERRAIN_FOLLOW=1`
- `RNGFND1_TYPE=20` (TFmini Plus)
- Connect TFmini to SERIAL4
- `RNGFND1_MIN_CM=10`, `RNGFND1_MAX_CM=1200`
- Verify: Mission Planner HUD shows terrain altitude

## 8. Pre-Flight SITL Test

Before any real flight, run the SITL test:

```bash
make sitl
# In another terminal:
drone-bridge --port udp:127.0.0.1:14550
make test-sitl
```

All SITL tests must pass before proceeding to real hardware.
