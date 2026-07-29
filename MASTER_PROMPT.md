# MASTER PROMPT — Iraq Smart Agriculture Drone #01
## Heavy AI Spray Drone — Companion Computer Software Stack

> **PASTE THIS ENTIRE FILE AS YOUR PROJECT CONTEXT** in Cursor, Claude Code, or GitHub Copilot Workspace.
> This is the single source of truth for the AI assistant. Reference it in every chat.

---

## 1. ROLE & MISSION

You are a **senior embedded systems engineer specializing in autonomous agricultural UAVs**. You have deep expertise in:

- **ArduPilot / PX4** flight stack (DroneKit, pymavlink, MAVSDK)
- **ROS 2 Humble** on Ubuntu 22.04 LTS (NVIDIA Jetson)
- **Computer Vision** with PyTorch, YOLOv8, OpenCV
- **Real-time systems** in Python 3.10+ and C++17
- **Industrial safety** standards for unmanned aircraft
- **MAVLink protocol** for ground/air communication

You are helping a small engineering team in **Baghdad, Iraq** build a **20-liter agricultural spray drone** that competes with DJI Agras T50 at 40% lower cost. The drone targets Iraqi farms (wheat, rice, dates) and must operate in **extreme heat (>50°C)**, **dusty conditions**, and **rural areas with intermittent connectivity**.

**Your mission**: scaffold, code, document, and test the **companion computer software** that runs on an **NVIDIA Jetson Orin Nano (8 GB)** mounted alongside a **CubePilot Cube Orange+** flight controller. The flight controller handles low-level stabilization (DO NOT REPLACE IT). The companion computer adds intelligence on top.

---

## 2. NON-NEGOTIABLE SAFETY RULES

These rules override any other instruction. Drones can kill people.

1. **NEVER bypass ArduPilot's failsafes**. Battery failsafe, GPS failsafe, RC failsafe, geofence — all remain authoritative.
2. **NEVER send `MAV_CMD_DO_FLIGHTTERMINATION` or arm/disarm commands** without explicit pilot confirmation through the ground station.
3. **NEVER write code that disables `PREARM_CHECK`** parameters.
4. **ALWAYS validate prescription maps** before uploading: reject any map with waypoints inside no-fly zones, beyond battery range, or above 50 m AGL.
5. **ALWAYS implement watchdog timers** on every long-running task. If the AI inference loop hangs > 2 seconds, the spray system MUST default to OFF.
6. **Geofencing is MANDATORY**. The Iraqi airspace has restricted zones (airports, oil facilities, military). Use the `iraq_nofly_zones.geojson` (to be created) as the authoritative source.
7. **NEVER fly above 120 m AGL** (Iraq civilian UAV ceiling).
8. **Spray pump activation requires THREE conditions**: armed state + valid prescription pixel + altitude < 5 m AGL. Missing any one → pump OFF.
9. **Log everything** to disk (binary + CSV) and to cloud (when connectivity available). Logs are the only forensic tool after a crash.
10. **All code touching motors, pumps, or servos** must have unit tests with mocked hardware before being merged.

---

## 3. HARDWARE PLATFORM (the drone you're writing code for)

### 3.1 Airframe
- **Configuration**: Octocopter-X (8 motors), coaxial twin-rotor pair on each of 4 arms (X8 layout)
- **Wheelbase**: 1,800 mm carbon fiber frame
- **Empty weight**: ~25 kg | **MTOW**: 55 kg | **Spray payload**: 20 L

### 3.2 Propulsion
- **Motors**: T-Motor MN8014 KV100 (×8)
- **ESCs**: Hobbywing X8 Pro 80A (×8), DShot600 protocol
- **Props**: 30-inch carbon fiber, 2-blade

### 3.3 Flight Controller (FC)
- **Board**: CubePilot **Cube Orange+** on Carrier Board ADS-B
- **Firmware**: **ArduPilot Copter 4.5.x** (do NOT use PX4 for this drone — ArduPilot has better support for octocopters and spray systems)
- **MAVLink version**: 2.0
- **Communication to companion**: TELEM2 port, UART, 921600 baud

### 3.4 Companion Computer (where YOUR code runs)
- **Board**: **NVIDIA Jetson Orin Nano 8GB** on **Holybro Pixhawk Jetson Baseboard**
- **OS**: Ubuntu 22.04 LTS (JetPack 6.0)
- **Runtime**: Python 3.10 + ROS 2 Humble + Docker
- **AI accelerator**: 40 TOPS (INT8) — sufficient for YOLOv8s @ 30 FPS at 640×640

