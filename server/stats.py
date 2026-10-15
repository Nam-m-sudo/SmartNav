"""
Live performance numbers (FPS, delays) + an optional CSV log per session.
These numbers go straight into the report / conference paper later.
"""

import csv
import statistics
import threading
import time
from collections import deque
from datetime import datetime

import config


class Stats:
    def __init__(self):
        self._lock = threading.Lock()
        self.server_ms = deque(maxlen=config.STATS_WINDOW)     # time spent on the laptop per frame
        self.round_trip_ms = deque(maxlen=config.STATS_WINDOW) # phone -> laptop -> phone (reported by phone)
        self.upload_kb = deque(maxlen=config.STATS_WINDOW)
        self.arrivals = deque(maxlen=config.STATS_WINDOW)      # arrival times, for FPS
        self.total_frames = 0
        self.started = time.time()
        self._csv = None
        self._writer = None
        if config.SAVE_SESSION_LOG:
            config.LOGS_DIR.mkdir(exist_ok=True)
            name = datetime.now().strftime("session_%Y%m%d_%H%M%S.csv")
            self._csv = open(config.LOGS_DIR / name, "w", newline="")
            self._writer = csv.writer(self._csv)
            self._writer.writerow(["time", "frame_id", "source", "width", "height",
                                   "upload_kb", "server_ms", "phone_round_trip_ms"])

    def record(self, frame_id, source, width, height, upload_bytes, server_ms, round_trip_ms=None):
        with self._lock:
            now = time.time()
            self.total_frames += 1
            self.arrivals.append(now)
            self.server_ms.append(server_ms)
            self.upload_kb.append(upload_bytes / 1024)
            if round_trip_ms:
                self.round_trip_ms.append(round_trip_ms)
            if self._writer:
                self._writer.writerow([f"{now:.3f}", frame_id, source, width, height,
                                       f"{upload_bytes/1024:.1f}", f"{server_ms:.1f}",
                                       f"{round_trip_ms:.1f}" if round_trip_ms else ""])
                if self.total_frames % 30 == 0:
                    self._csv.flush()

    def summary(self):
        with self._lock:
            fps = 0.0
            if len(self.arrivals) >= 2:
                span = self.arrivals[-1] - self.arrivals[0]
                fps = (len(self.arrivals) - 1) / span if span > 0 else 0.0
            avg = lambda d: round(statistics.mean(d), 1) if d else None
            return {
                "fps": round(fps, 1),
                "server_ms": avg(self.server_ms),
                "round_trip_ms": avg(self.round_trip_ms),
                "upload_kb": avg(self.upload_kb),
                "total_frames": self.total_frames,
                "uptime_s": round(time.time() - self.started),
                "last_frame_age_s": round(time.time() - self.arrivals[-1], 1) if self.arrivals else None,
            }
