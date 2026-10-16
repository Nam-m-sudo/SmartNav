"""
SmartNav - central settings.

Every tunable number for the whole project lives here, so you never have to
hunt through the code to change behaviour. Later parts will add their own
sections (detection, depth, planner, navigation) to this same file.
"""

import os
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
ROOT_DIR = Path(__file__).resolve().parent.parent      # ...\SmartNav
WEB_DIR = ROOT_DIR / "web"                             # phone page files
MODELS_DIR = ROOT_DIR / "models"                       # .onnx / .pth files
LOGS_DIR = ROOT_DIR / "logs"                           # per-session CSV logs
CERT_DIR = ROOT_DIR / "certs"                          # auto-made HTTPS certificate

# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------
HOST = "0.0.0.0"          # listen on every network card (so the phone can reach it)
PORT = int(os.environ.get("SMARTNAV_PORT", 5000))

# Phones only allow camera / microphone / GPS on HTTPS pages.
# True  -> server makes its own certificate and serves https://<laptop-ip>:5000
#          (best for same-WiFi testing; lowest delay)
# False -> plain http (use this only together with a tunnel such as cloudflared)
USE_HTTPS = os.environ.get("SMARTNAV_HTTPS", "1") != "0"

# ---------------------------------------------------------------------------
# Camera source  (swappable - phone today, WiFi glasses camera later)
# ---------------------------------------------------------------------------
# "phone"  -> frames are pushed by the phone web page (default)
# "opencv" -> server pulls frames itself from CAMERA_URL below
#             (laptop webcam index like 0, or a stream URL from a WiFi camera,
#              e.g. "http://192.168.1.50:8080/video")
CAMERA_SOURCE = os.environ.get("SMARTNAV_SOURCE", "phone")
CAMERA_URL = os.environ.get("SMARTNAV_CAMERA_URL", "0")

# ---------------------------------------------------------------------------
# Frames sent by the phone
# ---------------------------------------------------------------------------
# The phone shrinks each frame so its LONGEST side is this many pixels before
# sending (works for both portrait and landscape). 640 is what YOLO works at,
# so sending bigger only wastes upload time.
PHONE_FRAME_MAX_SIDE = 640
PHONE_JPEG_QUALITY = 0.7          # 0.0-1.0; 0.7 = small file, still sharp enough
MAX_UPLOAD_BYTES = 2 * 1024 * 1024  # reject anything bigger than 2 MB

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
SAVE_SESSION_LOG = True           # write logs/session_*.csv (latency numbers for the report)
STATS_WINDOW = 60                 # how many recent frames the live averages use

# ---------------------------------------------------------------------------
# Part 2 - Object detection (YOLOv8s by default, ONNX)
# ---------------------------------------------------------------------------
# Which YOLO file to use (must be in the models folder):
#   "yolov8n.onnx" - nano:  fastest, good enough for most indoor scenes (default)
#   "yolov8s.onnx" - small: noticeably more accurate (finds more, fewer mistakes),
#                    about 2-3x slower. Make it with tools\export_yolo.py
YOLO_MODEL = MODELS_DIR / os.environ.get("SMARTNAV_YOLO", "yolov8s.onnx")
if not YOLO_MODEL.exists() and (MODELS_DIR / "yolov8n.onnx").exists():
    YOLO_MODEL = MODELS_DIR / "yolov8n.onnx"      # fall back to nano if small isn't there
# CPU threads for each AI model. 0 = let ONNX Runtime decide.
# Run  python tools\\tune_speed.py  once - it measures your laptop and tells
# you the best values to put here.
YOLO_THREADS = 4
DEPTH_THREADS = 6

# Minimum confidence for a detection to count at all. Lower = catches more
# (safer for a blind user) but more false alarms. Per-class overrides below.
CONF_THRESHOLD = 0.40
NMS_IOU = 0.45                      # overlap above which two boxes = the same object

# Which COCO classes matter for walking, and how important they are.
#   3 = moves / can hurt you (people, vehicles, animals)
#   2 = large fixed obstacle you can walk into
#   1 = small item (only useful indoors, e.g. bottle on a table)
# Anything NOT listed is ignored. (Walls, doors, poles, steps are not YOLO
# classes - Depth Anything in Part 3 catches those as "unknown obstacle".)
NAV_CLASSES = {
    "person": 3, "bicycle": 3, "car": 3, "motorcycle": 3, "bus": 3, "truck": 3,
    "train": 3, "dog": 3, "cat": 3, "cow": 3, "horse": 3, "sheep": 3,
    "traffic light": 2, "fire hydrant": 2, "stop sign": 2, "parking meter": 2,
    "bench": 2, "chair": 2, "couch": 2, "potted plant": 2, "bed": 2,
    "dining table": 2, "toilet": 2, "tv": 2, "refrigerator": 2, "sink": 2,
    "suitcase": 2, "umbrella": 2,
    "backpack": 1, "handbag": 1, "bottle": 1, "laptop": 1,
}
# NOTE: "book" was removed after testing on real room photos - YOLOv8n
# "sees" dozens of low-confidence books on every bookshelf, which would make
# the voice chatter. A bookshelf is caught as an obstacle by depth (Part 3).
# Per-class thresholds (tuned on real room photos):
#  - big furniture is reported more easily: walking into a bed is worse than
#    a false "bed" warning, and YOLO is often unsure about partly-visible beds
#  - classes YOLO often confuses need more confidence
CLASS_CONF_OVERRIDES = {
    "bed": 0.30, "chair": 0.30, "couch": 0.30, "dining table": 0.30, "bench": 0.30,
    "traffic light": 0.50, "stop sign": 0.55, "umbrella": 0.50,
    "tv": 0.50, "sink": 0.50,
}
# When one object gets split into several boxes (e.g. an office chair seen as
# "back" + "seat" + "arm"), boxes of the SAME class that overlap by at least
# this fraction of the smaller box are merged into one box covering both.
# (Safe for navigation: two touching chairs merged = still one blocked area.)
SAME_CLASS_MERGE = 0.30

