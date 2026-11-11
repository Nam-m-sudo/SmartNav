"""
The processing pipeline: one frame in -> guidance out.

Part 1: frame arrives
Part 2: YOLO detection + tracking          (what is there)
Part 3: Depth Anything + floor geometry    (how far, and what sticks up)  <- now
Part 4: free-space planner                 (which way to walk)            (next)

app.py never changes when steps are added - it just calls process().
"""

import math
import time
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

import config
import geometry
from depth import DepthEstimator, colorize, object_distance
from awareness import Awareness
from detection import DoorDetector, StairsDetector, YoloDetector
from planner import Planner
from tracker import Tracker, direction_of

print(f"[pipeline] loading YOLO ({config.YOLO_MODEL.name})...")
_detector = YoloDetector()
_tracker = Tracker()
_floor = geometry.FloorTracker(config.DEPTH_MODE)
_planner = Planner()
_aware = Awareness()            # Part 8 step 5: vehicles, people nearby, busy road, stairs
_depth_models = {}
_mode = config.DEPTH_MODE
_planner.mode = _mode
_distances = {}                 # track id -> smoothed distance (m)
_last_frame_time = 0.0
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="model")
latest = {"depth": None}        # newest depth map, for click-to-measure on the viewer


def _get_depth_model(mode):
    if not config.DEPTH_ENABLED:
        return None
    if mode not in _depth_models:
        try:
            print(f"[pipeline] loading depth model ({mode})...")
            _depth_models[mode] = DepthEstimator(mode)
        except FileNotFoundError as e:
            print(f"[pipeline] WARNING: {e}\n[pipeline] continuing WITHOUT depth")
            _depth_models[mode] = None
    return _depth_models[mode]


_get_depth_model(_mode)

# Part 7: door detector (optional - only if switched on AND the model file exists)
_door = None
if config.DOOR_DETECTION and config.DOOR_MODEL.exists():
    print("[pipeline] loading door detector...")
    _door = DoorDetector(config.DOOR_MODEL, threads=config.DOOR_THREADS)
elif config.DOOR_DETECTION:
    print("[pipeline] door detection: no models/door.onnx - skipped (see models/README.md)")
_door_state = {"n": 0, "doors": [], "age": 99, "job": None}
_door_pool = ThreadPoolExecutor(max_workers=1) if _door is not None else None

# Part 8 step 5: stairs detector (optional - only if switched on AND models/stairs.onnx exists)
_stairs = None
if config.STAIRS_DETECTION and config.STAIRS_MODEL.exists():
    print("[pipeline] loading stairs detector...")
    _stairs = StairsDetector(config.STAIRS_MODEL, threads=config.STAIRS_THREADS)
elif config.STAIRS_DETECTION:
    print("[pipeline] stairs detection: no models/stairs.onnx - skipped (see models/README.md)")
_stairs_state = {"n": 0, "job": None}
_stairs_pool = ThreadPoolExecutor(max_workers=1) if _stairs is not None else None
print("[pipeline] ready")


_cadence = {"sps": 0.0}


def set_cadence(steps_per_s):
    """Walking speed from the phone's step counter (steps per second)."""
    try:
        _cadence["sps"] = float(steps_per_s or 0)
    except ValueError:
        _cadence["sps"] = 0.0


def set_stairs_choice(choice):
    """The user's answer to 'Do you want to go up or down?' (phone -> /api/stairs)."""
    return _aware.set_stairs_choice(choice)


def _model_mode(mode):
    """Which depth model really runs: outdoor if its file exists, else indoor
    (never run WITHOUT depth - that would switch obstacle warnings off)."""
    if mode != "indoor" and _get_depth_model(mode) is None:
        return "indoor"
    return mode


def set_mode(mode):
    """Switch indoor/outdoor at run time."""
    global _mode
    if mode in config.DEPTH_MODELS and mode != _mode:
        _mode = mode
        _floor.mode = _model_mode(mode)
        _floor.reset()
        _planner.mode = mode
    return _mode


def depth_model_in_use():
    return _model_mode(_mode)


def get_mode():
    return _mode


