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
YOLO_THREADS = 4          # measured best on Namitha's i5-1235U (tools\tune_speed.py)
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
# Classes that are only trusted at the low threshold above when the box
# reaches the bottom of the picture (= right in front of you). Elsewhere they
# need STRICT confidence. (Testing: a folding desk across the room was called
# "bed" at 0.3-0.4.)
NEAR_ONLY_CLASSES = {"bed": 0.55, "dining table": 0.50, "couch": 0.45}
NEAR_BOTTOM_FRACTION = 0.85
PERSON_MAX_ASPECT = 1.3     # "person" boxes wider than 1.3x their height = shadow/reflection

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
PHONE_HEIGHT_M = 1.08         # floor -> phone height while walking (measured with tape: 1.08 m)
SCALE_SMOOTHING = 0.15        # how fast the auto-scale adapts (small = steady)
# A "floor" whose correction falls outside this range is NOT the floor (e.g. a
# desk top or bed seen from close up gave x1.55) -> ignored, last good value kept.
# Range from testing on your house: real floors needed x0.41 - x0.65 indoors.
SCALE_LIMITS = {"indoor": (0.30, 0.80), "outdoor": (0.15, 0.60)}   # outdoor (VKITTI car-camera model) measured 0.22-0.28 on a phone

# Manual multiplier, used as the starting value (and as the only correction
# when AUTO_SCALE_FROM_FLOOR = False). Tape-measure test: app says 2.4 m,
# real 2.0 m -> 2.0 / 2.4 = 0.83
DEPTH_SCALE = {"indoor": 0.47, "outdoor": 0.25}   # indoor: average of the tape-photo tests

# Run YOLO and depth at the same time? Only faster if their thread counts are
# split so they don't fight over the CPU (tools\\tune_speed.py decides).
RUN_MODELS_IN_PARALLEL = True

# Object distance = this percentile of the depth pixels inside its box
# (low = nearest part of the object, ignores the wall behind it)
OBJECT_DEPTH_PERCENTILE = 25
DISTANCE_SMOOTHING = 0.4      # 0-1, how fast a tracked object's distance follows new readings

# Camera geometry (used to find the floor). Phone main camera, 16:9 video:
CAMERA_FOV_LONG_DEG = 65.0    # field of view along the LONG side of the picture (normal 1x phone lens / webcam)
# The phone tells us which lens it uses ("X-Lens" header). The 0.5x ultra-wide
# lens sees much more to the sides - better for walking (walls, gaps, people
# coming from the side) and closer to the wide camera planned for the glasses.
LENS_FOV_LONG_DEG = {"normal": 65.0, "wide": 100.0}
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
PATH_HALF_WIDTH_M = 0.30      # your walking corridor = 60 cm wide (shoulders + margin)
MIN_OBSTACLE_POINTS = 6       # ignore tiny specks of noise

# Drop-offs (stairs down, steps, holes): surface this far BELOW the floor
DROP_MIN_DEPTH_M = 0.25       # (0.15 gave false alarms from shiny-tile reflections)
DROP_RANGE_M = 2.5
MIN_DROP_POINTS = 12
DROP_MIN_COVERAGE = 4          # must cover 4 of 6 slices of your walking width
DROP_CONFIRM_FRAMES = 3        # ...in 3 of the last 4 frames (reflections flicker, stairs stay)
DROP_BEYOND_CHECK_M = 1.5      # reflection check: floor reappearing within this distance past the edge
DEEP_DROP_M = 0.5              # a drop this deep = a real flight of stairs -> 2 of 4 frames is enough
DEEP_DROP_CONFIRM_FRAMES = 2
HAZARD_HOLD_S = 2.5            # once "Stop. Steps" is said, keep it at least this long
# Outdoors, broken footpath slabs gave a stream of false "Step ahead" warnings.
# A step must be seen in this many of the last 4 frames, and be this high:
STEP_CONFIRM_FRAMES = {"indoor": 1, "outdoor": 3}
STEP_MIN_HEIGHT_M = {"indoor": 0.12, "outdoor": 0.15}
STEP_MAX_HEIGHT_M = 0.35       # nearest thing ahead lower than this + full width = steps up
# A detected object whose box is mostly flat floor (a shadow, a reflection,
# a rug) is not a real obstacle -> ignored
FLAT_OBJECT_FLOOR_FRACTION = 0.75

