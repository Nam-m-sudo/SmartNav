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
import routing           # noqa: E402
import pipeline          # noqa: E402
from camera_sources import FrameHub, OpenCVSource, ResultBoard, decode_jpeg  # noqa: E402
from stats import Stats  # noqa: E402

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = config.MAX_UPLOAD_BYTES

hub = FrameHub()
board = ResultBoard()        # newest result, for listen-only phones (glasses mode)
stats = Stats()
# ONE permanent worker thread does all the processing:
#  - only one frame is processed at a time (the AI models share the CPU)
#  - the same thread is reused, so OpenCV / the AI models do not pay a
#    start-up cost on every request (that cost ~30 ms per new thread).
camera = None                # OpenCVSource when a WiFi/USB camera is used
worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pipeline")


def _process_and_publish(frame, source_name, lens=None):
    result, display = pipeline.process(frame, want_display=hub.viewers > 0, lens=lens)
    frame_id = hub.publish(frame, source_name, display)
    return result, frame_id


def handle_frame(frame, source_name, upload_bytes=0, round_trip_ms=None, lens=None):
    t0 = time.perf_counter()
    result, frame_id = worker.submit(_process_and_publish, frame, source_name, lens).result()
    server_ms = (time.perf_counter() - t0) * 1000
    h, w = frame.shape[:2]
    stats.record(frame_id, source_name, w, h, upload_bytes, server_ms, round_trip_ms)
    result.update({"frame_id": frame_id, "server_ms": round(server_ms, 1)})
    board.publish(result)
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
        # "phone"  -> the phone sends its camera AND speaks
        # "opencv" -> another camera (WiFi glasses / IP Webcam / webcam) is the eyes;
        #             the phone only LISTENS and speaks
        "camera_source": config.CAMERA_SOURCE,
        "mode": pipeline.get_mode(),
        # connection rules (Part 8 step 1)
        "net": {
            "timeout_ms": config.NET_TIMEOUT_MS,
            "lost_after_fails": config.NET_LOST_AFTER_FAILS,
            "lost_after_s": config.NET_LOST_AFTER_S,
            "weak_rtt_ms": config.NET_WEAK_RTT_MS,
            "good_rtt_ms": config.NET_GOOD_RTT_MS,
            "low_frame_max_side": config.LOW_FRAME_MAX_SIDE,
            "low_jpeg_quality": config.LOW_JPEG_QUALITY,
        },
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
    lens = request.headers.get("X-Lens", "normal")
    pipeline.set_cadence(request.headers.get("X-Steps-Per-S", "0"))   # walking fast? (phone step counter)
    result = handle_frame(frame, "phone", len(data), rtt, lens if lens in config.LENS_FOV_LONG_DEG else "normal")
    result["ok"] = True
    save_frame(data, result)
    return jsonify(result)


# ---------------------------------------------------------------------------
# Part 8 step 3: frame recorder (test data). With SAVE_FRAMES on, every picture
# the phone sends (clean, exactly what the AI saw) is kept in
# logs\frames\<date_time>\ together with what the system said (frames.csv).
# Turn on:  set SMARTNAV_SAVE_FRAMES=1   (or start_server_record.bat)
# ---------------------------------------------------------------------------
_rec = {"dir": None, "n": 0, "last": 0.0}


def save_frame(data, result):
    if not config.SAVE_FRAMES:
        return
    now = time.time()
    if now - _rec["last"] < 1.0 / config.SAVE_FRAMES_PER_S:
        return
    try:
        if _rec["dir"] is None:
            _rec["dir"] = config.LOGS_DIR / "frames" / time.strftime("%Y%m%d_%H%M%S")
            _rec["dir"].mkdir(parents=True, exist_ok=True)
            (_rec["dir"] / "frames.csv").write_text("file,time,mode,lens,say,ahead_m\n", encoding="utf-8")
            print(f"[frames] saving pictures to {_rec['dir']}")
        _rec["last"] = now
        _rec["n"] += 1
        name = f"{_rec['n']:05d}.jpg"
        (_rec["dir"] / name).write_bytes(data)
        g = result.get("guidance") or {}
        say = (g.get("say") or "").replace(",", ";")
        with open(_rec["dir"] / "frames.csv", "a", encoding="utf-8") as f:
            f.write(f"{name},{time.strftime('%H:%M:%S')},{result.get('mode')},{result.get('lens')},{say},{g.get('ahead_m')}\n")
    except OSError as e:                                    # never let recording break guidance
        print("[frames] could not save:", e)