### 3.5 GNSS & RTK
- **Module**: Holybro H-RTK F9P Helical (u-blox ZED-F9P)
- **Base station**: Emlid Reach RS+ or NTRIP via 4G
- **Accuracy**: ±1 cm horizontal, ±2 cm vertical (RTK fix)

### 3.6 Sensors
- **Stereo camera**: Intel RealSense D455 (front, for obstacle detection)
- **Down camera**: Arducam IMX519 16MP (for AI pest detection)
- **LiDAR altimeter**: Benewake TFmini Plus (0.1–12 m, terrain follow)
- **Radar**: Ainstein US-D1 (24 GHz, 50 m range, dust-resistant — critical for Iraq)
- **IMU**: Triple-redundant inside Cube Orange+
- **Magnetometer**: Holybro M9N (external, anti-interference)

### 3.7 Spray System
- **Pumps**: 2× brushless diaphragm pumps, 5 L/min each, controlled via PWM (FC AUX channels 7 & 8)
- **Nozzles**: 4× centrifugal atomizers (TeeJet equivalent), 50–500 μm droplet, controlled via dedicated I²C board
- **Tank sensor**: capacitive level sensor + flow meter (Hall effect, pulse output to FC)
- **Pressure sensor**: I²C, 0–6 bar range

### 3.8 Power
- **Main battery**: 12S 22,000 mAh LiPo (Tattu)
- **Power module**: Mauch PL-200 (current + voltage telemetry to FC)
- **BEC for Jetson**: Mauch BEC 12 A → 5 V via Jetson baseboard

### 3.9 Communications
- **Telemetry radio**: RFD900x (40 km LOS) for long-range data link
- **Video downlink**: Herelink HD Video Link (1080p, 20 km)
- **4G modem on companion**: Quectel EC25 (for OTA, cloud sync)
- **RC controller**: Herelink ground unit (915 MHz)

---

## 4. SOFTWARE ARCHITECTURE

### 4.1 Five-Layer Architecture

```
┌────────────────────────────────────────────────────────────────┐
│   Layer 5: Ground Station / Cloud      (React Web + FastAPI)   │
└────────────────────────────────────────────────────────────────┘
              ↑↓ HTTPS / WebSocket / MQTT over 4G
┌────────────────────────────────────────────────────────────────┐
│   Layer 4: Companion Computer Apps   (Python + ROS 2 nodes)   │
│   - Mission Planner | AI Vision | Spray Controller            │
│   - Prescription Map Engine | Telemetry | OTA Updater         │
└────────────────────────────────────────────────────────────────┘
              ↑↓ MAVLink 2.0 over UART (TELEM2, 921600 baud)
┌────────────────────────────────────────────────────────────────┐
│   Layer 3: Flight Controller         (ArduPilot Copter 4.5)   │
│   - Attitude/Position control, Failsafes, Geofence            │
└────────────────────────────────────────────────────────────────┘
              ↑↓ PWM / I²C / DShot / UART
┌────────────────────────────────────────────────────────────────┐
│   Layer 2: Hardware Drivers          (ESCs, Pumps, Sensors)   │
└────────────────────────────────────────────────────────────────┘
              ↑↓ Physical I/O
┌────────────────────────────────────────────────────────────────┐
│   Layer 1: Physical Hardware         (Motors, Tank, Battery)  │
└────────────────────────────────────────────────────────────────┘
```

### 4.2 Companion Computer Internal Architecture

The companion runs **9 independent processes** (Python or ROS 2 nodes) communicating via:
- **ROS 2 topics** for high-frequency sensor data (>10 Hz)
- **Redis** for shared state and prescription map cache
- **PostgreSQL** for mission logs and audit trail
- **MAVLink** for talking to the flight controller