def process(frame, want_display=True, lens=None):
    """
    Returns (result, display_frame)
      result        -> dict sent back to the phone as JSON
      display_frame -> picture shown on the laptop viewer
    """
    global _last_frame_time
    h, w = frame.shape[:2]
    geometry.set_fov(config.LENS_FOV_LONG_DEG.get(lens, config.CAMERA_FOV_LONG_DEG))
    now = time.time()
    if now - _last_frame_time > 2.0:        # long gap = new session, forget the past
        _tracker.reset()
        _floor.reset()
        _planner.reset()
        _aware.reset()
        _stairs_state.update(n=0, job=None)
        _distances.clear()
        _door_state.update(n=0, doors=[], age=99, job=None, hist=[])
    _last_frame_time = now

    # --- run YOLO and depth (at the same time if enabled) -------------------
    depth_model = _get_depth_model(_model_mode(_mode))
    timing = {}
    if depth_model and config.RUN_MODELS_IN_PARALLEL:
        f_det = _pool.submit(_detector.detect, frame)
        f_dep = _pool.submit(depth_model.estimate, frame)
        detections, t = f_det.result()
        depth, timing["depth_ms"] = f_dep.result()
    else:
        detections, t = _detector.detect(frame)
        depth = None
        if depth_model:
            depth, timing["depth_ms"] = depth_model.estimate(frame)
    timing.update(t)
    tracks = _tracker.update(detections)

    # --- geometry: floor + unknown obstacles --------------------------------
    geo = None
    if depth is not None:
        t0 = time.perf_counter()
        geo = geometry.analyze(depth, _floor)
        depth = depth * geo["scale"]                 # raw model depth -> real metres
        timing["geometry_ms"] = (time.perf_counter() - t0) * 1000
        latest["depth"] = depth

    # --- objects with distance ----------------------------------------------
    objects = []
    live_ids = set()
    for t in tracks:
        x1, y1, x2, y2 = t.box
        box = [x1 / w, y1 / h, x2 / w, y2 / h]
        if geo is not None and _is_flat(geo, box):
            continue                           # shadow / reflection / rug - lies flat on the floor
        if t.label == "person" and box[1] > config.OWN_FEET_TOP and box[3] > 0.95:
            continue                           # only legs at the bottom of the picture = your OWN feet (phone tilted down)
        cx = (box[0] + box[2]) / 2
        dist = None
        if depth is not None:
            raw = object_distance(depth, box)
            if raw is not None:
                prev = _distances.get(t.id)
                a = config.DISTANCE_SMOOTHING
                dist = raw if prev is None else a * raw + (1 - a) * prev
                _distances[t.id] = dist
        live_ids.add(t.id)
        # size-based distance: a person filling the picture cannot be 2 m away
        size_d = _size_distance(t.label, box, w, h)
        eff = dist
        if size_d is not None:
            eff = size_d if eff is None else min(eff, size_d)
        # outdoors: where the object TOUCHES the ground + phone height = distance
        # (plain geometry; steadier than the depth model on a phone outdoors)
        contact_d = _contact_distance(box, w, h, geo) if _mode == "outdoor" else None
        if contact_d is not None and config.NAV_CLASSES.get(t.label, 1) >= 2:
            eff = contact_d if eff is None else min(eff, contact_d)
        a_l, a_r = _box_angles(box, w, h)
        objects.append({
            "size_m": round(size_d, 2) if size_d is not None else None,
            "dist_eff": round(eff, 2) if eff is not None else None,
            "angle_l": round(a_l, 1), "angle_r": round(a_r, 1),
            "id": t.id,
            "cls": t.label,                     # COCO name (label may be a spoken name like "bike")
            "label": config.SPEAK_NAMES.get(t.label, t.label),
            "conf": round(t.conf, 2),
            "priority": config.NAV_CLASSES.get(t.label, 1),
            "box": [round(v, 4) for v in box],
            "center_x": round(cx, 3),
            "height_ratio": round(box[3] - box[1], 3),
            "direction": direction_of(cx),
            "distance_m": round(dist, 1) if dist is not None else None,
            "visible": t.misses == 0,
        })
    for k in list(_distances):
        if k not in live_ids:
            del _distances[k]

    # most important first: priority, then nearest
    def sort_key(o):
        d = o["distance_m"] if o["distance_m"] is not None else 99 - o["height_ratio"] * 10
        return (-o["priority"], d)
    objects.sort(key=sort_key)

    # --- what is nearest in the walking corridor? ---------------------------
    path = None
    if geo:
        path = {"nearest_m": geo["path_nearest_m"], "label": None, "object_id": None,
                "xy": geo["path_nearest_xy"]}
        if geo["path_nearest_xy"]:
            px, py = geo["path_nearest_xy"]
            for o in objects:          # is that obstacle one of YOLO's objects?
                bx1, by1, bx2, by2 = o["box"]
                if bx1 <= px <= bx2 and by1 <= py <= by2:
                    path["label"] = o["label"]
                    path["object_id"] = o["id"]
                    break

    # --- doors (every Nth frame; remembered in between) ---------------------
    doors = []
    if _door is not None and _mode != "outdoor":         # Open Day final: outdoors the door model only costs speed
        # The door model runs in the BACKGROUND: start it every Nth frame, use
        # its answer when ready. The walking guidance never waits for it.
        _door_state["n"] += 1
        _door_state["age"] += 1
        job = _door_state["job"]
        if job is not None and job.done():
            try:
                (dets, timing["door_ms"]), (jh, jw) = job.result(), job.frame_size
                _door_state["doors"] = [{"conf": round(d["conf"], 2),
                                         "box": [round(d["box"][0] / jw, 4), round(d["box"][1] / jh, 4),
                                                 round(d["box"][2] / jw, 4), round(d["box"][3] / jh, 4)]}
                                        for d in dets]
                _door_state["age"] = 0
                _door_state["hist"] = (_door_state.get("hist", []) + [bool(dets)])[-config.DOOR_CONFIRM_OF:]
            except Exception as e:                          # never let doors break guidance
                print("[pipeline] door detector error:", e)
            _door_state["job"] = job = None
        if job is None and _door_state["n"] % config.DOOR_EVERY_N_FRAMES == 0:
            job = _door_pool.submit(_door.detect, frame.copy())
            job.frame_size = (h, w)
            _door_state["job"] = job
        # a door must be found in 2 of the last 3 door checks (false "Door ahead" fix)
        if _door_state["age"] <= config.DOOR_EVERY_N_FRAMES + 2 and \
                sum(_door_state.get("hist", [])) >= config.DOOR_CONFIRM:
            doors = list(_door_state["doors"])
    doors = _doors_from_yolo(objects, doors, path)

    # closed or open? A CLOSED door is one flat surface at one distance; an OPEN
    # doorway shows the room / corridor behind it (far away) in its middle.
    if depth is not None and geo is not None:
        for d in doors:
            d["closed"] = _flat_near(depth, d["box"], 0.5)
        geo["center_flat"] = _flat_near(depth, [0.3, 0.15, 0.7, 0.85], 0.7)
    _planner.lens = lens or "normal"
    _planner.fast = _cadence["sps"] >= config.FAST_STEPS_PER_S
    guidance = _planner.update(geo, objects, doors)

    # --- Part 8 step 5: stairs (background, like doors) + awareness -------------
    stairs_run = _stairs_step(frame, depth, geo, w, h, timing) if (_stairs is not None and _mode != "outdoor") else None
    guidance, notice = _aware.update(objects, geo, guidance, _mode, stairs_run, now)
    if _aware.stairs_raw and now - _aware.stairs_raw[1] < 2.0:
        _planner.last_steps_time = now          # stairs model sees steps: the planner knows you are at / on a staircase
    display = draw(frame, objects, depth, geo, timing, guidance, doors) if want_display else None
    result = {
        "width": w,
        "height": h,
        "mode": _mode,
        "lens": lens or "normal",
        "objects": objects,
        "doors": doors,
        "path": path,
        "headings": geo["headings"] if geo else None,
        "drop_nearest_m": geo["drop_nearest_m"] if geo else None,
        "floor": {k: geo[k] for k in ("floor_found", "camera_height_m", "camera_pitch_deg", "scale")} if geo else None,
        "timing": {k: round(v, 1) for k, v in timing.items()},
        "guidance": guidance,
        "notice": notice,                       # one-off sentence ("Busy road...", "Stairs ... up or down?")
        "stairs": _aware.stairs_state(),
    }
    return result, display


