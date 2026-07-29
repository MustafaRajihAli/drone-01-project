# AI Model Weights

This directory holds trained YOLOv8 model weights for pest and disease detection.

## Files

| File | Description | Size |
|------|-------------|------|
| `yolov8s_pests_v1.pt` | PyTorch weights — YOLOv8s trained on PublicFieldsAI + Iraq field data | ~22 MB |
| `yolov8s_pests_v1.onnx` | ONNX export for cross-platform inference | ~44 MB |
| `yolov8s_pests_v1.engine` | TensorRT INT8 engine (generated on first Jetson run) | ~11 MB |

## Download

Weights are NOT stored in git (too large). Download from the release artifacts:

```bash
# From the GitHub release
wget https://github.com/YOUR_ORG/iraq-spray-drone-01/releases/download/v0.1.0/yolov8s_pests_v1.pt
wget https://github.com/YOUR_ORG/iraq-spray-drone-01/releases/download/v0.1.0/yolov8s_pests_v1.onnx

# Verify checksum
sha256sum yolov8s_pests_v1.pt
```

## Classes (7 total)

| ID | Class | Arabic | Crop | Severity |
|----|-------|--------|------|----------|
| 0 | Red Palm Weevil | سوسة النخيل الحمراء | Date palm | Critical |
| 1 | Dubas Bug | حشرة دوباس | Date palm | High |
| 2 | Yellow Rust | الصدأ الأصفر | Wheat | High |
| 3 | Stem Rust | صدأ الساق | Wheat | High |
| 4 | Rice Blast | لفحة الأرز | Rice | High |
| 5 | Aphids | حشرات المن | General | Medium |
| 6 | Whitefly | الذبابة البيضاء | General | Medium |

## TensorRT Export (Jetson only)

The `.engine` file is auto-generated on first run on the Jetson. It is NOT portable
across different Jetson models or TensorRT versions. Regenerate after any TensorRT upgrade:

```bash
# Delete cached engine and restart — auto-regenerated
rm models/yolov8s_pests_v1.engine
make run-vision
```

## Training

Initial model pre-trained on PublicFieldsAI dataset. Iraqi-specific dataset collection
is ongoing. Retrain with:

```bash
yolo train data=datasets/iraq-pests.yaml model=yolov8s.pt epochs=100 imgsz=640
```