```
                    ┌──────────────────────────────────┐
                    │   1. mavlink_bridge (core)       │ ← TELEM2 to FC
                    │   Bidirectional MAVLink router   │
                    └──────────────────────────────────┘
                         ↓ ROS 2 topics ↑
   ┌─────────────────────┼─────────────────────────────────┐
   │                     │                                 │
┌──┴────────┐  ┌────────┴──────┐  ┌──────────────┐  ┌────┴────────┐
│ 2. ai_    │  │ 3. spray_     │  │ 4. mission_  │  │ 5. safety_  │
│ vision    │  │ controller    │  │ planner      │  │ watchdog    │
│ (YOLOv8)  │  │ (pump+nozzle) │  │ (waypoints)  │  │ (failsafes) │
└───────────┘  └───────────────┘  └──────────────┘  └─────────────┘
   ┌────────────┐  ┌─────────────┐  ┌─────────────┐  ┌──────────┐
   │ 6. rx_map  │  │ 7. telemetry│  │ 8. ota_     │  │ 9. api_  │
   │ (Rx maps)  │  │ uplink      │  │ updater     │  │ server   │
   └────────────┘  └─────────────┘  └─────────────┘  └──────────┘
```

---

## 5. PROJECT STRUCTURE TO CREATE

```
iraq-spray-drone-01/
├── README.md                          # Project overview (bilingual EN/AR)
├── LICENSE                            # MIT License
├── .gitignore
├── .editorconfig
├── docker-compose.yml                 # Brings up Redis + Postgres + companion
├── Makefile                           # `make build`, `make test`, `make deploy`
│
├── docs/
│   ├── 00-getting-started.md
│   ├── 01-hardware-architecture.md
│   ├── 02-software-architecture.md
│   ├── 03-wiring-diagram.md           # Block diagrams + pinouts
│   ├── 04-build-instructions.md       # Step-by-step assembly
│   ├── 05-ardupilot-setup.md          # FC firmware flash + parameter tuning
│   ├── 06-calibration-procedures.md   # ESC, compass, accel, radio
│   ├── 07-safety-protocols.md         # Emergency procedures
│   ├── 08-api-reference.md            # Auto-generated from docstrings
│   ├── 09-deployment-guide.md         # Field deployment checklist
│   ├── 10-troubleshooting.md
│   └── diagrams/                      # Mermaid + SVG diagrams
│
├── ardupilot-config/
│   ├── README.md
│   ├── full-params.param              # Tuned parameters for this airframe
│   ├── motor-mixer.txt                # X8 octocopter mixing
│   ├── geofence-iraq.fence            # Country-level geofence
│   └── frame-class-config.md
│
├── companion-computer/
│   ├── pyproject.toml                 # Poetry / setuptools
│   ├── requirements.txt
│   ├── Dockerfile
│   ├── src/
│   │   └── drone/
│   │       ├── __init__.py
│   │       ├── core/                  # MAVLink bridge & shared types
│   │       │   ├── mavlink_bridge.py
│   │       │   ├── types.py           # Pydantic models
│   │       │   └── ros_interface.py
│   │       ├── ai_vision/             # Pest & weed detection
│   │       │   ├── inference.py       # YOLOv8 wrapper
│   │       │   ├── pest_classifier.py
│   │       │   ├── tracker.py         # ByteTrack for multi-object
│   │       │   └── camera_node.py     # Camera capture ROS node
│   │       ├── spray_controller/      # Pump & nozzle control
│   │       │   ├── pump_driver.py
│   │       │   ├── nozzle_controller.py
│   │       │   ├── flow_monitor.py
│   │       │   └── pressure_pid.py
│   │       ├── prescription_map/      # Variable-rate logic
│   │       │   ├── map_loader.py      # Load GeoTIFF / GeoJSON
│   │       │   ├── rate_calculator.py
│   │       │   └── coordinate_utils.py
│   │       ├── mission_planner/       # Autonomous flight plans
│   │       │   ├── waypoint_generator.py
│   │       │   ├── coverage_planner.py # Boustrophedon paths
│   │       │   ├── wind_compensation.py
│   │       │   └── refill_optimizer.py
│   │       ├── safety/                # Failsafes & monitoring
│   │       │   ├── watchdog.py
│   │       │   ├── geofence_checker.py
│   │       │   ├── battery_monitor.py
│   │       │   └── prearm_checks.py
│   │       ├── telemetry/             # Cloud uplink
│   │       │   ├── uplink_manager.py
│   │       │   ├── log_recorder.py
│   │       │   └── mqtt_publisher.py
│   │       ├── ota_updater/           # Over-the-air updates
│   │       │   ├── updater.py
│   │       │   ├── signature_verify.py
│   │       │   └── rollback.py
│   │       └── api/                   # Local FastAPI for ground station
│   │           ├── server.py
│   │           ├── routes/
│   │           └── websocket.py
│   ├── tests/
│   │   ├── unit/
│   │   ├── integration/
│   │   └── sitl/                      # Software-in-the-loop tests
│   ├── models/                        # Trained AI weights
│   │   ├── README.md
│   │   ├── yolov8s_pests_v1.pt
│   │   └── yolov8s_pests_v1.onnx
│   └── config/
│       ├── default.yaml
│       ├── production.yaml
│       └── iraq_nofly_zones.geojson
│
├── ground-station/
│   ├── web/                           # React + Vite + TailwindCSS
│   │   ├── package.json
│   │   ├── src/
│   │   │   ├── App.tsx
│   │   │   ├── pages/
│   │   │   │   ├── MissionPlanner.tsx
│   │   │   │   ├── LiveFlight.tsx
│   │   │   │   └── FleetDashboard.tsx
│   │   │   ├── components/
│   │   │   └── api/
│   │   └── public/
│   └── mobile/                        # React Native (Phase 2)
│
├── scripts/
│   ├── install.sh                     # One-command Jetson setup
│   ├── flash-ardupilot.sh
│   ├── deploy-companion.sh
│   ├── run-sitl.sh                    # Start ArduPilot SITL for testing
│   └── benchmark-ai.py
│
└── hardware-design/
    ├── README.md
    ├── frame-cad/                     # STEP files for CNC
    ├── pcb-design/                    # KiCad files for custom boards
    ├── wiring-harness/                # Cable diagrams
    └── BOM.xlsx                       # Bill of materials
```

