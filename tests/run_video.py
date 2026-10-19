"""
Runs a recorded walking video through the FULL system (YOLO + depth + floor +
planner) as if you were walking with the phone, and saves:
  - tests\\output\\<name>_guided.mp4  : the video with boxes, depth map and the
                                       instruction it would give at each moment
  - a timeline printed on screen      : every time the instruction changes

    venv\\Scripts\\activate
    python tests\\run_video.py C:\\path\\to\\V2_Around_Chair_left.mp4
    python tests\\run_video.py C:\\path\\to\\folder_of_videos

Frames are taken at --fps (default 3 per second = what the live system reaches).
Great for the report/demo: shows exactly what the system "thinks" while walking.
"""

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

import cv2  # noqa: E402

import pipeline  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("path")
ap.add_argument("--fps", type=float, default=3.0)
ap.add_argument("--quiet", action="store_true")
ap.add_argument("--mode", choices=["indoor", "outdoor"], default="indoor")
ap.add_argument("--lens", choices=["normal", "wide"], default="normal", help="wide = video from the 0.5x lens")
args = ap.parse_args()
pipeline.set_mode(args.mode)

src = Path(args.path)
videos = sorted(p for p in src.iterdir() if p.suffix.lower() in (".mp4", ".mov", ".avi")) if src.is_dir() else [src]
out_dir = ROOT / "tests" / "output" / args.mode
out_dir.mkdir(parents=True, exist_ok=True)

for vid in videos:
    cap = cv2.VideoCapture(str(vid))
    vfps = cap.get(cv2.CAP_PROP_FPS) or 30
    step = max(1, round(vfps / args.fps))
    writer, idx, timeline, last_cmd = None, 0, [], None
    pipeline._last_frame_time = 0            # new walk = fresh start
    pipeline._planner.reset()
    t_start = time.perf_counter()
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if idx % step:
            idx += 1
            continue
        s = 640 / max(frame.shape[:2])          # same size the phone sends
        frame = cv2.resize(frame, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        pipeline._last_frame_time = time.time()  # keep tracking alive between frames
        result, display = pipeline.process(frame, lens=args.lens)
        g = result["guidance"]
        t = idx / vfps
        if g and g["command"] != last_cmd:
            timeline.append((t, g["say"], g["ahead_m"]))
            last_cmd = g["command"]
        if writer is None:
            h, w = display.shape[:2]
            writer = cv2.VideoWriter(str(out_dir / f"{vid.stem}_guided.mp4"),
                                     cv2.VideoWriter_fourcc(*"mp4v"), args.fps, (w, h))
        cv2.putText(display, f"t={t:4.1f}s", (display.shape[1] - 120, display.shape[0] - 12),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2, cv2.LINE_AA)
        writer.write(display)
        idx += 1
    if writer:
        writer.release()
    print(f"\n=== {vid.name}  ({idx / vfps:.0f} s of video, processed in "
          f"{time.perf_counter() - t_start:.0f} s) ===")
    for t, say, ahead in timeline:
        print(f"  {t:5.1f}s  {say:45s} (ahead {ahead:.1f} m)")
print(f"\nAnnotated videos saved in {out_dir}")