# Walking directions the planner considers (degrees, - = left, + = right).
# A portrait phone camera only sees about +-19 deg, so we stay inside that.
HEADINGS_DEG = [-18, -12, -6, 0, 6, 12, 18]            # phone held upright: sees only about +-19 deg
HEADINGS_DEG_LANDSCAPE = [-30, -20, -10, 0, 10, 20, 30]  # phone held sideways: sees about +-32 deg

# Viewer colouring
DEPTH_VIEW_MAX_M = 6.0

# ---------------------------------------------------------------------------
# Part 4 - Free-space planner ("keep going / slightly left / turn right / stop")
# ---------------------------------------------------------------------------
STEER_DISTANCE_M = 2.5      # obstacle in your path closer than this -> start steering
                            # (decide early: when close, the narrow camera can't see the gaps)
STOP_DISTANCE_M = 0.9       # closer than this -> "Stop"
DROP_STOP_M = 2.0           # stairs / drop-off closer than this -> "Stop. Steps ahead"
                            # (the first step down is hidden from above, so it is seen ~0.5 m late)
MIN_FREE_M = 1.2            # a direction must be free at least this far to suggest it
BETTER_BY_M = 0.5           # ...and reach at least this far past the obstacle ahead
SLIGHT_MAX_DEG = 12         # up to 12 deg = "slightly left/right", beyond = "turn"
TURN_PENALTY_PER_DEG = 0.03 # prefer small turns (1 deg costs 3 cm of free space)
SIDE_STICKINESS_M = 0.8     # keep the same side unless the other is clearly better
CONFIRM_FRAMES = 2          # a new (non-danger) instruction must repeat this often
SIDE_MEMORY_S = 4.0
# Narrow gaps (between a bed and a chair, a doorway...): if the normal 60 cm
# corridor is blocked but a slim corridor straight through is clear, say
# "Narrow gap, go straight slowly" instead of "Stop".
NARROW_HALF_WIDTH_M = 0.17
NARROW_MIN_CLEAR_M = 1.5         # remember "go left/right" this long once the gap is out of view

# ---------------------------------------------------------------------------
# Part 5 - Voice + listen-only mode
# ---------------------------------------------------------------------------
# Most voice rules (when to speak, how often to repeat) live in web/voice.js,
# because the phone does the talking. These are the server-side bits.
LISTEN_WAIT_S = 2.5          # how long /api/latest waits for a new result (long-poll)

# ---------------------------------------------------------------------------
# Part 8 (step 1) - Connection: survive a weak link (tunnel / mobile data)
# ---------------------------------------------------------------------------
# One slow or lost picture used to make the phone shout "Laptop not reachable".
# Now: a picture that gets no answer within NET_TIMEOUT_MS is simply dropped and
# the next one is sent. Only several failures in a row = "Connection lost".
NET_TIMEOUT_MS = 4000          # give up on one picture after 4 s (then send a fresh one)
NET_LOST_AFTER_FAILS = 3       # this many failures in a row ...
NET_LOST_AFTER_S = 6           # ... or no answer at all for this long -> "Connection lost. Stop walking"
NET_WEAK_RTT_MS = 1500         # answers slower than this (on average) -> "Signal weak"
NET_GOOD_RTT_MS = 1000         # faster than this again -> back to normal pictures
# On a slow link the phone sends smaller pictures (fewer bytes to upload).
# The AI still works: YOLO and depth resize every picture anyway.
LOW_FRAME_MAX_SIDE = 480
LOW_JPEG_QUALITY = 0.55
OPENCV_FRAME_MAX_SIDE = PHONE_FRAME_MAX_SIDE   # shrink WiFi-camera frames like phone frames

