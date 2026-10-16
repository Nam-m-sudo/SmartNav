"""
SmartNav server - the "brain" that runs on the laptop.

Start it with:   python server\\app.py      (or double-click start_server.bat)

Then on the phone (same WiFi) open the https://... address it prints.
On the laptop open  https://localhost:5000/viewer  to watch what the phone sees.
"""

import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# make "import config" etc. work no matter which folder you start from
sys.path.insert(0, str(Path(__file__).resolve().parent))

from flask import Flask, Response, jsonify, request, send_from_directory  # noqa: E402

import config            # noqa: E402
import pipeline          # noqa: E402
from camera_sources import FrameHub, OpenCVSource, decode_jpeg  # noqa: E402
from stats import Stats  # noqa: E402

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = config.MAX_UPLOAD_BYTES

hub = FrameHub()
stats = Stats()
# ONE permanent worker thread does all the processing:
#  - only one frame is processed at a time (the AI models share the CPU)
#  - the same thread is reused, so OpenCV / the AI models do not pay a
#    start-up cost on every request (that cost ~30 ms per new thread).
worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pipeline")


def _process_and_publish(frame, source_name):
    result, display = pipeline.process(frame, want_display=hub.viewers > 0)
    frame_id = hub.publish(frame, source_name, display)
    return result, frame_id


def handle_frame(frame, source_name, upload_bytes=0, round_trip_ms=None):
    t0 = time.perf_counter()
    result, frame_id = worker.submit(_process_and_publish, frame, source_name).result()
    server_ms = (time.perf_counter() - t0) * 1000
    h, w = frame.shape[:2]
    stats.record(frame_id, source_name, w, h, upload_bytes, server_ms, round_trip_ms)
    result.update({"frame_id": frame_id, "server_ms": round(server_ms, 1)})
    return result


# ---------------------------------------------------------------------------
# Phone page
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    return send_from_directory(config.WEB_DIR, "index.html")


@app.route("/viewer")
def viewer():
    return send_from_directory(config.WEB_DIR, "viewer.html")


@app.route("/web/<path:filename>")
def web_files(filename):
    resp = send_from_directory(config.WEB_DIR, filename)
    resp.headers["Cache-Control"] = "no-store"   # always get the newest version after an update
    return resp


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
@app.route("/api/health")
def health():
    return jsonify({"ok": True, "source": config.CAMERA_SOURCE, "time": time.time()})


@app.route("/api/config")
def phone_config():
    """Settings the phone page needs (so they are only defined in config.py)."""
    return jsonify({
        "frame_max_side": config.PHONE_FRAME_MAX_SIDE,
        "jpeg_quality": config.PHONE_JPEG_QUALITY,
    })


@app.route("/api/frame", methods=["POST"])
def receive_frame():
    """The phone sends one JPEG here, waits for the answer, then sends the next."""
    data = request.get_data()
    frame = decode_jpeg(data)
    if frame is None:
        return jsonify({"ok": False, "error": "could not decode image"}), 400
    try:
        rtt = float(request.headers.get("X-Round-Trip-Ms", "0")) or None
    except ValueError:
        rtt = None
    result = handle_frame(frame, "phone", len(data), rtt)
    result["ok"] = True
    return jsonify(result)


@app.route("/api/stats")
def get_stats():
    s = stats.summary()
    s["source"] = hub.source_name
    s["mode"] = pipeline.get_mode()
    s["depth_panel"] = pipeline.latest.get("depth") is not None
    return jsonify(s)


@app.route("/api/mode", methods=["GET", "POST"])
def mode():
    """GET -> current mode. POST {"mode": "indoor"|"outdoor"} -> switch depth model."""
    if request.method == "POST":
        wanted = (request.get_json(silent=True) or {}).get("mode", "")
        worker.submit(pipeline.set_mode, wanted).result()
    return jsonify({"mode": pipeline.get_mode()})


@app.route("/api/depth_at")
def depth_at():
    """Distance at one point of the latest frame (x, y from 0 to 1) - used by the
    viewer's click-to-measure, handy for the tape-measure calibration."""
    depth = pipeline.latest.get("depth")
    if depth is None:
        return jsonify({"ok": False, "error": "no depth yet"})
    x = min(max(float(request.args.get("x", 0.5)), 0), 1)
    y = min(max(float(request.args.get("y", 0.5)), 0), 1)
    h, w = depth.shape
    r, c = int(y * (h - 1)), int(x * (w - 1))
    patch = depth[max(r - 2, 0):r + 3, max(c - 2, 0):c + 3]     # small 5x5 area, less noisy
    return jsonify({"ok": True, "distance_m": round(float(patch.mean()), 2)})


@app.route("/stream.mjpg")
def mjpeg_stream():
    """Live video for the laptop viewer page."""
    def generate():
        last_id = -1
        hub.viewers += 1
        try:
            while True:
                frame_id, jpeg = hub.wait_for_display(last_id, timeout=1.0)
                if jpeg is None or frame_id == last_id:
                    continue
                last_id = frame_id
                yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                       + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
        finally:
            hub.viewers -= 1
    return Response(generate(), mimetype="multipart/x-mixed-replace; boundary=frame")


# ---------------------------------------------------------------------------
# Start-up
# ---------------------------------------------------------------------------
def main():
    # Hide the per-request log lines (there would be several every second)
    logging.getLogger("werkzeug").setLevel(logging.WARNING)

    if config.CAMERA_SOURCE == "opencv":
        OpenCVSource(config.CAMERA_URL, lambda f: handle_frame(f, "opencv")).start()

    scheme = "https" if config.USE_HTTPS else "http"
    ssl_context = None
    if config.USE_HTTPS:
        from certs import ensure_certificate, primary_ip
        cert, key = ensure_certificate()
        ssl_context = (str(cert), str(key))
        ip = primary_ip()
    else:
        ip = "localhost"

    line = "=" * 64
    print(line)
    print("  SmartNav server is running")
    print(f"  Camera source : {config.CAMERA_SOURCE}")
    print(f"  PHONE  -> open : {scheme}://{ip}:{config.PORT}")
    print(f"  LAPTOP viewer  : {scheme}://localhost:{config.PORT}/viewer")
    if config.USE_HTTPS:
        print("  (first time: browser warns 'not private' -> Advanced -> Proceed)")
    print("  Press Ctrl+C to stop")
    print(line)

    app.run(host=config.HOST, port=config.PORT, threaded=True, ssl_context=ssl_context)


if __name__ == "__main__":
    main()
