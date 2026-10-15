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