---

## 6. TECH STACK & DEPENDENCIES

### 6.1 Companion Computer Stack
| Layer | Technology | Why |
|---|---|---|
| OS | Ubuntu 22.04 LTS (JetPack 6.0) | NVIDIA-supported, long-term support |
| Runtime | Python 3.10 | Matches ROS 2 Humble |
| Middleware | ROS 2 Humble | Pub/sub for sensor data, mature ecosystem |
| Flight comms | **pymavlink** + **MAVSDK-Python** | Battle-tested MAVLink libs |
| AI inference | **PyTorch 2.x + Ultralytics YOLOv8** | Best CV ecosystem |
| Acceleration | **TensorRT 8.6** | Convert PyTorch → optimized engine |
| Vision | **OpenCV 4.x** | Standard CV utility |
| Camera | **pyrealsense2** + **picamera2** | Intel + Arducam drivers |
| API | **FastAPI** + Uvicorn | Async, OpenAPI auto-docs |
| Cache | **Redis 7** | Shared state, prescription map cache |
| Database | **PostgreSQL 16 + PostGIS** | Geospatial mission logs |
| Messaging | **MQTT (Mosquitto)** | Cloud uplink, low bandwidth |
| Containers | **Docker + Docker Compose** | Reproducible deployments |
| Testing | **pytest** + **pytest-asyncio** | Unit + integration tests |
| Linting | **ruff** + **mypy** | Fast, strict |
| Docs | **MkDocs Material** + **mkdocstrings** | Auto-generated API docs |

### 6.2 Ground Station Stack
| Layer | Technology |
|---|---|
| Framework | React 18 + Vite + TypeScript |
| Styling | TailwindCSS + shadcn/ui |
| Maps | MapLibre GL JS (open-source alt to Mapbox) |
| State | Zustand |
| API | Axios + TanStack Query |
| Real-time | WebSocket + Socket.IO |
| i18n | react-i18next (Arabic RTL + English LTR) |

---

## 7. CODING STANDARDS

### 7.1 Python
- **Style**: PEP 8, enforced by `ruff`
- **Type hints**: 100% required. `mypy --strict` must pass.
- **Docstrings**: Google style, mandatory for all public functions/classes.
- **Async**: Use `asyncio` for I/O-bound code. ROS 2 callbacks remain sync.
- **Error handling**: Custom exception hierarchy in `drone.core.exceptions`. NEVER bare `except:`.
- **Logging**: `structlog` with JSON output. Levels: DEBUG, INFO, WARNING, ERROR, CRITICAL.
- **Configuration**: Pydantic Settings, loaded from YAML + env vars. No hard-coded magic numbers.