def _stairs_step(frame, depth, geo, w, h, timing):
    """Start the stairs model every Nth frame (between door runs); when an answer
    is ready return the list of stairs found (best first), else None."""
    st = _stairs_state
    st["n"] += 1
    out = None
    job = st["job"]
    if job is not None and job.done():
        try:
            dets, timing["stairs_ms"] = job.result()
            jh, jw = job.frame_size
            out = []
            for d in dets:
                b = [d["box"][0] / jw, d["box"][1] / jh, d["box"][2] / jw, d["box"][3] / jh]
                area = (b[2] - b[0]) * (b[3] - b[1])
                if area < config.STAIRS_MIN_AREA:
                    continue
                out.append(_stairs_info(b, d["conf"], area, depth, geo, w, h))
            out.sort(key=lambda s: -s["score"])
        except Exception as e:                          # never let stairs break guidance
            print("[pipeline] stairs detector error:", e)
            out = None
        st["job"] = job = None
    if job is None and st["n"] % config.STAIRS_EVERY_N_FRAMES == 1:
        job = _stairs_pool.submit(_stairs.detect, frame.copy())
        job.frame_size = (h, w)
        st["job"] = job
    return out


def _stairs_info(box, conf, area, depth, geo, w, h):
    """Where the stairs are (direction, distance) and - if depth can tell - up or down."""
    a_l, a_r = _box_angles(box, w, h)
    deg = (a_l + a_r) / 2
    dist = None
    if depth is not None:
        lower = [box[0], box[1] + 0.6 * (box[3] - box[1]), box[2], box[3]]    # nearest steps = bottom of the box
        dist = object_distance(depth, lower)
    contact = _contact_distance(box, w, h, geo)
    if contact is not None:
        dist = contact if dist is None else min(dist, contact)
    near = box[3] >= 0.97 or (dist is not None and dist <= config.STAIRS_NEAR_M)
    direction = None
    if geo is not None and geo.get("height_grid") is not None:
        hg = geo["height_grid"]
        gh, gw = hg.shape
        r = hg[int(box[1] * gh):max(int(box[3] * gh), int(box[1] * gh) + 1),
               int(box[0] * gw):max(int(box[2] * gw), int(box[0] * gw) + 1)]
        r = r[np.isfinite(r)]
        if r.size >= 20:
            # steps going DOWN lie below the floor (a railing can stick up, but nothing
            # of a downward flight lies above); steps going UP rise above it
            if np.percentile(r, 25) < -config.STAIRS_DIR_M:
                direction = "down"
            elif np.percentile(r, 50) > config.STAIRS_DIR_M:
                direction = "up"
    return {"box": [round(v, 3) for v in box], "conf": round(conf, 2), "deg": round(deg, 1),
            "side": "ahead" if abs(deg) <= config.STAIRS_AHEAD_DEG else ("on your left" if deg < 0 else "on your right"),
            "dist_m": round(dist, 1) if dist is not None else None, "near": bool(near), "dir": direction,
            "score": conf * (area ** 0.5)}


