"""
YOLOv8n object detection with ONNX Runtime (no PyTorch / ultralytics needed
at run time - lighter and faster on a CPU-only laptop).

Steps for every frame:
  1. Letterbox  - shrink the picture to fit 640x640 without stretching it,
                  filling the empty border with grey (what YOLO was trained on)
  2. Inference  - the network outputs 8400 candidate boxes x 80 class scores
  3. Filter     - keep only navigation classes above their confidence threshold
  4. NMS        - when several boxes cover the same object, keep the best one
  5. Map back   - convert box coordinates back to the original picture
"""

import ast
import time

import cv2
import numpy as np
import onnxruntime as ort

import config


class YoloDetector:
    def __init__(self, model_path=config.YOLO_MODEL, threads=None):
        if not model_path.exists():
            raise FileNotFoundError(
                f"YOLO model not found: {model_path}\n"
                f"Copy yolov8n.onnx into the models folder (see models/README.md).")
        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        threads = config.YOLO_THREADS if threads is None else threads
        if threads:
            opts.intra_op_num_threads = threads
        if config.RUN_MODELS_IN_PARALLEL or threads:
            opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(str(model_path), opts, providers=["CPUExecutionProvider"])
        inp = self.session.get_inputs()[0]
        self.input_name = inp.name
        self.size = int(inp.shape[2])                       # 640

        # class names are stored inside the .onnx file by ultralytics
        meta = self.session.get_modelmeta().custom_metadata_map
        self.names = ast.literal_eval(meta["names"]) if "names" in meta else {}
        name_to_id = {v: k for k, v in self.names.items()}

        # per-class minimum confidence (np array indexed by class id; 1.01 = ignored)
        self.class_min_conf = np.full(len(self.names), 1.01, dtype=np.float32)
        for name in config.NAV_CLASSES:
            if name in name_to_id:
                self.class_min_conf[name_to_id[name]] = config.CLASS_CONF_OVERRIDES.get(
                    name, config.CONF_THRESHOLD)
        self.lowest_conf = float(self.class_min_conf.min())

        self.warmup()

    def warmup(self):
        """First run is always slow (memory setup) - do it now, not on the first real frame."""
        dummy = np.zeros((1, 3, self.size, self.size), dtype=np.float32)
        self.session.run(None, {self.input_name: dummy})

    # ------------------------------------------------------------------
    def _letterbox(self, img):
        h, w = img.shape[:2]
        scale = min(self.size / h, self.size / w)
        nh, nw = round(h * scale), round(w * scale)
        resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
        top = (self.size - nh) // 2
        left = (self.size - nw) // 2
        canvas = np.full((self.size, self.size, 3), 114, dtype=np.uint8)
        canvas[top:top + nh, left:left + nw] = resized
        blob = canvas[:, :, ::-1].transpose(2, 0, 1)          # BGR->RGB, HWC->CHW
        blob = np.ascontiguousarray(blob, dtype=np.float32)[None] / 255.0
        return blob, scale, left, top

    def detect(self, frame):
        """
        Returns (detections, timing_ms)
        detections: list of dicts {label, class_id, conf, box:[x1,y1,x2,y2] in pixels}
        """
        t0 = time.perf_counter()
        blob, scale, pad_x, pad_y = self._letterbox(frame)
        t1 = time.perf_counter()
        out = self.session.run(None, {self.input_name: blob})[0][0]   # (84, 8400)
        t2 = time.perf_counter()

        preds = out.T                                  # (8400, 84)
        scores_all = preds[:, 4:]
        class_ids = scores_all.argmax(axis=1)
        scores = scores_all[np.arange(len(class_ids)), class_ids]

        keep = scores >= self.class_min_conf[class_ids]
        boxes = preds[keep, :4]
        scores = scores[keep]
        class_ids = class_ids[keep]

        detections = []
        if len(scores):
            # (cx, cy, w, h) in 640-space -> (x1, y1, x2, y2) in original pixels
            cx, cy, bw, bh = boxes.T
            x1 = (cx - bw / 2 - pad_x) / scale
            y1 = (cy - bh / 2 - pad_y) / scale
            x2 = (cx + bw / 2 - pad_x) / scale
            y2 = (cy + bh / 2 - pad_y) / scale
            fh, fw = frame.shape[:2]
            x1, x2 = np.clip(x1, 0, fw), np.clip(x2, 0, fw)
            y1, y2 = np.clip(y1, 0, fh), np.clip(y2, 0, fh)

            # class-aware NMS: shift each class far apart so boxes of
            # different classes never suppress each other
            offset = class_ids.astype(np.float32) * 10000
            nms_boxes = np.stack([x1 + offset, y1, x2 - x1, y2 - y1], axis=1)
            idx = cv2.dnn.NMSBoxes(nms_boxes.tolist(), scores.tolist(),
                                   self.lowest_conf, config.NMS_IOU)
            raw = [{
                "label": self.names[int(class_ids[i])],
                "class_id": int(class_ids[i]),
                "conf": float(scores[i]),
                "box": [float(x1[i]), float(y1[i]), float(x2[i]), float(y2[i])],
            } for i in np.array(idx).flatten()]
            detections = _merge_split_boxes(raw)
            detections = [d for d in detections if _near_rule_ok(d, fh) and _shape_ok(d)]
        t3 = time.perf_counter()
        timing = {
            "pre_ms": (t1 - t0) * 1000,
            "infer_ms": (t2 - t1) * 1000,
            "post_ms": (t3 - t2) * 1000,
        }
        return detections, timing



