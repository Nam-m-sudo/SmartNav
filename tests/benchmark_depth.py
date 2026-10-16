"""
Runs the FULL Part 3 pipeline (YOLO + depth + floor finding) on photos and
saves the laptop-viewer picture for each, so you can check distances and
obstacles without the phone. Also prints the speed on THIS laptop.

    venv\\Scripts\\activate
    python tests\\benchmark_depth.py                        (the two sample photos)
    python tests\\benchmark_depth.py C:\\path\\to\\photos     (your own photos)
    python tests\\benchmark_depth.py C:\\path\\to\\photos outdoor

Pictures are saved in tests\\output\\depth_*.jpg
"""

import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

args = [a for a in sys.argv[1:] if a not in ("indoor", "outdoor")]
if "outdoor" in sys.argv[1:]:
    os.environ["SMARTNAV_MODE"] = "outdoor"

import cv2  # noqa: E402

import pipeline  # noqa: E402

if args:
    folder = Path(args[0])
    samples = sorted(p for p in folder.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
else:
    samples = sorted((ROOT / "tests").glob("sample_*.jpg"))
if not samples:
    sys.exit("No photos found")

out_dir = ROOT / "tests" / "output"
out_dir.mkdir(exist_ok=True)
totals = {"infer_ms": [], "depth_ms": [], "geometry_ms": [], "total_ms": []}

for img_path in samples:
    img = cv2.imread(str(img_path))
    if img is None:
        continue
    s = 640 / max(img.shape[:2])                  # same size the phone sends
    img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    pipeline._last_frame_time = 0                 # treat each photo as a new scene
    for i in range(3):                            # 3 passes so tracking confirms objects
        t0 = time.perf_counter()
        result, display = pipeline.process(img)
        total = (time.perf_counter() - t0) * 1000
    for k in ("infer_ms", "depth_ms", "geometry_ms"):
        if k in result["timing"]:
            totals[k].append(result["timing"][k])
    totals["total_ms"].append(total)

    objs = ", ".join(f"{o['label']} {o['distance_m']}m" for o in result["objects"]) or "no named objects"
    p = result["path"] or {}
    path_txt = f"{p.get('label') or 'obstacle'} {p['nearest_m']} m" if p.get("nearest_m") else "clear"
    floor = result["floor"] or {}
    g = result.get("guidance") or {}
    print(f"{img_path.name[:28]:28s} | SAYS: {g.get('say', '-'):40s} | path: {path_txt:16s} | floor: "
          f"{'yes' if floor.get('floor_found') else 'no ':3s} | {objs}")
    cv2.imwrite(str(out_dir / f"depth_{img_path.stem}.jpg"), display)

print("\nMedian times on this laptop:")
for k, v in totals.items():
    if v:
        print(f"  {k:12s} {statistics.median(v):6.0f} ms")
print(f"Pictures saved in {out_dir}")