def _focal(w, h):
    return (max(w, h) / 2) / math.tan(math.radians(geometry.get_fov()) / 2)


def _size_distance(label, box, w, h):
    """Distance from apparent size (pinhole camera): d = f * real_height / height_in_pixels."""
    H = config.SIZE_HEIGHTS_M.get(label)
    if H is None:
        return None
    f = _focal(w, h)
    bh = max((box[3] - box[1]) * h, 1.0)
    d = f * H / bh
    W = config.SIZE_WIDTHS_M.get(label)
    if W:
        d = min(d, f * W / max((box[2] - box[0]) * w, 1.0))
    if box[1] < 0.02 and box[3] > 0.98:              # cut off at top AND bottom: right in front of you
        d = min(d, config.CUT_BOTH_ENDS_M)
    return d


def _flat_near(depth, box, need):
    """True if the middle half of `box` (normalised) is ONE surface closer than
    DOOR_NEAR_M: at least `need` of its pixels lie within ~0.35 m of their median."""
    dh, dw = depth.shape
    x1, y1, x2, y2 = box
    cx, cy, hw, hh = (x1 + x2) / 2, (y1 + y2) / 2, (x2 - x1) / 4, (y2 - y1) / 4
    r = depth[max(0, int((cy - hh) * dh)):max(1, int((cy + hh) * dh)),
              max(0, int((cx - hw) * dw)):max(1, int((cx + hw) * dw))]
    if r.size < 20:
        return False
    med = float(np.median(r))
    tol = max(0.35, 0.15 * med)
    return med < config.DOOR_NEAR_M and float(np.mean(np.abs(r - med) < tol)) >= need


