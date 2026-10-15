"""
Simple object tracker.

Analogy: YOLO looks at each photo with no memory, so an object can "blink"
in and out between frames. The tracker is the memory: it says
"this person box is the SAME person as in the last frame" (by how much the
boxes overlap), gives each object an ID, and only reports it once it has
been seen a couple of times. That removes one-frame false alarms and stops
the voice from chattering.
"""

import itertools


import config


def iou(a, b):
    """Intersection-over-union of two [x1,y1,x2,y2] boxes (0 = no overlap, 1 = identical)."""
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    area_b = (b[2] - b[0]) * (b[3] - b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


class Track:
    _ids = itertools.count(1)

    def __init__(self, det):
        self.id = next(Track._ids)
        self.label = det["label"]
        self.box = list(det["box"])
        self.conf = det["conf"]
        self.hits = 1
        self.misses = 0

    def update(self, det):
        a = config.TRACK_SMOOTHING
        self.box = [a * n + (1 - a) * o for n, o in zip(det["box"], self.box)]
        self.conf = a * det["conf"] + (1 - a) * self.conf
        self.hits += 1
        self.misses = 0

    @property
    def confirmed(self):
        return self.hits >= config.TRACK_CONFIRM_HITS


class Tracker:
    def __init__(self):
        self.tracks = []

    def reset(self):
        self.tracks = []

    def update(self, detections):
        """Match new detections to existing tracks; returns the confirmed tracks."""
        unmatched = list(range(len(detections)))
        # Greedy matching: best-overlap pairs first, same label only
        pairs = []
        for ti, t in enumerate(self.tracks):
            for di, d in enumerate(detections):
                if d["label"] == t.label:
                    score = iou(t.box, d["box"])
                    if score >= config.TRACK_IOU_MATCH:
                        pairs.append((score, ti, di))
        pairs.sort(reverse=True)
        used_t, used_d = set(), set()
        for _, ti, di in pairs:
            if ti in used_t or di in used_d:
                continue
            self.tracks[ti].update(detections[di])
            used_t.add(ti)
            used_d.add(di)

        for ti, t in enumerate(self.tracks):
            if ti not in used_t:
                t.misses += 1
        self.tracks = [t for t in self.tracks if t.misses <= config.TRACK_MAX_MISSES]

        for di in unmatched:
            if di not in used_d:
                self.tracks.append(Track(detections[di]))

        return [t for t in self.tracks if t.confirmed]


def direction_of(center_x_ratio):
    for limit, name in config.DIRECTION_ZONES:
        if center_x_ratio < limit:
            return name
    return "right"