# Tracking: smooths flicker between frames
TRACK_IOU_MATCH = 0.30      # box overlap needed to say "same object as last frame"
TRACK_CONFIRM_HITS = 2      # must be seen in this many frames before we report it
TRACK_MAX_MISSES = 3        # keep reporting a briefly-hidden object for this many frames
TRACK_SMOOTHING = 0.5       # 0-1, how much the box follows the new position (1 = no smoothing)

# Direction zones (fraction of frame width) - same 5 zones as the old prototype
DIRECTION_ZONES = [
    (0.35, "left"), (0.45, "slightly left"), (0.55, "ahead"),
    (0.65, "slightly right"), (1.01, "right"),
]

# ---------------------------------------------------------------------------
# Part 3 - Depth (Depth Anything V2 metric, ViT-Small, ONNX)
# ---------------------------------------------------------------------------
DEPTH_ENABLED = True
# "indoor" (Hypersim model, up to 20 m) or "outdoor" (Virtual KITTI model, up to 80 m)
DEPTH_MODE = os.environ.get("SMARTNAV_MODE", "indoor")
DEPTH_MODELS = {
    "indoor": MODELS_DIR / "depth_indoor.onnx",
    "outdoor": MODELS_DIR / "depth_outdoor.onnx",
}
# AUTO-CALIBRATION (recommended): the model gets the overall SIZE of the scene
# wrong on a phone camera (testing on room photos: everything ~1.6x too far).
# But we KNOW how high the phone is held, so the floor acts as a ruler:
#   real scale = PHONE_HEIGHT_M / (floor distance the model sees below the camera)
AUTO_SCALE_FROM_FLOOR = True
PHONE_HEIGHT_M = 1.30         # floor -> phone height while walking (measure yours!)
SCALE_SMOOTHING = 0.15        # how fast the auto-scale adapts (small = steady)
SCALE_LIMITS = (0.3, 2.5)     # never trust a correction outside this range

# Manual multiplier, used as the starting value (and as the only correction
# when AUTO_SCALE_FROM_FLOOR = False). Tape-measure test: app says 2.4 m,
# real 2.0 m -> 2.0 / 2.4 = 0.83
DEPTH_SCALE = {"indoor": 0.6, "outdoor": 1.0}

# Run YOLO and depth at the same time? Only faster if their thread counts are
# split so they don't fight over the CPU (tools\\tune_speed.py decides).
RUN_MODELS_IN_PARALLEL = True

# Object distance = this percentile of the depth pixels inside its box
# (low = nearest part of the object, ignores the wall behind it)
OBJECT_DEPTH_PERCENTILE = 25
DISTANCE_SMOOTHING = 0.4      # 0-1, how fast a tracked object's distance follows new readings

# Camera geometry (used to find the floor). Phone main camera, 16:9 video:
CAMERA_FOV_LONG_DEG = 65.0    # field of view along the LONG side of the picture
# (when the floor can't be seen, PHONE_HEIGHT_M and a level phone are assumed)

# Floor finding (RANSAC plane fit)
GEOMETRY_STEP = 4             # use every 4th depth pixel (speed)
FLOOR_SEARCH_FRACTION = 0.5   # look for the floor in the lower half of the picture
FLOOR_MAX_RANGE_M = 6.0
FLOOR_MAX_TILT_DEG = 40       # floor normal may tilt this much (phone pointing down)
FLOOR_INLIER_M = 0.05         # points within 5 cm of the plane count as floor
FLOOR_MIN_INLIER_FRACTION = 0.15   # narrow corridors show only a strip of floor
FLOOR_MIN_POINTS = 60
FLOOR_RANSAC_ITERS = 80
FLOOR_SMOOTHING = 0.3

# What counts as an obstacle
OBSTACLE_MIN_HEIGHT_M = 0.12  # sticks up at least 12 cm from the floor (a bottle, a step)
OBSTACLE_MAX_HEIGHT_M = 2.0   # ignore the ceiling, fans, things above your head
OBSTACLE_RANGE_M = 6.0        # ignore anything further than this
PATH_HALF_WIDTH_M = 0.35      # your walking corridor = 70 cm wide
MIN_OBSTACLE_POINTS = 6       # ignore tiny specks of noise

# Direction slices for the planner (Part 4)
SECTOR_COUNT = 7
SECTOR_SPAN_DEG = 70

# Viewer colouring
DEPTH_VIEW_MAX_M = 6.0