def _merge_split_boxes(dets):
    """YOLO sometimes splits one object (e.g. an office chair) into 2-3 boxes.
    Merge same-class boxes that overlap a lot into one box covering both."""
    merged = True
    while merged:
        merged = False
        for i in range(len(dets)):
            for j in range(i + 1, len(dets)):
                a, b = dets[i], dets[j]
                if a["class_id"] != b["class_id"]:
                    continue
                ba, bb = a["box"], b["box"]
                iw = max(0.0, min(ba[2], bb[2]) - max(ba[0], bb[0]))
                ih = max(0.0, min(ba[3], bb[3]) - max(ba[1], bb[1]))
                smaller = min((ba[2] - ba[0]) * (ba[3] - ba[1]), (bb[2] - bb[0]) * (bb[3] - bb[1]))
                if smaller > 0 and iw * ih / smaller >= config.SAME_CLASS_MERGE:
                    a["box"] = [min(ba[0], bb[0]), min(ba[1], bb[1]), max(ba[2], bb[2]), max(ba[3], bb[3])]
                    a["conf"] = max(a["conf"], b["conf"])
                    del dets[j]
                    merged = True
                    break
            if merged:
                break
    return dets


def _near_rule_ok(det, frame_h):
    """Big furniture classes at low confidence only count when they reach the
    bottom of the picture (right in front of you)."""
    strict = config.NEAR_ONLY_CLASSES.get(det["label"])
    if strict is None or det["conf"] >= strict:
        return True
    return det["box"][3] >= frame_h * config.NEAR_BOTTOM_FRACTION


def _shape_ok(det):
    """A standing/walking person is taller than wide. A 'person' box much wider
    than tall is usually your own shadow or a reflection on the floor."""
    if det["label"] != "person":
        return True
    x1, y1, x2, y2 = det["box"]
    return (x2 - x1) <= config.PERSON_MAX_ASPECT * (y2 - y1)


class DoorDetector:
    """
    Part 7: finds DOORS. Normal YOLO (COCO) has no "door" class, so this uses
    an open-vocabulary model (YOLO-World / YOLOE) exported with the single
    class "door". Works with either: their first output starts with
    4 box numbers + one score per class, exactly like normal YOLO.
    """

    def __init__(self, model_path, threads=None, conf=None, label="door"):
        self.conf = config.DOOR_CONF if conf is None else conf
        self.label = label
        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        threads = config.YOLO_THREADS if threads is None else threads
        if threads:
            opts.intra_op_num_threads = threads
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(str(model_path), opts, providers=["CPUExecutionProvider"])
        inp = self.session.get_inputs()[0]
        self.input_name = inp.name
        self.size = int(inp.shape[2])
        meta = self.session.get_modelmeta().custom_metadata_map
        self.names = ast.literal_eval(meta["names"]) if "names" in meta else {0: "door"}
        self.nc = len(self.names)
        self.session.run(None, {self.input_name: np.zeros((1, 3, self.size, self.size), np.float32)})

    _letterbox = YoloDetector._letterbox

    def detect(self, frame):
        """-> (list of {label:'door', conf, box:[x1,y1,x2,y2] pixels}, ms)"""
        t0 = time.perf_counter()
        blob, scale, pad_x, pad_y = self._letterbox(frame)
        out = self.session.run(None, {self.input_name: blob})[0][0]      # (4 + nc [+ masks], 8400)
        preds = out[:4 + self.nc].T
        scores = preds[:, 4:].max(axis=1)
        keep = scores >= self.conf
        dets = []
        if keep.any():
            cx, cy, bw, bh = preds[keep, :4].T
            sc = scores[keep]
            fh, fw = frame.shape[:2]
            x1 = np.clip((cx - bw / 2 - pad_x) / scale, 0, fw)
            y1 = np.clip((cy - bh / 2 - pad_y) / scale, 0, fh)
            x2 = np.clip((cx + bw / 2 - pad_x) / scale, 0, fw)
            y2 = np.clip((cy + bh / 2 - pad_y) / scale, 0, fh)
            idx = cv2.dnn.NMSBoxes(np.stack([x1, y1, x2 - x1, y2 - y1], 1).tolist(), sc.tolist(),
                                   self.conf, config.NMS_IOU)
            dets = [{"label": self.label, "conf": float(sc[i]),
                     "box": [float(x1[i]), float(y1[i]), float(x2[i]), float(y2[i])]}
                    for i in np.array(idx).flatten()]
        return dets, (time.perf_counter() - t0) * 1000


class StairsDetector(DoorDetector):
    """Part 8 step 5: finds STAIRS with the same kind of open-vocabulary model
    (YOLOE-11s exported with the prompt "stairs" - see models/README.md)."""

    def __init__(self, model_path, threads=None):
        super().__init__(model_path, threads=threads, conf=config.STAIRS_CONF, label="stairs")
