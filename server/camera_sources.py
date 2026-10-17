"""
Camera sources.

Analogy: the FrameHub is a single "notice board". Whoever has a new picture
(the phone, a webcam, later the WiFi glasses camera) pins it to the board,
replacing the old one. The rest of the system only ever looks at the board,
so swapping the camera never touches the detection / depth / planner code.
"""

import os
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


class ResultBoard:
    """
    The newest guidance result, for phones that only LISTEN (glasses mode).

    Analogy: a radio station. The laptop "broadcasts" every new result here;
    a listening phone asks "anything newer than #41?" and the question waits
    (up to a couple of seconds) until #42 is ready - so it hears it at once
    without asking hundreds of times a second.
    """

    def __init__(self):
        self._cond = threading.Condition()
        self.seq = 0
        self.result = None
        self.time = 0.0

    def publish(self, result):
        with self._cond:
            self.seq += 1
            self.result = result
            self.time = time.time()
            self._cond.notify_all()

    def wait_newer(self, after, timeout):
        with self._cond:
            if self.seq <= after:
                self._cond.wait(timeout)
            return self.seq, self.result, self.time


class OpenCVSource:
    """
    Pulls frames itself from a webcam index ("0") or a stream URL
    (e.g. the WiFi glasses camera, or the Android "IP Webcam" app).
    Used when config.CAMERA_SOURCE == "opencv".

    Two threads, on purpose:
      reader    - reads the stream as fast as it comes and keeps ONLY the newest frame
      processor - takes the newest frame, runs on_frame(frame) (the AI), repeats
    Without this split, frames would pile up inside the stream while the AI is
    busy and the guidance would describe the world from several seconds ago.
    """

    def __init__(self, url, on_frame, max_side=640):
        self.url = int(url) if str(url).isdigit() else url
        self.on_frame = on_frame
        self.max_side = max_side
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._newest = None
        self._newest_id = 0
        self.connected = False
        self.reader = threading.Thread(target=self._read_loop, daemon=True)
        self.processor = threading.Thread(target=self._process_loop, daemon=True)

    def start(self):
        self.reader.start()
        self.processor.start()

    def stop(self):
        self._stop.set()

    def _read_loop(self):
        while not self._stop.is_set():
            cap = cv2.VideoCapture(self.url)
            if not cap.isOpened():
                self.connected = False
                print(f"[camera] could not open {self.url!r}, retrying in 2 s")
                time.sleep(2)
                continue
            # a video FILE is played at its real speed and looped (handy for demos);
            # a live camera / stream is read as fast as it arrives
            is_file = isinstance(self.url, str) and os.path.isfile(self.url)
            gap = 1.0 / (cap.get(cv2.CAP_PROP_FPS) or 30) if is_file else 0
            print(f"[camera] reading from {self.url!r}" + (" (video file, looping)" if is_file else ""))
            self.connected = True
            next_t = time.time()
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok:
                    if not is_file:
                        print("[camera] stream dropped, reconnecting")
                    break
                if gap:
                    next_t += gap
                    time.sleep(max(0.0, next_t - time.time()))
                with self._lock:
                    self._newest = frame
                    self._newest_id += 1
            self.connected = False
            cap.release()

    def _process_loop(self):
        done_id = 0
        while not self._stop.is_set():
            with self._lock:
                frame, fid = self._newest, self._newest_id
            if frame is None or fid == done_id:
                time.sleep(0.01)
                continue
            done_id = fid
            h, w = frame.shape[:2]
            scale = self.max_side / max(h, w)
            if scale < 1:
                frame = cv2.resize(frame, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
            try:
                self.on_frame(frame)
            except Exception as e:          # never let one bad frame kill the camera
                print(f"[camera] processing error: {e}")
                time.sleep(0.2)