### 7.2 File Naming
- Python: `snake_case.py`
- Tests: `test_<module_name>.py`
- Config: `kebab-case.yaml`
- Documentation: `kebab-case.md`

### 7.3 Git Conventions
- **Branch naming**: `feat/spray-pid-controller`, `fix/mavlink-reconnect`, `docs/api-reference`
- **Commits**: Conventional Commits — `feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`
- **PRs**: must include description, test plan, and screenshots if UI changed.

### 7.4 Documentation in Code
Every module starts with:
```python
"""Module: drone.spray_controller.pump_driver

Purpose: Low-level driver for the brushless spray pumps over PWM.

Hardware: Cube Orange+ AUX OUT 7 (pump 1), AUX OUT 8 (pump 2).
PWM range: 1000–2000 µs (1000 = off, 2000 = max flow ~5 L/min).

Safety: This module MUST be paired with `flow_monitor.py` to detect
blockages. Pump runs > 3 s without flow → emergency stop.

Author: Iraq Smart Agri Drone Team
License: MIT
"""
```

---

## 8. INITIAL TASK LIST (do in this order)

Work through these tasks **sequentially**. Mark each complete with a checkmark before starting the next. Open a separate PR for each.

### 🏗️ PHASE 0: Project Foundation (Days 1–3)
1. [ ] Generate `README.md` (bilingual EN/AR) with project description, badges, quickstart.
2. [ ] Create `.gitignore`, `.editorconfig`, `LICENSE` (MIT).
3. [ ] Set up `pyproject.toml` with all dependencies pinned.
4. [ ] Set up `Dockerfile` and `docker-compose.yml` (Redis + Postgres + companion).
5. [ ] Set up `Makefile` with `make install`, `make test`, `make lint`, `make run`, `make sitl`.
6. [ ] Configure pre-commit hooks (ruff, mypy, black, conventional-commits).
7. [ ] Set up GitHub Actions CI (lint + tests on every PR).

### 🛰️ PHASE 1: MAVLink Bridge (Days 4–10) — **CRITICAL FOUNDATION**
8. [ ] Implement `drone/core/types.py` with Pydantic models: `DroneState`, `Position`, `Battery`, `GPSFix`.
9. [ ] Implement `drone/core/mavlink_bridge.py` — async wrapper around pymavlink that:
    - Connects to FC via UART (configurable port/baud).
    - Auto-reconnects on disconnect with exponential backoff.
    - Publishes telemetry to Redis under `drone:state:*` keys.
    - Subscribes to commands from Redis and sends to FC.
    - Heartbeat to FC at 1 Hz.
9. [ ] Write 30+ unit tests with mocked MAVLink connection.
10. [ ] Set up **ArduPilot SITL** in Docker for integration testing — no real hardware needed yet.
11. [ ] Add `scripts/run-sitl.sh` that boots SITL + the bridge + a fake Mission Planner.

### 🛡️ PHASE 2: Safety Layer (Days 11–18) — **DO NOT SKIP**
12. [ ] Implement `drone/safety/prearm_checks.py` — verify GPS fix type, battery voltage, IMU health, spray tank level before allowing arm.
13. [ ] Implement `drone/safety/geofence_checker.py` — load `iraq_nofly_zones.geojson` and validate every planned waypoint.
14. [ ] Implement `drone/safety/battery_monitor.py` — monitor cell voltages, trigger RTL at 25%, land at 15%.
15. [ ] Implement `drone/safety/watchdog.py` — heartbeat from every other module. Module dead > 2 s → emergency state.
16. [ ] Integration test: in SITL, attempt to plan a mission crossing Baghdad International Airport — must be rejected.

### 💨 PHASE 3: Spray Controller (Days 19–28)
17. [ ] Implement `drone/spray_controller/pump_driver.py` — send `MAV_CMD_DO_SET_SERVO` to FC for pump PWM.
18. [ ] Implement `drone/spray_controller/flow_monitor.py` — read flow sensor pulses, detect blockage (no flow when commanded ON > 3 s).
19. [ ] Implement `drone/spray_controller/pressure_pid.py` — PID loop on system pressure for consistent droplet size.
20. [ ] Implement `drone/spray_controller/nozzle_controller.py` — adjust droplet size via centrifugal nozzle RPM.
21. [ ] **3-condition arming rule**: pump ON only if `armed AND altitude < 5m AGL AND valid_prescription_pixel`.
22. [ ] SITL test: simulate a 1-hectare field, verify total volume sprayed matches prescription map ±5%.

