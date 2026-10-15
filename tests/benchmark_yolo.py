"""
Measures how fast each YOLO model in the models folder runs on THIS laptop,
and what it finds in the two sample photos. Run (server does not need to run):

    venv\\Scripts\\activate
    python tests\\benchmark_yolo.py                      (the two sample photos)
    python tests\\benchmark_yolo.py C:\\path\\to\\photos   (your own photos, jpg/png)

Annotated pictures are saved in tests\\output\\ so you can check them.
"""

import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

import cv2  # noqa: E402

import config  # noqa: E402
from detection import YoloDetector  # noqa: E402

out_dir = ROOT / "tests" / "output"
out_dir.mkdir(exist_ok=True)
if len(sys.argv) > 1:
    folder = Path(sys.argv[1])
    samples = sorted(p for p in folder.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
else:
    samples = sorted((ROOT / "tests").glob("sample_*.jpg"))
if not samples:
    sys.exit("No photos found")
models = sorted(config.MODELS_DIR.glob("yolo*.onnx"))
if not models:
    sys.exit("No yolo*.onnx in models folder - see models/README.md")

for model_path in models:
    det = YoloDetector(model_path)
    print(f"\n=== {model_path.name} ===")
    for img_path in samples:
        img = cv2.imread(str(img_path))
        s = 640 / max(img.shape[:2])
        img = cv2.resize(img, None, fx=s, fy=s)
        times = []
        for _ in range(20 if len(samples) <= 4 else 3):
            t0 = time.perf_counter()
            dets, _t = det.detect(img)
            times.append((time.perf_counter() - t0) * 1000)
        found = ", ".join(f"{d['label']} {d['conf']:.2f}" for d in dets) or "nothing"
        print(f"  {img_path.name}: median {statistics.median(times):.0f} ms  |  {found}")
        for d in dets:
            x1, y1, x2, y2 = map(int, d["box"])
            cv2.rectangle(img, (x1, y1), (x2, y2), (40, 175, 230), 2)
            cv2.putText(img, f"{d['label']} {d['conf']:.2f}", (x1, max(15, y1 - 5)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, (40, 175, 230), 2)
        cv2.imwrite(str(out_dir / f"{model_path.stem}_{img_path.name}"), img)
print(f"\nPictures saved in {out_dir}")
