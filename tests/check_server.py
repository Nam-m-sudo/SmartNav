"""
Laptop-only self-test: pretends to be the phone and sends 30 test frames.
Run it while the server is running (in a second Command Prompt):

    venv\\Scripts\\activate
    python tests\\check_server.py
"""

import json
import ssl
import statistics
import sys
import time
import urllib.request

import cv2
import numpy as np

URL = sys.argv[1] if len(sys.argv) > 1 else "https://localhost:5000"
ctx = ssl._create_unverified_context()   # our certificate is self-made


def call(path, data=None):
    req = urllib.request.Request(URL + path, data=data,
                                 headers={"Content-Type": "image/jpeg"} if data else {})
    with urllib.request.urlopen(req, context=ctx, timeout=10) as r:
        return json.loads(r.read())


print("Health:", call("/api/health"))

times = []
for i in range(30):
    img = np.full((480, 640, 3), 90, np.uint8)
    cv2.circle(img, (40 + i * 18, 240), 50, (40, 160, 230), -1)
    ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 70])
    t0 = time.perf_counter()
    res = call("/api/frame", jpg.tobytes())
    times.append((time.perf_counter() - t0) * 1000)
    assert res["ok"], res

print(f"Sent 30 frames. Round trip: avg {statistics.mean(times):.1f} ms, "
      f"max {max(times):.1f} ms")
print("Server stats:", call("/api/stats"))
latest = call("/api/latest?after=0")
assert latest["result"] is not None, latest
print("Listen-only endpoint OK, says:", (latest["result"].get("guidance") or {}).get("say"))
print("\nPASS - server is working. Now try the phone.")