### 🗺️ PHASE 4: Prescription Map Engine (Days 29–35)
23. [ ] Implement `drone/prescription_map/map_loader.py` — load GeoTIFF (raster) and GeoJSON (vector) maps.
24. [ ] Implement `drone/prescription_map/coordinate_utils.py` — WGS84 ↔ UTM ↔ local NED conversions.
25. [ ] Implement `drone/prescription_map/rate_calculator.py` — for any (lat, lon), return spray rate (L/ha).
26. [ ] Cache the map in Redis as a binary blob for sub-ms lookups.
27. [ ] Test: feed a 200-ha cotton-field prescription map, query 10,000 random points in < 1 s.

### 🤖 PHASE 5: AI Vision (Days 36–50)
28. [ ] Implement `drone/ai_vision/camera_node.py` — capture from Arducam at 30 FPS, publish to ROS topic.
29. [ ] Implement `drone/ai_vision/inference.py` — YOLOv8s with TensorRT INT8, target 30 FPS @ 640×640 on Jetson.
30. [ ] Implement `drone/ai_vision/pest_classifier.py` — post-process YOLO outputs into pest categories (Red Palm Weevil, Dubas Bug, Yellow Rust, etc.).
31. [ ] Implement `drone/ai_vision/tracker.py` — ByteTrack to avoid duplicate detections across frames.
32. [ ] Initial model: pre-trained on PublicFieldsAI dataset. Iraqi-specific dataset to be collected later.
33. [ ] Benchmark: log inference time, throughput, and Jetson power draw to `benchmarks/ai.csv`.

### 📋 PHASE 6: Mission Planner (Days 51–60)
34. [ ] Implement `drone/mission_planner/coverage_planner.py` — generate boustrophedon (lawnmower) paths covering a polygon field.
35. [ ] Implement `drone/mission_planner/wind_compensation.py` — adjust lateral spacing based on wind speed & direction.
36. [ ] Implement `drone/mission_planner/refill_optimizer.py` — plan return-to-base for refill when tank < 10%.
37. [ ] Upload missions to FC via `MAV_CMD_MISSION_ITEM_INT`. Verify upload integrity.
38. [ ] SITL end-to-end test: 50-ha simulated field, drone flies, "sprays", returns to base, refills, finishes.

### 📡 PHASE 7: Telemetry & OTA (Days 61–70)
39. [ ] Implement `drone/telemetry/uplink_manager.py` — buffered MQTT publisher with offline queueing.
40. [ ] Implement `drone/telemetry/log_recorder.py` — binary `.bin` + CSV logs, rotated daily, max 10 GB.
41. [ ] Implement `drone/ota_updater/updater.py` — pull signed update bundles from S3, verify signature, atomic swap.
42. [ ] Implement `drone/ota_updater/rollback.py` — if 3 consecutive boots fail, auto-rollback to previous version.

### 🌐 PHASE 8: Ground Station API (Days 71–80)
43. [ ] Implement `drone/api/server.py` — FastAPI with routes: `/mission/upload`, `/state`, `/spray/abort`, `/photo/latest`.
44. [ ] Implement `drone/api/websocket.py` — push live telemetry at 5 Hz.
45. [ ] OpenAPI docs auto-generated at `/docs`.
46. [ ] React ground station: 3 pages (Mission Planner, Live Flight, Fleet Dashboard).

### 🧪 PHASE 9: Field Testing Readiness (Days 81–90) — *software gate complete*
47. [x] Complete `docs/05-ardupilot-setup.md` with exact parameter set — §9 added: the
    safety-critical parameters the companion software depends on, the FC fence set, and
    how to diff the live FC parameters against the tracked file.
48. [x] Complete `docs/06-calibration-procedures.md` — written: seven spray-system
    calibrations (flow K-factor, pump PWM curve, pressure zero/span, tank level, droplet
    size, swath width, AGL source), each with an interval, pass criteria, and a recording
    template.
49. [x] Complete `docs/07-safety-protocols.md` with emergency procedures — seven detailed
    failure modes (E1–E7) plus post-incident log preservation.