def _contact_distance(box, w, h, geo):
    """Distance along the ground to where the box's bottom edge touches it.
    Needs the floor (for phone height and tilt) and a box whose bottom is
    visible (not cut off by the picture edge)."""
    if geo is None or not geo.get("floor_found") or box[3] > 0.97:
        return None
    f = _focal(w, h)
    below = math.radians(geo["camera_pitch_deg"]) + math.atan((box[3] - 0.5) * h / f)
    if below < math.radians(3):                       # at / above the horizon: can't tell
        return None
    return geo["camera_height_m"] / math.tan(below)


def _box_angles(box, w, h):
    """Left/right edge of the box as walking directions (degrees, - = left)."""
    f = _focal(w, h)
    to_deg = lambda x: math.degrees(math.atan((x - 0.5) * w / f))
    return to_deg(box[0]), to_deg(box[2])


def _is_flat(geo, box):
    """True if the box is mostly floor (nothing sticks up) - e.g. YOLO saw a
    'person' in your own shadow."""
    fm = geo["floor_mask"]
    fh, fw = fm.shape
    r = fm[int(box[1] * fh):max(int(box[3] * fh), int(box[1] * fh) + 1),
           int(box[0] * fw):max(int(box[2] * fw), int(box[0] * fw) + 1)]
    return r.size > 0 and r.mean() > config.FLAT_OBJECT_FLOOR_FRACTION


# ---------------------------------------------------------------------------
# Laptop viewer picture: camera + boxes on the left, depth map on the right
# ---------------------------------------------------------------------------
_COLORS = {3: (60, 80, 240), 2: (40, 175, 230), 1: (200, 220, 235)}


_URGENCY_COLORS = {0: (90, 190, 90), 1: (200, 200, 200), 2: (40, 175, 230), 3: (60, 60, 235)}


def _doors_from_yolo(objects, doors, path):
    """YOLO (COCO) has no 'door' class and sometimes calls a door a
    'refrigerator'. When the door model sees a door in the same place, use the
    right name so the voice says 'Door', not 'Refrigerator'."""
    if not config.DOOR_FROM_FRIDGE or not doors:
        return doors
    for o in objects:
        if o.get("cls", o["label"]) == "refrigerator" and any(_overlap(o["box"], d["box"]) > 0.4 for d in doors):
            o["label"] = "door"
            if path and path.get("object_id") == o["id"]:
                path["label"] = "door"
    return doors


def _overlap(a, b):
    """Fraction of box a covered by box b."""
    iw = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    ih = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    area = max(1e-6, (a[2] - a[0]) * (a[3] - a[1]))
    return iw * ih / area


