"""
Export a YOLO model to ONNX and put it in the models folder.

Needs ultralytics (your old yolo_env already has it). From C:\\Projects\\SmartNav:

    C:\\path\\to\\yolo_env\\Scripts\\activate
    python tools\\export_yolo.py yolov8s

This downloads yolov8s.pt (~22 MB) the first time, then writes models\\yolov8s.onnx.
Works for any detection model name: yolov8n, yolov8s, yolo11n, yolo11s ...
"""

import shutil
import sys
from pathlib import Path

from ultralytics import YOLO

name = sys.argv[1] if len(sys.argv) > 1 else "yolov8s"
models_dir = Path(__file__).resolve().parent.parent / "models"
models_dir.mkdir(exist_ok=True)

model = YOLO(f"{name}.pt")
onnx_path = Path(model.export(format="onnx", imgsz=640, simplify=True, dynamic=False))
target = models_dir / f"{name}.onnx"
shutil.move(str(onnx_path), target)
print(f"\nDone -> {target}")
print(f'To use it: set SMARTNAV_YOLO={name}.onnx before start_server.bat,')
print(f'or change YOLO_MODEL in server\\config.py')