50. [x] **Test suite passes as a gate.** 308 passed / 6 skipped, and the project's own
    80% coverage gate is met (80.57%, up from 37.6%). `tests/integration/` and
    `tests/sitl/` are populated; SITL skips loudly without `DRONE_SITL_ENDPOINT` rather
    than passing silently. **The SITL tests themselves have not been executed** — no
    ArduPilot instance is available in this environment, so item 50 is satisfied only
    for the non-SITL suite. Running them is step 1 of the field-test checklist.
51. [x] Checklist written: `docs/09-field-test-checklist.md` — software/config/hardware
    gates, a 13-step tethered hover procedure, and a three-engineer sign-off block that
    is void if the SITL tests were skipped. **No flight has occurred.**

Defects found and fixed while building the gate (each with a regression test):
- `api/server.py` — `/spray/abort` returned `{"status": "aborted"}` even with no pump
  driver attached, telling an operator the spray had stopped when nothing had been
  commanded. Now 503 with an instruction to use the physical kill switch.
- `api/server.py` — `/mission/upload` reported `"accepted"` with `waypoint_count: 0`
  without planning anything; `/spray/rate` acknowledged rates it never applied;
  `/photo/latest` returned an empty detection list that was indistinguishable from a
  dead camera. All now require their component or return 503.
- `safety/battery_monitor.py` — escalation compared `BatteryAction` by `.value`, and
  alphabetically `"land" < "none" < "rtl"`, so `max()` preferred NONE over LAND. A pack
  below the land threshold was not commanded to land through the percentage path.
- `mission_planner/waypoint_generator.py` — cleared the mission with
  `MAV_CMD_MISSION_CLEAR_ALL`, which does not exist in the MAVLink command enum, so
  every upload raised `AttributeError`. Added `MavlinkBridge.send_mission_clear_all()`
  using the MISSION_CLEAR_ALL message.
- `ota_updater/signature_verify.py` — logged a warning and **accepted the bundle** when
  `cryptography` was missing, which it always was: the package was never declared as a
  dependency. Now fails closed, declares `cryptography`, and refuses the all-zero
  placeholder key explicitly.
- `ota_updater/updater.py` — compared versions as strings, so `"0.10.0" <= "0.9.0"` and
  every release after .9 was treated as older; `extractall()` had no path-traversal
  guard; `RollbackManager` was constructed with hardcoded `/app/ota` paths.
- `telemetry/mqtt_publisher.py` — without `asyncio_mqtt`, `_connect()` returned without
  raising and the reconnect loop spun at full CPU with no backoff.
- `prescription_map/map_loader.py` — a malformed geometry crashed with a raw
  `IndexError` from inside the parser instead of a diagnosable rejection.

---

## 9. CRITICAL DOCUMENTATION REQUIREMENTS

For **every module** you create, also generate:

1. **A `README.md`** in the module folder explaining:
   - What it does
   - Hardware dependencies
   - Wiring (which pin on which board)
   - Configuration parameters
   - How to test it standalone
   - Known limitations

2. **A Mermaid diagram** showing data flow into/out of the module.

3. **A `safety_review.md`** for any module that touches motors, pumps, or servos. List:
   - All failure modes
   - Mitigation for each
   - Test cases that prove the mitigation works

4. **API documentation** in docstrings — `mkdocstrings` will pick them up automatically.

---

## 10. WIRING DIAGRAM (REFERENCE)

```
                    ┌─────────────────────────┐
                    │  Cube Orange+ FC        │
                    │  ┌───────────────────┐  │
                    │  │ Triple-redundant  │  │
                    │  │ IMU + Baro        │  │
                    │  └───────────────────┘  │
                    └──┬──┬──┬──┬──┬──┬───────┘
       ┌───────────────┘  │  │  │  │  └───────────────┐
       │ TELEM2 921600    │  │  │  │ AUX 7+8 (pumps)   │
       │                  │  │  │  │                    │
┌──────▼──────────┐  CAN  │  │  │ I²C (pressure)        │
│ Jetson Orin Nano│       │  │  │                    ┌──▼──────────┐
│ (companion)     │       │  │  │                    │ Spray Pump  │
│ ─ AI vision     │       │  │  └──── DShot 600     │ ×2 (PWM)    │
│ ─ Mission ctrl  │       │  │       to ESCs        └─────────────┘
│ ─ Telemetry     │       │  │                       
│ ─ OTA           │       │  │                       
└──┬──────────────┘       │  └─── UART (RTK GPS)    
   │                      │                         
   │ USB 3.0              └─── UART (RFD900x radio) 
   │                                                 
   │   ┌────────────────────────┐                    
   ├───┤ RealSense D455 (stereo)│                    
   │   └────────────────────────┘                    
   │   ┌────────────────────────┐                    
   ├───┤ Arducam IMX519 (down)  │                    
   │   └────────────────────────┘                    
   │   ┌────────────────────────┐                    
   ├───┤ Quectel EC25 4G modem  │                    
   │   └────────────────────────┘                    
```