def draw(frame, objects, depth, geo, timing, guidance=None, doors=None):
    cam = frame.copy()
    h, w = cam.shape[:2]
    font = max(0.45, min(h, w) / 800)
    thick = max(2, round(min(h, w) / 300))
    for o in objects:
        x1, y1, x2, y2 = (int(o["box"][0] * w), int(o["box"][1] * h),
                          int(o["box"][2] * w), int(o["box"][3] * h))
        color = _COLORS[o["priority"]]
        cv2.rectangle(cam, (x1, y1), (x2, y2), color, thick if o["visible"] else 1)
        dist = f" {o['distance_m']:.1f}m" if o["distance_m"] is not None else ""
        text = f"{o['label']}{dist}"
        (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, font, 1)
        ty = max(y1, th + 6)
        cv2.rectangle(cam, (x1, ty - th - 6), (x1 + tw + 6, ty), color, -1)
        cv2.putText(cam, text, (x1 + 3, ty - 4), cv2.FONT_HERSHEY_SIMPLEX, font, (20, 20, 20), 1, cv2.LINE_AA)
    for d in (doors or []):
        x1, y1, x2, y2 = (int(d["box"][0] * w), int(d["box"][1] * h), int(d["box"][2] * w), int(d["box"][3] * h))
        cv2.rectangle(cam, (x1, y1), (x2, y2), (230, 120, 255), thick)
        cv2.putText(cam, f"door {d['conf']:.2f}", (x1 + 3, max(y1 + 18, 18)), cv2.FONT_HERSHEY_SIMPLEX, font,
                    (230, 120, 255), 2, cv2.LINE_AA)
    info = f"YOLO {timing.get('infer_ms', 0):.0f}ms"
    if "depth_ms" in timing:
        info += f"  depth {timing['depth_ms']:.0f}ms"
    cv2.putText(cam, info, (8, h - 10), cv2.FONT_HERSHEY_SIMPLEX, font, (0, 255, 0), 2, cv2.LINE_AA)
    if guidance:
        col = _URGENCY_COLORS[guidance["urgency"]]
        cv2.rectangle(cam, (0, 0), (w, 34), (30, 22, 16), -1)
        cv2.putText(cam, guidance["say"], (8, 24), cv2.FONT_HERSHEY_SIMPLEX, font * 1.05, col, 2, cv2.LINE_AA)
    if depth is None:
        return cam

    # depth panel, same size as the camera picture
    dep = colorize(cv2.resize(depth, (w, h), interpolation=cv2.INTER_NEAREST))
    if geo:
        om = cv2.resize(geo["obstacle_mask"].astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST) > 0
        fm = cv2.resize(geo["floor_mask"].astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST) > 0
        dep[fm] = (0.55 * dep[fm] + 0.45 * np.array([90, 170, 60])).astype(np.uint8)    # floor = green tint
        dep[om] = (0.45 * dep[om] + 0.55 * np.array([40, 40, 230])).astype(np.uint8)    # obstacle = red tint
        if geo["path_nearest_xy"]:
            px, py = int(geo["path_nearest_xy"][0] * w), int(geo["path_nearest_xy"][1] * h)
            cv2.drawMarker(dep, (px, py), (255, 255, 255), cv2.MARKER_CROSS, 22, 3)
        # direction fan: one line per walking direction, length = free distance
        import math
        base = (w // 2, h - 6)
        for hd in geo["headings"]:
            frac = min(hd["clear_m"], 4.0) / 4.0
            a = math.radians(hd["deg"])
            L = int(frac * h * 0.45)
            end = (int(base[0] + L * math.sin(a) * 2.2), int(base[1] - L * math.cos(a)))
            c = (90, 200, 90) if hd["clear_m"] >= config.STEER_DISTANCE_M else (
                (40, 175, 230) if hd["clear_m"] >= config.STOP_DISTANCE_M else (60, 60, 235))
            chosen = guidance and guidance.get("heading_deg") == hd["deg"] and hd["deg"] != 0
            cv2.line(dep, base, end, (255, 255, 255) if chosen else c, 6 if chosen else 3, cv2.LINE_AA)
        lines = [f"floor {'OK' if geo['floor_found'] else 'not seen'}  tilt {geo['camera_pitch_deg']:.0f}deg"
                 f"  scale x{geo['scale']:.2f}",
                 f"path: {geo['path_nearest_m']:.1f} m" if geo["path_nearest_m"] is not None else "path: clear"]
        if geo.get("drop_nearest_m") is not None:
            lines.append(f"DROP / STEPS DOWN {geo['drop_nearest_m']:.1f} m")
        if geo.get("step_up_m") is not None:
            lines.append(f"STEPS UP {geo['step_up_m']:.1f} m")
        for i, txt in enumerate(lines):
            cv2.putText(dep, txt, (8, 22 + i * 24), cv2.FONT_HERSHEY_SIMPLEX, font, (255, 255, 255), 2, cv2.LINE_AA)
    return np.hstack([cam, dep])