@app.route("/api/latest")
def latest_result():
    """Listen-only phones: GET /api/latest?after=<seq>.  Waits up to
    LISTEN_WAIT_S for a result newer than <seq>, then returns it."""
    try:
        after = int(request.args.get("after", 0))
    except ValueError:
        after = 0
    seq, result, t = board.wait_newer(after, config.LISTEN_WAIT_S)
    return jsonify({
        "ok": True,
        "seq": seq,
        "age_s": round(time.time() - t, 2) if t else None,
        "camera_connected": camera.connected if camera else True,
        "result": result if seq > after else None,
    })


# ---------------------------------------------------------------------------
# Part 6 - outdoor: places, search, route
# ---------------------------------------------------------------------------
current_route = {"route": None}          # the route being walked (Part 7 follows it)


def _err(e, code=400):
    return jsonify({"ok": False, "error": str(e)}), code


def _f(v):
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


@app.route("/api/outdoor/status")
def outdoor_status():
    return jsonify({"ok": True, "has_key": routing.has_key(),
                    "outdoor_depth": config.DEPTH_MODELS["outdoor"].exists(),
                    "gps_max_accuracy_m": config.GPS_MAX_ACCURACY_M,
                    "path_max_acc_m": config.PATH_MAX_ACC_M, "path_good_acc_m": config.PATH_GOOD_ACC_M,
                    "path_ok_acc_m": config.PATH_OK_ACC_M,
                    "walk_max_m": config.WALK_MAX_KM * 1000,
                    "route": current_route["route"]})


@app.route("/api/places", methods=["GET", "POST"])
def places():
    if request.method == "POST":
        b = request.get_json(silent=True) or {}
        try:
            name = routing.save_place(b.get("name", ""), float(b["lat"]), float(b["lon"]), _f(b.get("accuracy")))
        except (KeyError, ValueError):
            return _err("lat/lon missing")
        except routing.RoutingError as e:
            return _err(e)
        return jsonify({"ok": True, "name": name})
    return jsonify({"ok": True, "places": routing.list_places(_f(request.args.get("lat")),
                                                            _f(request.args.get("lon")))})


@app.route("/api/places/<path:name>", methods=["DELETE"])
def delete_place(name):
    return jsonify({"ok": routing.delete_place(name)})


@app.route("/api/find")
def find():
    """?q=library&lat=..&lon=..  -> saved places first, then map search results"""
    q = request.args.get("q", "")
    t0 = time.time()
    try:
        res = routing.find_destination(q, _f(request.args.get("lat")), _f(request.args.get("lon")))
    except routing.RoutingError as e:
        print(f"[find] '{q}' -> ERROR: {e}")
        return _err(e, 502)
    top = ", ".join(f"{r.get('label', r['name'])[:30]} ({r.get('distance_m', '?')} m)" for r in res[:3])
    print(f"[find] '{q}' -> {len(res)} result(s) in {time.time() - t0:.1f} s: {top}")
    return jsonify({"ok": True, "query": routing.clean_name(q), "results": res})


@app.route("/api/route", methods=["POST", "DELETE"])
def route():
    """POST {from:{lat,lon}, to:{lat,lon,name}} -> walking route with steps"""
    if request.method == "DELETE":
        current_route["route"] = None
        return jsonify({"ok": True})
    b = request.get_json(silent=True) or {}
    try:
        fr, to = b["from"], b["to"]
        if to.get("path") or to.get("paths"):    # a recorded path -> follow it exactly (right path, right direction)
            r = routing.route_to_place(float(fr["lat"]), float(fr["lon"]), to)
        else:
            r = routing.walking_route(float(fr["lat"]), float(fr["lon"]), float(to["lat"]), float(to["lon"]),
                                      to.get("name") or "your destination")
    except (KeyError, TypeError, ValueError) as e:
        print(f"[route] bad request: {e}")
        return _err("from / to missing")
    except routing.RoutingError as e:
        print(f"[route] to '{b.get('to', {}).get('name')}' -> ERROR: {e}" + (f" ({e.detail})" if e.detail else ""))
        for line in routing.last_route_errors:
            print(f"        {line}")
        return _err(e, 502)
    except Exception as e:                       # never leave the phone guessing
        print(f"[route] to '{b.get('to', {}).get('name')}' -> UNEXPECTED ERROR: {e!r}")
        return _err("Route failed on the laptop", 500)
    kind = ("direct - map services down" if r.get("fallback") else "direct" if r.get("direct")
            else "recorded path" if r.get("recorded") else f"map route via {r.get('provider', 'ORS')}")
    print(f"[route] to '{r['to']['name']}': {r['distance_m']} m, {len(r['steps'])} steps ({kind})")
    if r.get("fallback") or r.get("provider") == "OSRM":
        for line in routing.last_route_errors:
            print(f"        {line}")
    current_route["route"] = r
    return jsonify({"ok": True, "route": r})


