"""
The processing pipeline: one frame in -> guidance out.

Part 1: only stamps the frame so we can see it arrived (no AI yet).
Part 2 adds YOLO, Part 3 adds Depth Anything, Part 4 adds the planner.
app.py never changes when those are added - it just calls process().
"""

import time

import cv2


def process(frame):
    """
    Returns (result, display_frame)
      result        -> dict sent back to the phone as JSON
      display_frame -> picture shown on the laptop viewer
    """
    h, w = frame.shape[:2]
    display = frame.copy()
    cv2.putText(display, f"{w}x{h}  {time.strftime('%H:%M:%S')}", (10, 25),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)

    result = {
        "width": w,
        "height": h,
        "objects": [],      # filled in Part 2/3
        "guidance": None,   # filled in Part 4, e.g. {"command": "turn_left", "say": "Turn left"}
    }
    return result, display