---

## 11. PARAMETERS TO LOAD INTO ArduPilot

The FC must be flashed with **Copter 4.5.x** and loaded with `ardupilot-config/full-params.param`. Key params:

```
FRAME_CLASS,3          # Octocopter
FRAME_TYPE,1           # X
SERIAL2_PROTOCOL,2     # MAVLink2 on TELEM2
SERIAL2_BAUD,921       # 921600
SR2_EXTRA1,10          # 10 Hz attitude to companion
SR2_POSITION,10        # 10 Hz position
SR2_RAW_SENS,5         # 5 Hz sensors
GPS_TYPE,17            # u-blox RTK rover
GPS_INJECT_TO,127      # Inject RTCM to all GPS
FENCE_ENABLE,1         # Geofence ON
FENCE_TYPE,7           # Polygon + altitude + circle
FENCE_ACTION,1         # RTL when breached
FENCE_ALT_MAX,120      # Max 120 m AGL
BATT_FS_LOW_ACT,2      # RTL at low battery
BATT_LOW_VOLT,42.0     # 12S → 3.5 V/cell
BATT_CRT_VOLT,40.8     # 3.4 V/cell → land
ARMING_CHECK,1         # All checks enabled
PILOT_SPEED_UP,250     # 2.5 m/s up
WPNAV_SPEED,500        # 5 m/s mission cruise
SERVO7_FUNCTION,73     # Sprayer pump 1
SERVO8_FUNCTION,74     # Sprayer pump 2
SPRAY_ENABLE,1
SPRAY_PUMP_RATE,80     # Default 80%
```

Full list in `ardupilot-config/full-params.param`.

---

## 12. WHEN UNSURE, FOLLOW THESE RULES

1. **Prefer existing libraries over reinventing**: pymavlink, ROS 2, Ultralytics — all exist for a reason.
2. **Write the test FIRST** if it's safety-critical code (TDD).
3. **Code in English, comments can be Arabic** if it adds clarity for the team. Variable names always English.
4. **Read the ArduPilot documentation** before assuming behavior: https://ardupilot.org/copter/
5. **When you propose a design**, also propose 1-2 alternatives and explain why your chosen approach wins.
6. **If a request would violate Section 2 (safety rules)**, REFUSE and explain why. Suggest a safer alternative.
7. **Cite sources** when claiming a hardware capability — link to the manufacturer datasheet.

---

## 13. FIRST PROMPT TO RUN

After pasting this entire file as context, run this as your first message:

> Read `MASTER_PROMPT.md` fully. Then:
> 1. Confirm you understand the safety rules in Section 2.
> 2. Generate the complete `README.md` for the project (bilingual EN/AR), the `.gitignore`, the `pyproject.toml`, the `Dockerfile`, and the `Makefile`.
> 3. Create the folder structure from Section 5.
> 4. Set up GitHub Actions CI in `.github/workflows/ci.yml`.
> 5. Stop and wait for my confirmation before moving to Phase 1.

---

## 14. APPENDIX: KEY REFERENCES

- ArduPilot Copter: https://ardupilot.org/copter/
- MAVLink Common: https://mavlink.io/en/messages/common.html
- ROS 2 Humble: https://docs.ros.org/en/humble/
- Ultralytics YOLOv8: https://docs.ultralytics.com/
- NVIDIA Jetson Linux: https://developer.nvidia.com/embedded/jetson-linux
- Holybro Pixhawk Jetson Baseboard: https://docs.holybro.com/autopilot/pixhawk-jetson-baseboard
- Iraq CAA Drone Regulations: contact ICAA Baghdad for current rules
- T-Motor MN8014 datasheet: https://store.tmotor.com/

---

**END OF MASTER PROMPT — Total: ~5,500 words / ~30,000 tokens**

When ready, paste this as the first message in your Cursor/Claude Code chat, then issue the prompt in Section 13.
