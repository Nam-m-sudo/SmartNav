"""
Camera sources.

Analogy: the FrameHub is a single "notice board". Whoever has a new picture
(the phone, a webcam, later the WiFi glasses camera) pins it to the board,
replacing the old one. The rest of the system only ever looks at the board,
so swapping the camera never touches the detection / depth / planner code.
"""

import threading
import time

import cv2
import numpy as np


class FrameHub:
    """Holds only the newest frame (old frames are useless for navigation)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._new_frame = threading.Condition(self._lock)
        self.frame = None            # newest raw frame (BGR numpy array)
        self.display_jpeg = None     # newest frame to show on the laptop viewer (JPEG bytes)
        self.frame_id = 0
        self.timestamp = 0.0
        self.source_name = "none"
        self.viewers = 0             # laptop viewer pages currently open

    def publish(self, frame, source_name, display_frame=None):
        with self._lock:
            self.frame = frame
            self.frame_id += 1
            self.timestamp = time.time()
            self.source_name = source_name
            if self.viewers > 0:                 # only spend time on JPEG if someone watches
                shown = display_frame if display_frame is not None else frame
                ok, buf = cv2.imencode(".jpg", shown, [cv2.IMWRITE_JPEG_QUALITY, 75])
                if ok:
                    self.display_jpeg = buf.tobytes()
            self._new_frame.notify_all()
            return self.frame_id

    def wait_for_display(self, last_id, timeout=1.0):
        """Block until a frame newer than last_id exists (used by the MJPEG viewer)."""
        with self._lock:
            if self.frame_id == last_id:
                self._new_frame.wait(timeout)
            return self.frame_id, self.display_jpeg


def decode_jpeg(data: bytes):
    """JPEG bytes from the phone -> BGR image. Returns None if the bytes are broken."""
    arr = np.frombuffer(data, dtype=np.uint8)
    if arr.size == 0:
        return None
    return cv2.imdecode(arr, cv2.IMREAD_COLOR)


class OpenCVSource:
    """
    Pulls frames itself from a webcam index ("0") or a stream URL
    (e.g. a WiFi camera). Used when config.CAMERA_SOURCE == "opencv".
    `on_frame(frame)` is called for every frame grabbed.
    """

    def __init__(self, url, on_frame):
        self.url = int(url) if str(url).isdigit() else url
        self.on_frame = on_frame
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.is_set():
            cap = cv2.VideoCapture(self.url)
            if not cap.isOpened():
                print(f"[camera] could not open {self.url!r}, retrying in 2 s")
                time.sleep(2)
                continue
            print(f"[camera] reading from {self.url!r}")
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok:
                    print("[camera] stream dropped, reconnecting")
                    break
                self.on_frame(frame)
            cap.release()
