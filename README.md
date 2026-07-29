# Iraq Smart Agriculture Drone — Drone #01: Heavy AI Spray
## مشروع الزراعة الذكية في العراق — الطائرة #١: الرش الذكي الثقيل

[![Tests](https://img.shields.io/badge/tests-308%20passing-brightgreen)]()
[![Coverage](https://img.shields.io/badge/coverage-80%25-brightgreen)]()
[![Python](https://img.shields.io/badge/Python-3.10+-blue)]()
[![ROS](https://img.shields.io/badge/ROS-Humble-purple)]()
[![License](https://img.shields.io/badge/License-MIT-yellow)]()
[![Made in Iraq](https://img.shields.io/badge/Made%20in-Iraq-red)]()

---

## 🇬🇧 English

A locally-built 20 L agricultural spray drone competing with DJI Agras T50 at 40% lower cost. Targets Iraqi farms (wheat, rice, date palms) and operates in extreme heat, dust, and rural connectivity conditions.

### Quick Start
```bash
git clone https://github.com/YOUR_ORG/iraq-spray-drone-01.git
cd iraq-spray-drone-01
make install        # Install dependencies
make sitl           # Run ArduPilot Software-in-the-Loop test
make test           # Run all tests
```

### Architecture
- **Flight Controller**: CubePilot Cube Orange+ (ArduPilot Copter 4.5)
- **Companion Computer**: NVIDIA Jetson Orin Nano 8GB (Ubuntu 22.04 + ROS 2 Humble)
- **AI**: YOLOv8 + TensorRT for pest detection
- **Frame**: Octocopter X8, 1800 mm, carbon fiber

See [`docs/`](./docs/) for full documentation. See [`MASTER_PROMPT.md`](./MASTER_PROMPT.md) for the AI coding context.

### Status — Phase 9 (field-test readiness)

> [!WARNING]
> **No flight has taken place, and none is authorised yet.** The software gate is
> complete: 308 tests pass and the project's own 80% coverage gate is met. The
> hardware gate is not: the SITL suite has never been executed against a live
> ArduPilot instance, and the three-engineer sign-off in
> [`docs/09-field-test-checklist.md`](./docs/09-field-test-checklist.md) is unsigned.
> Tethered hover only.

| Gate | State |
|---|---|
| Unit + integration tests | ✅ 308 passed, 80.57% coverage |
| SITL tests | ⬜ written, **skipped** — needs `DRONE_SITL_ENDPOINT` and a running simulator |
| Calibration procedures | ✅ documented ([`06-`](./docs/06-calibration-procedures.md)) — ⬜ not yet performed on hardware |
| ArduPilot parameter set | ✅ documented ([`05-` §9](./docs/05-ardupilot-setup.md)) |
| Emergency procedures | ✅ documented ([`07-`](./docs/07-safety-protocols.md)) |
| Tethered hover | ⬜ not attempted |
| Three-engineer sign-off | ⬜ unsigned |

Phase 9 also found and fixed eight defects, several of which would have misled an
operator in flight — the abort endpoint reported success with nothing wired, the
battery monitor could not escalate to LAND through the percentage path, mission
upload always raised, and the OTA updater accepted unsigned bundles. Each has a
regression test; see [`MASTER_PROMPT.md`](./MASTER_PROMPT.md) Phase 9 for the list.

Known repository debt, unrelated to Phase 9: `ruff check` reports ~80 pre-existing
style findings across older modules and `ruff format` would reformat ~30 files, so
the CI lint job is red for reasons that predate this work. Worth a separate
mechanical commit.

### Safety
This is a **safety-critical system**. Read [`docs/07-safety-protocols.md`](./docs/07-safety-protocols.md) BEFORE any flight test. The flight controller (ArduPilot) handles low-level safety. The companion computer adds intelligence — it does NOT replace failsafes.

Running the suite:

```bash
cd companion-computer
PYTHONPATH=src pytest tests -v            # 308 tests, ~13 s

# With SITL (required before any flight — see docs/09-field-test-checklist.md)
sim_vehicle.py -v ArduCopter --custom-location=33.3175,44.3750,34,0 --out=udp:127.0.0.1:14550
DRONE_SITL_ENDPOINT=udp:127.0.0.1:14550 PYTHONPATH=src pytest tests/sitl -v
```

---

## 🇮🇶 العربية

طائرة زراعية ذكية بحمولة 20 لتر، مُصنّعة محلياً في العراق، منافسة لـ DJI Agras T50 بتكلفة أقل 40٪. مصمّمة للمزارع العراقية (الحنطة، الأرز، النخيل) ولتحمّل الحرارة الشديدة والغبار وضعف الاتصال في الأرياف.

### البدء السريع
```bash
git clone https://github.com/YOUR_ORG/iraq-spray-drone-01.git
cd iraq-spray-drone-01
make install        # تثبيت المكتبات
make sitl           # تجربة محاكاة كاملة بدون أجهزة
make test           # تشغيل كل الاختبارات
```

### المعمارية
- **متحكم الطيران**: CubePilot Cube Orange+ يعمل بنظام ArduPilot Copter 4.5
- **حاسوب مرافق**: NVIDIA Jetson Orin Nano 8GB (Ubuntu 22.04 + ROS 2 Humble)
- **الذكاء الاصطناعي**: YOLOv8 + TensorRT لاكتشاف الآفات
- **الهيكل**: ثماني المراوح بتصميم X8، قطر 1800 مم، ألياف كربون

التوثيق الكامل في مجلد [`docs/`](./docs/). سياق الذكاء الاصطناعي البرمجي في [`MASTER_PROMPT.md`](./MASTER_PROMPT.md).

### السلامة
هذا **نظام حساس أمنياً**. اقرأ [`docs/07-safety-protocols.md`](./docs/07-safety-protocols.md) قبل أي تجربة طيران. متحكم الطيران (ArduPilot) يدير السلامة الأساسية. الحاسوب المرافق يُضيف الذكاء فقط — لا يحلّ محل أنظمة الأمان.

---

## License

MIT License — see [`LICENSE`](./LICENSE).

## Contact

Built by the Iraq Smart Agriculture Initiative — Baghdad, 2026.
