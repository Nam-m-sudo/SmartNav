"""
The processing pipeline: one frame in -> guidance out.

Part 1: frame arrives
Part 2: YOLO detection + tracking      <- now
Part 3: Depth Anything distance        (next)
Part 4: free-space planner             (later)

app.py never changes when steps are added - it just calls process().
"""

import time

import cv2

import config
from detection import YoloDetector
from tracker import Tracker, direction_of

print("[pipeline] loading YOLO model...")
_detector = YoloDetector()
_tracker = Tracker()
_last_frame_time = 0.0
print("[pipeline] YOLO ready")

# BGR colours for the laptop viewer boxes, by priority
_COLORS = {3: (60, 80, 240), 2: (40, 175, 230), 1: (200, 220, 235)}


def process(frame):
    """
    Returns (result, display_frame)
      result        -> dict sent back to the phone as JSON
      display_frame -> picture shown on the laptop viewer
    """
    global _last_frame_time
    h, w = frame.shape[:2]
    now = time.time()
    if now - _last_frame_time > 2.0:        # long gap = new session, forget old objects
        _tracker.reset()
    _last_frame_time = now

    detections, timing = _detector.detect(frame)
    tracks = _tracker.update(detections)

    objects = []
    for t in tracks:
        x1, y1, x2, y2 = t.box
        cx = (x1 + x2) / 2 / w
        objects.append({
            "id": t.id,
            "label": t.label,
            "conf": round(t.conf, 2),
            "priority": config.NAV_CLASSES.get(t.label, 1),
            # normalised 0-1 so the phone can draw boxes at any screen size
            "box": [round(x1 / w, 4), round(y1 / h, 4), round(x2 / w, 4), round(y2 / h, 4)],
            "center_x": round(cx, 3),
            "height_ratio": round((y2 - y1) / h, 3),   # bigger = probably closer (Part 3 gives metres)
            "direction": direction_of(cx),
            "visible": t.misses == 0,
        })
    # most important first: priority, then size (closer-looking)
    objects.sort(key=lambda o: (o["priority"], o["height_ratio"]), reverse=True)

    display = draw(frame, objects, timing)
    result = {
        "width": w,
        "height": h,
        "objects": objects,
        "timing": {k: round(v, 1) for k, v in timing.items()},
        "guidance": None,   # Part 4, e.g. {"command": "turn_left", "say": "Turn left"}
    }
    return result, display


def draw(frame, objects, timing):
    display = frame.copy()
    h, w = display.shape[:2]
    thick = max(2, round(min(h, w) / 300))
    font_scale = max(0.5, min(h, w) / 900)
    for o in objects:
        x1, y1, x2, y2 = (int(o["box"][0] * w), int(o["box"][1] * h),
                          int(o["box"][2] * w), int(o["box"][3] * h))
        color = _COLORS[o["priority"]]
        cv2.rectangle(display, (x1, y1), (x2, y2), color, thick if o["visible"] else 1)
        text = f"{o['label']} {o['conf']:.2f} #{o['id']}"
        (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, font_scale, 1)
        ty = max(y1, th + 6)
        cv2.rectangle(display, (x1, ty - th - 6), (x1 + tw + 6, ty), color, -1)
        cv2.putText(display, text, (x1 + 3, ty - 4), cv2.FONT_HERSHEY_SIMPLEX,
                    font_scale, (20, 20, 20), 1, cv2.LINE_AA)
    cv2.putText(display, f"YOLO {timing['infer_ms']:.0f} ms", (10, h - 12),
                cv2.FONT_HERSHEY_SIMPLEX, font_scale, (0, 255, 0), 2, cv2.LINE_AA)
    return display