# ---------------------------------------------------------------------------
# Part 6 - Outdoor route setup (OpenRouteService)
# ---------------------------------------------------------------------------
ORS_KEY_FILE = ROOT_DIR / "ors_key.txt"     # your OpenRouteService key (never committed)
PLACES_FILE = ROOT_DIR / "data" / "places.json"   # saved places ("Main gate", "Library"...)
ORS_TIMEOUT_S = 6
ORS_COUNTRY = "IN"            # search only inside India
SEARCH_RADIUS_KM = 15         # search places within this distance of you (walking range + margin)
ROUTE_SNAP_RADIUS_M = 350     # how far from a footpath your GPS point may be
ARRIVED_RADIUS_M = 15         # closer than this = "you are already there"
GPS_MAX_ACCURACY_M = 40       # don't plan a route from a GPS fix worse than this
DIRECT_MAX_M = 300            # place closer than this AND the map route is a big detour ->
DETOUR_FACTOR = 2.5           #   guide straight towards it (paths inside campuses/complexes are often not on the map)
WALK_MAX_KM = 3.0             # search results farther than this are never auto-chosen

# ---------------------------------------------------------------------------
# Part 7 - Navigation, recorded paths, map search
# ---------------------------------------------------------------------------
OSM_SEARCH_RADIUS_M = 2500    # OpenStreetMap search (Overpass) looks this far around you
OVERPASS_TIMEOUT_S = 8        # OpenStreetMap search gives up after this (then normal search is used)
OSM_MIN_SCORE = 0.34          # how well the words must match a place name (0..1)
PATHS_FILE = ROOT_DIR / "data" / "paths.json"   # recorded paths ("Record a path")
PATH_MIN_STEP_M = 3           # keep a recorded GPS point every 3 m
PATH_MIN_LENGTH_M = 15        # shorter recordings are rejected
PATH_TURN_DEG = 35            # direction change that counts as a turn on a recorded path
PATH_MAX_ACC_M = 25           # GPS points worse than +-25 m are not recorded (too fuzzy)
PATH_GOOD_ACC_M = 10          # recording quality: median GPS accuracy <= 10 m = good
PATH_OK_ACC_M = 20            #                                         <= 20 m = ok, worse = weak
PATH_SIMPLIFY_M = 4           # ignore wiggles smaller than this (GPS wobble) when finding turns

# Door detection ("Door ahead. Open the door to continue")
DOOR_DETECTION = True         # set False to switch it off completely
DOOR_MODEL = MODELS_DIR / "door.onnx"   # YOLO-World / YOLOE exported with the class "door"
DOOR_CONF = 0.30              # minimum confidence for a door
DOOR_EVERY_N_FRAMES = 3       # run the door model on every 3rd frame (saves time)
DOOR_NEAR_M = 2.5             # only doors closer than this matter
DOOR_MIN_HEIGHT = 0.45        # door box must fill this much of the picture height (it's close)
DOOR_FROM_FRIDGE = True       # YOLO calls wooden doors 'refrigerator' - rename it when the door model sees a door there
DOOR_THREADS = 2              # door model runs in the BACKGROUND with its own threads (no stutter)
DOOR_REPEAT_S = 20            # don't repeat the door message for the same door within 20 s

# Safety net from YOLO itself (Part 7 fix): people/vehicles in your path block it
# even when the depth model misjudges them (it underestimates things very close
# to the camera, especially outdoors). Typical real heights in metres, used to
# estimate distance from how big the object looks.
SIZE_HEIGHTS_M = {"person": 1.6, "car": 1.5, "bus": 3.0, "truck": 3.0, "motorcycle": 1.1,
                  "bicycle": 1.0, "dog": 0.55, "cow": 1.4, "horse": 1.6}
SIZE_WIDTHS_M = {"person": 0.5}
CUT_BOTH_ENDS_M = 0.7        # box cut off at top AND bottom = right in front of you
OBJECT_BLOCK_MARGIN_DEG = 6  # an object also blocks directions this close to its edges
