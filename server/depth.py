"""
Depth Anything V2 (metric, ViT-Small) with ONNX Runtime.

Analogy: YOLO answers "WHAT is there?", Depth Anything answers "HOW FAR is
every single pixel?" - it turns the flat photo into a distance map in metres,
using only one camera (no special sensor). That map lets us:
  - give every YOLO object a distance in metres
  - find obstacles YOLO has no name for (walls, wardrobes, desks, steps...)

Two models, trained on different worlds:
  indoor  -> Hypersim   (rooms, up to 20 m)
  outdoor -> Virtual KITTI 2 (streets, up to 80 m)
"""

import time

import cv2
import numpy as np
import onnxruntime as ort

import config

_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


class DepthEstimator:
    def __init__(self, mode, threads=None):
        path = config.DEPTH_MODELS[mode]
        if not path.exists():
            raise FileNotFoundError(
                f"Depth model not found: {path}\n"
                f"Create it with tools\\export_depth.py (see models/README.md).")
        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        threads = config.DEPTH_THREADS if threads is None else threads
        if threads:
            opts.intra_op_num_threads = threads
        if config.RUN_MODELS_IN_PARALLEL or threads:
            opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])
        inp = self.session.get_inputs()[0]
        self.input_name = inp.name
        self.in_h, self.in_w = int(inp.shape[2]), int(inp.shape[3])
        self.mode = mode
        self.session.run(None, {self.input_name: np.zeros((1, 3, self.in_h, self.in_w), np.float32)})

    def estimate(self, frame):
        """frame (BGR) -> RAW depth map (model metres, before the scale correction
        in geometry.py), shape (in_h, in_w), and time in ms.
        A landscape frame is rotated to portrait first so it matches the model."""
        t0 = time.perf_counter()
        h, w = frame.shape[:2]
        rotated = (w > h) != (self.in_w > self.in_h)
        img = cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE) if rotated else frame
        img = cv2.resize(img, (self.in_w, self.in_h), interpolation=cv2.INTER_CUBIC)
        img = (img[:, :, ::-1].astype(np.float32) / 255.0 - _MEAN) / _STD
        blob = np.ascontiguousarray(img.transpose(2, 0, 1))[None]
        depth = self.session.run(None, {self.input_name: blob})[0][0]
        if rotated:
            depth = cv2.rotate(depth, cv2.ROTATE_90_COUNTERCLOCKWISE)
        return depth, (time.perf_counter() - t0) * 1000


def object_distance(depth, box_norm):
    """
    Distance (m) to an object, from the depth pixels inside its box.
    A box also contains background (wall behind a chair), so we use a LOW
    percentile of the inner part of the box = the nearest solid part of the object.
    """
    dh, dw = depth.shape
    x1, y1, x2, y2 = box_norm
    bw, bh = x2 - x1, y2 - y1
    # shrink the box a little: edges are often background
    ix1 = int((x1 + bw * 0.15) * dw)
    ix2 = int((x2 - bw * 0.15) * dw)
    iy1 = int((y1 + bh * 0.10) * dh)
    iy2 = int((y2 - bh * 0.10) * dh)
    region = depth[max(iy1, 0):max(iy2, iy1 + 1), max(ix1, 0):max(ix2, ix1 + 1)]
    if region.size == 0:
        return None
    return float(np.percentile(region, config.OBJECT_DEPTH_PERCENTILE))


def colorize(depth, max_m=None):
    """Depth map -> colour picture for the viewer: near = warm/bright, far = dark."""
    max_m = max_m or config.DEPTH_VIEW_MAX_M
    norm = 1.0 - np.clip(depth / max_m, 0, 1)
    return cv2.applyColorMap((norm * 255).astype(np.uint8), cv2.COLORMAP_INFERNO)
