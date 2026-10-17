# SmartNav — Smart Navigation for the Visually Impaired

Phone = eyes, ears and mouth (camera, GPS, voice).
Laptop = brain (YOLO + Depth Anything + path planner + maps).

## Folder map

| Path | What it is |
|---|---|
| `server/app.py` | Main server: start this |
| `server/config.py` | **All settings in one place** |
| `server/pipeline.py` | Frame in → guidance out (AI is added here part by part) |
| `server/detection.py` | YOLO object detection (ONNX Runtime) |
| `server/tracker.py` | Keeps object IDs steady between frames, removes flicker |
| `server/depth.py` | Depth Anything V2 metric depth (distance of every pixel, in metres) |
| `server/geometry.py` | Finds the floor, obstacles sticking up, stairs/drops, and free distance per walking direction |
| `server/planner.py` | Turns distances into ONE instruction: keep going / slightly left / turn right / stop |
| `tools/tune_speed.py` | Finds the fastest thread settings for your laptop |
| `tools/export_yolo.py` | Makes other YOLO sizes (e.g. yolov8s) as .onnx |
| `tools/export_depth.py` | Converts a Depth Anything .pth into .onnx (indoor / outdoor) |
| `server/routing.py` | Outdoor: saved places, place search and walking routes (OpenRouteService) |
| `web/outdoor.js` | Outdoor screen: GPS, "Where to?", saved places, route map |
| `web/voice.js` | Voice rules: when to speak, repeats, what interrupts what |
| `server/camera_sources.py` | Phone / webcam / WiFi-camera input (swappable) |
| `server/stats.py` | FPS + delay numbers, saved to `logs/` as CSV |
| `server/certs.py` | Makes the HTTPS certificate the phone needs |
| `web/` | The phone page (`index.html`) and laptop viewer (`viewer.html`) |
| `models/` | AI model files (not in Git) |
| `tests/` | Self-tests |

## First-time setup (Windows)

1. Double-click **`setup.bat`** (creates `venv` and installs packages, takes 1–3 min).
2. Double-click **`start_server.bat`**. It prints two addresses.
3. When Windows Firewall asks, tick **Private networks** and click **Allow**.

## Running

| Where | Open |
|---|---|
| Phone (same WiFi as laptop) | the `https://192.168.x.x:5000` address the server prints |
| Laptop viewer | `https://localhost:5000/viewer` |

First visit shows "connection not private" because the certificate is self-made:
- **Android Chrome:** Advanced → Proceed to … (unsafe)
- **iPhone Safari:** Show Details → visit this website → Visit Website

### Outdoors / on mobile data
- **Easiest:** turn on the phone's **hotspot**, connect the laptop to it, restart the server and open the new address it prints.
- **Or tunnel:** install once with `winget install --id Cloudflare.cloudflared`, run `start_tunnel.bat`, and open the `https://….trycloudflare.com` link it prints. The link changes every time.

### Glasses mode: another camera is the eyes, the phone only listens
In Command Prompt before starting:
```
set SMARTNAV_SOURCE=opencv
set SMARTNAV_CAMERA_URL=http://192.168.1.50:8080/video
start_server.bat
```
- `SMARTNAV_CAMERA_URL=0` uses the laptop webcam.
- A video file path (e.g. `C:\Videos\V2_Around_Chair_left.mp4`) plays it at real speed in a loop, good for demos.
- Android "IP Webcam" app: its `http://<phone-ip>:8080/video` address works like the future WiFi glasses camera.

Open the phone page as usual. It shows **Glasses camera** at the top, sends no pictures, and just speaks.
(Force it either way with `?listen=1` or `?listen=0` after the address.)

## Using the phone app (Part 5)
- **Start / Stop**: the big button. Guidance is spoken automatically.
- **Repeat** (or tap the instruction box): says the last instruction again.
- **What's around?**: lists what is seen, with distance and side.
- **Voice settings**: on/off, speed, Full or Short words, "Keep going" reminder, beep before Stop. Saved on the phone.
- iPhone: switch Silent mode off, or the voice may not play.

Voice rules: "Stop" cuts in at once, with a beep, and repeats every 2.5 s. A turn is said once and repeated every 5 s, or sooner if the obstacle gets 0.6 m closer. "Keep going" is said once when the path clears, then as a reminder every 15 s.
Check the rules on the laptop: `node tests\test_voice.js` (needs Node.js; optional).

## Choosing the YOLO model
Default is `yolov8s.onnx` (more accurate, chosen from the room-photo benchmark); if it is missing the server falls back to `yolov8n.onnx`. Change `YOLO_MODEL` in `server/config.py` to force one.
Compare speed and accuracy on your laptop with `python tests\benchmark_yolo.py`.

## Indoor / outdoor depth
Default mode is indoor. Switch live with the **Indoor / Outdoor** buttons on the laptop viewer, or set `DEPTH_MODE` in `server/config.py`.
Check distances on photos without the phone: `python tests\benchmark_depth.py C:\path\to\photos`
Calibrate: on the viewer, click on an object whose real distance you measured; if it's off, set `DEPTH_SCALE` in config.

## Test on recorded videos (no phone needed)
```
python tests\run_video.py C:\path\to\video_or_folder              (indoor depth model)
python tests\run_video.py C:\path\to\video_or_folder --mode outdoor (outdoor depth model)
```
Saves `tests\output\<name>_guided.mp4` (camera + depth + instruction) and prints a timeline of instructions.

## Self-test without the phone
With the server running, in a second Command Prompt:
```
venv\Scripts\activate
python tests\check_server.py
```

## Outdoor routes (Part 6)
1. Put your OpenRouteService key in **`ors_key.txt`** in this folder (one line, nothing else). It is in `.gitignore`, so it never goes to Git.
2. Check it works: `python tests\check_ors.py`
3. On the phone tap **Outdoor**, allow **Location**, then:
   - **🎤 Where to?** and say a place ("Main gate"), or type it and tap **Search**
   - **📍 Save this place**: stand at a spot, type or say a name. Saved places are found first, even with small speech mistakes.
   - The route is spoken (distance, minutes, first step) and drawn on the map.
- Saved places are stored in `data\places.json` (not in Git).
- Walking outside, away from the laptop: run `start_tunnel.bat`, then open the trycloudflare link on the phone using mobile data.
- GPS needs open sky. Indoors or next to tall buildings it can be 20–50 m off.
- Outdoor depth model: until `models\depth_outdoor.onnx` exists, Outdoor mode keeps using the indoor depth model, so obstacle warnings stay on.

## Progress
- [x] Part 1 — Foundation: phone ↔ laptop streaming, HTTPS, latency stats
- [x] Part 2 — YOLO detection + tracking (boxes on phone and viewer)
- [x] Part 3 — Depth Anything distance + floor / unknown-obstacle detection
- [x] Part 4 — Free-space planner (keep going / slightly left-right / turn / stop / steps)
- [x] Part 5 — Voice guidance, finished phone app, glasses (listen-only) mode
- [x] Part 6 — Outdoor route setup (OpenRouteService, saved places, voice destination, map)
- [ ] Part 7 — Outdoor navigation
- [ ] Part 8 — Testing & polish