@app.route("/api/paths", methods=["GET", "POST"])
def paths():
    """POST {name (= end), start, points:[[lat,lon],...], quality:{...}} saves a
    recorded path; GET lists them."""
    if request.method == "POST":
        b = request.get_json(silent=True) or {}
        try:
            info = routing.save_path(b.get("name", ""), b.get("points") or [], b.get("start"), b.get("quality"))
        except (TypeError, ValueError):
            return _err("points missing")
        except routing.RoutingError as e:
            return _err(e)
        print(f"[path] saved '{info['name']}': {info['length_m']} m, GPS {info['quality']}"
              f" (median ±{info['median_acc_m']} m, {round(info['skipped_frac'] * 100)}% points skipped)")
        return jsonify(dict(info, ok=True))
    return jsonify({"ok": True, "paths": routing.list_paths()})


@app.route("/api/paths/<path:name>", methods=["DELETE"])
def delete_path(name):
    return jsonify({"ok": routing.delete_path(name)})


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
    return jsonify({"mode": pipeline.get_mode(), "depth_model": pipeline.depth_model_in_use()})


@app.route("/api/stairs", methods=["POST"])
def stairs_choice():
    """Part 8 step 5: the answer to 'Do you want to go up or down?'  {"choice": "up"|"down"|"no"}"""
    choice = (request.get_json(silent=True) or {}).get("choice", "")
    return jsonify({"choice": worker.submit(pipeline.set_stairs_choice, choice).result()})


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

    global camera
    if config.CAMERA_SOURCE == "opencv":
        camera = OpenCVSource(config.CAMERA_URL, lambda f: handle_frame(f, "opencv"),
                              max_side=config.OPENCV_FRAME_MAX_SIDE)
        camera.start()

    scheme = "https" if config.USE_HTTPS else "http"
    ssl_context = None
    if config.USE_HTTPS:
        from certs import ensure_certificate, other_ips, primary_ip
        cert, key = ensure_certificate()
        ssl_context = (str(cert), str(key))
        ip = primary_ip()
        others = other_ips()
    else:
        ip, others = "localhost", []

    line = "=" * 64
    print(line)
    print("  SmartNav server is running")
    print(f"  Camera source : {config.CAMERA_SOURCE}"
          + (f"  ({config.CAMERA_URL})  -> phone only LISTENS" if config.CAMERA_SOURCE == "opencv" else ""))
    print(f"  PHONE  -> open : {scheme}://{ip}:{config.PORT}")
    for o in others:
        print(f"           or try: {scheme}://{o}:{config.PORT}")
    print("  (page won't open? Windows WiFi -> this network -> Network profile: Private)")
    print(f"  LAPTOP viewer  : {scheme}://localhost:{config.PORT}/viewer")
    if config.USE_HTTPS:
        print("  (first time: browser warns 'not private' -> Advanced -> Proceed)")
    print(f"  Outdoor routes : {'key found' if routing.has_key() else 'NO KEY - put it in ors_key.txt'}"
          f" | outdoor depth model: {'yes' if config.DEPTH_MODELS['outdoor'].exists() else 'not yet (indoor used)'}")
    print("  Press Ctrl+C to stop")
    print(line)

    app.run(host=config.HOST, port=config.PORT, threaded=True, ssl_context=ssl_context)


if __name__ == "__main__":
    main()
