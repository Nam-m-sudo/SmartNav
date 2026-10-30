# models/

Large AI model files go here. They are NOT stored in Git (too big).

| File | Needed from | Where it comes from |
|---|---|---|
| `yolov8s.onnx` | Part 2 (default) | `tools\export_yolo.py yolov8s` with your old yolo_env |
| `yolov8n.onnx` | Part 2 (fallback) | Your old Smart_Navigation folder |
| `depth_indoor.onnx` | Part 3 | `tools\export_depth.py indoor <hypersim .pth>` (see below) |
| `depth_outdoor.onnx` | Part 3 (outdoor) | `tools\export_depth.py outdoor <vkitti .pth>` (see below) |
| `door.onnx` | Part 7 (optional) | YOLOE-11s exported with the single class "door" (sent ready-made, 39 MB) |
| `stairs.onnx` | Part 8 step 5 (optional) | YOLOE-11s exported with the single class "stairs" (sent ready-made, 39 MB) |

## Depth models: where the .pth files come from

**Indoor** - you already have it:
`Depth-Anything-V2-main\metric_depth\checkpoints\depth_anything_v2_metric_hypersim_vits.pth`

**Outdoor** - download (about 100 MB) in your browser:
https://huggingface.co/depth-anything/Depth-Anything-V2-Metric-VKITTI-Small/resolve/main/depth_anything_v2_metric_vkitti_vits.pth?download=true

Then (PowerShell, inside C:\Projects\SmartNav, using your yolo_env python):
```
& "C:\Users\My PC\OneDrive\Documents\Smart_Navigation\yolo_env\Scripts\python.exe" tools\export_depth.py indoor "PATH\TO\depth_anything_v2_metric_hypersim_vits.pth"
& "C:\Users\My PC\OneDrive\Documents\Smart_Navigation\yolo_env\Scripts\python.exe" tools\export_depth.py outdoor "PATH\TO\depth_anything_v2_metric_vkitti_vits.pth"
```

Licence note: the Small (vits) Depth Anything V2 models and code are Apache-2.0.
(The Base/Large models are non-commercial - we do not use them; they are also far too slow on CPU.)

## Door model (optional)
`door.onnx` = Ultralytics YOLOE-11s (open-vocabulary YOLO) exported with the text prompt "door":
```
from ultralytics import YOLOE
m = YOLOE("yoloe-11s-seg.pt"); m.set_classes(["door"], m.get_text_pe(["door"]))
m.export(format="onnx", imgsz=640, opset=12)      # -> rename to models\door.onnx
```
(Needs a recent ultralytics; the first run downloads a ~600 MB text model. That is why the ready-made 39 MB file is easier.)
Licence: Ultralytics models (YOLOv8, YOLOE) are AGPL-3.0, fine for this academic project.

## Stairs model (optional)
`stairs.onnx` = the same YOLOE-11s, exported with the text prompt "stairs" ("stairs" scored clearly
better than "staircase" on the staircase test video: 0.26-0.53 on real stairs):
```
from ultralytics import YOLOE
m = YOLOE("yoloe-11s-seg.pt"); m.set_classes(["stairs"], m.get_text_pe(["stairs"]))
m.export(format="onnx", imgsz=640, opset=12)      # -> rename to models\stairs.onnx
```
