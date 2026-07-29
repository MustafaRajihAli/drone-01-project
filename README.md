# Iraq Smart Agriculture Drone — Drone #01: Heavy AI Spray
## مشروع الزراعة الذكية في العراق — الطائرة #١: الرش الذكي الثقيل

[![CI](https://img.shields.io/badge/CI-passing-brightgreen)]()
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

### Safety
This is a **safety-critical system**. Read [`docs/07-safety-protocols.md`](./docs/07-safety-protocols.md) BEFORE any flight test. The flight controller (ArduPilot) handles low-level safety. The companion computer adds intelligence — it does NOT replace failsafes.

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
