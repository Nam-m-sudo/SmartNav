"""
Finds the fastest way to run YOLO + depth on THIS laptop.

Laptop CPUs like the i5-1235U have a few fast cores and several slow
"efficiency" cores. If both AI models grab all cores at the same time they
fight and both get 4-5x slower. This script simply TRIES each combination
(one-after-the-other vs at-the-same-time, and how many CPU threads each model
gets), measures it, and tells you the winner.

Run with the server STOPPED and the laptop PLUGGED IN (takes ~1-2 minutes):
    venv\\Scripts\\activate
    python tools\\tune_speed.py
"""

import os
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

import cv2  # noqa: E402

import config  # noqa: E402
from depth import DepthEstimator  # noqa: E402
from detection import YoloDetector  # noqa: E402

FRAMES = 6
cpus = os.cpu_count() or 4
img = cv2.imread(str(ROOT / "tests" / "sample_indoor.jpg"))
s = 640 / max(img.shape[:2])
img = cv2.resize(img, None, fx=s, fy=s)
img = cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)        # portrait, like the phone

print(f"Logical CPUs: {cpus}   YOLO model: {config.YOLO_MODEL.name}")
print("Testing... (each line takes a few seconds)\n")


def measure(parallel, y_threads, d_threads):
    config.RUN_MODELS_IN_PARALLEL = parallel
    det = YoloDetector(threads=y_threads)
    dep = DepthEstimator(config.DEPTH_MODE, threads=d_threads)
    for _ in range(2):                                 # warm-up
        det.detect(img)
        dep.estimate(img)
    times = []
    pool = ThreadPoolExecutor(max_workers=2)
    for _ in range(FRAMES):
        t0 = time.perf_counter()
        if parallel:
            a = pool.submit(det.detect, img)
            b = pool.submit(dep.estimate, img)
            a.result()
            b.result()
        else:
            det.detect(img)
            dep.estimate(img)
        times.append((time.perf_counter() - t0) * 1000)
    pool.shutdown()
    return statistics.median(times)


candidates = [(False, 0, 0)]
for t in (2, 4, 6, 8):
    if t <= cpus:
        candidates.append((False, t, t))
for y, d in ((2, 4), (2, 6), (4, 4), (4, 6), (3, 8), (2, 8)):
    if y + d <= cpus:
        candidates.append((True, y, d))

results = []
for par, y, d in candidates:
    ms = measure(par, y, d)
    label = (f"{'together ' if par else 'one-by-one'}  YOLO threads={y or 'auto':<4} "
             f"depth threads={d or 'auto':<4}")
    print(f"  {label}  ->  {ms:6.0f} ms per frame  ({1000 / ms:.1f} updates/sec)")
    results.append((ms, par, y, d))

ms, par, y, d = min(results)
print(f"\nFASTEST: {ms:.0f} ms per frame = {1000 / ms:.1f} updates/sec")
print("Put these 3 lines in server\\config.py (replace the existing ones):\n")
print(f"YOLO_THREADS = {y}")
print(f"DEPTH_THREADS = {d}")
print(f"RUN_MODELS_IN_PARALLEL = {par}")
if ms > 600:
    print("\nStill slow? Check the laptop is plugged in, close Chrome tabs / OneDrive "
          "sync, or switch YOLO to yolov8n.onnx in config.py.")
