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
| `web/navigate.js` | Turn-by-turn navigator + compass ("In 30 metres, turn left") |
| `web/navui.js` | Connects navigator, Record a path, tap-the-map to the phone page |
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
- **Settings**: camera lens (**Wide 0.5x**, default, or Normal 1x), voice on/off, speed, Full or Short words, "Keep going" reminder, beep before Stop. Saved on the phone.
- **Wide 0.5x lens**: uses the phone's ultra-wide camera (iPhone: "Back Ultra Wide Camera"). It sees about ±34° to the sides held upright, instead of ±20°, so walls, side gaps and people coming from the side are noticed. The top chip shows the lens in use (`Phone camera · 0.5x`). If the browser does not offer the ultra-wide lens, the app says so and uses 1x.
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
- **If OpenRouteService is down or slow**, the laptop automatically uses a free backup route service (OSRM, OpenStreetMap data, no key). If both are down and the place is within 3 km, it guides you by compass direction. The laptop window shows which one was used and why the others failed: `[route] ... (map route via OSRM)`.
- `python tests\check_ors.py` checks the key, place search, OpenRouteService AND the backup router, and prints the real reason when one fails (timed out, DNS, SSL ...).
- Saved places are stored in `data\places.json` (not in Git).
- Walking outside, away from the laptop: run `start_tunnel.bat`, then open the trycloudflare link on the phone using mobile data.
- GPS needs open sky. Indoors or next to tall buildings it can be 20–50 m off.
- Outdoor depth model: until `models\depth_outdoor.onnx` exists, Outdoor mode keeps using the indoor depth model, so obstacle warnings stay on.

## Outdoor navigation (Part 7)
- After a route is found, just walk: it speaks **"In 30 metres, turn left onto …"**, then **"Turn left now"**, and **"You have arrived"**.
- **Obstacles always win.** While "Stop" or another obstacle warning is being said, route instructions wait.
- **Off the route** for 3 GPS fixes: "You are off the route. Finding a new route" (automatic).
- **Facing the wrong way** (compass): "You are facing the wrong way. Turn around."
- **Weak GPS** (worse than ±40 m, e.g. under a canopy): "Route paused. Obstacle guidance continues". It resumes by itself.
- **Nearby place with no mapped path:** compass guidance, e.g. "Tower four entrance, 40 metres, slightly right".
- **Record a path** (college campus): tap ⏺ **Record a path**, walk to the place, tap ■ **Stop and save**, and give it a name. Later say that name in Where to: it guides along exactly that path, in either direction, with its turns.
- **Tap the map** on any point: **Save as place** or **Go here**.
- **Search** now also looks through OpenStreetMap names around you (Overpass), so "Nayandahalli metro", "Starbucks" and "Divinity Mall" are found nearby.
- **Hold the phone sideways** (landscape) to see wider (about ±32° instead of ±19°). Side gaps are noticed earlier.
- iPhone: allow **Motion & Orientation** when asked (needed for the compass).

## Weak connection handling (Part 8 step 1)
The phone no longer gives up after one slow picture.

| What happens | Pill at the top | Spoken |
|---|---|---|
| Normal | `Connected` (green) | - |
| Answers slow (> 1.5 s) or 1-2 pictures lost | `Weak signal` (amber) | "Signal weak. Walk slowly" (at most every 30 s) |
| 3 pictures lost in a row, or no answer for 6 s | `No connection` (red) | "Connection lost. Stop walking" + vibration |
| Answers again | `Connected` | "Connected again", then the current guidance |

- Each picture has a 4 s time limit; a late one is dropped and a fresh picture is sent (an old answer would describe the past).
- On a slow link the phone sends smaller pictures (480 px instead of 640) until it recovers. See **Performance -> Frame size / Dropped frames**.
- All numbers: `NET_*` and `LOW_*` in `server/config.py`.
- `start_tunnel.bat` now uses `--protocol http2` (steadier than the default UDP/QUIC on mobile data).

### Best outdoor setup: carry the laptop (no tunnel, no internet needed for obstacles)
1. Charge the laptop to 100 %. A 15-30 min test walk uses only a small part of the battery.
2. Once: Control Panel -> Power Options -> *Choose what closing the lid does* -> **On battery: Do nothing** -> Save.
3. Settings -> System -> Power & battery -> Power mode -> **Best performance** (otherwise Windows slows the CPU on battery).
4. iPhone: Settings -> Personal Hotspot -> Allow Others to Join **on**. Laptop WiFi -> connect to the iPhone.
5. Start `start_server.bat`. It prints a new address (usually `https://172.20.10.x:5000`). Open it on the iPhone (Advanced -> Proceed the first time).
   - If it does not open: Windows Settings -> Network & internet -> Wi-Fi -> the iPhone hotspot -> Network profile type -> **Private**, then restart the server (Windows blocks the server on "Public" networks).
   - The address must NOT be `192.168.56.x` (that is a virtual network card from VirtualBox / the Android emulator). Fixed in step 1 fix 1; if you ever see it, run `ipconfig` and use the **Wireless LAN adapter Wi-Fi** IPv4 address.
6. Close the lid, put the laptop in a backpack (not a tight sleeve - it needs some air) and walk.

Map routes still work: they use the hotspot's mobile data to fetch the route.

## Record a path with start and end names (Part 8 step 2)
For places with no mapped footpaths (inside the apartment complex, the college campus).

1. Outdoor tab -> stand at the START (e.g. Tower 4 entrance) -> wait until `GPS: ±… m` shows.
2. Tap **⏺ Record a path**. It asks *"Where are you now?"* -> say (or type in the box first) the start name.
3. Walk the path normally (phone upright, like when navigating). The box shows points, metres and **GPS now: ±X m (good / ok / weak)**.
   Points worse than ±25 m are skipped. If the GPS stays bad it says *"GPS weak here"*.
4. At the END (e.g. Main gate) tap **■ Stop and save path** -> say the end name.
5. It says the length and how good the GPS was. **Both names** are now saved places (🛤️):
   say *"Main gate"* at the tower -> guided along the path; say *"Tower 4 entrance"* at the gate -> guided back the same way.
- One place can be the end of several paths (Main gate -> Library, Main gate -> Canteen): the path nearest to you is used.
- Quality: **good** = median GPS ±10 m or better, **ok** = ±20 m, **weak** = worse (it still saves, but warns; record again in daylight / open area).
- Old paths (recorded before this step, one name) still work.
- Deleting a 🛤️ place deletes its recorded path(s).
- Paths are in `data\paths.json`, places in `data\places.json` -> back up the `data` folder after recording.

### Tips for good recordings
- Daylight, sky visible. Stay ~3 m away from tall walls / under canopies when you can.
- Before tapping Record, wait 20-30 s at the start until GPS shows ±10 m or better.
- Walk at normal speed, don't stop for long in the middle, follow the exact route a visitor should take.
- Names: short and different from each other ("Main gate", "Tower 4 entrance", "Demo room block") - you will SAY them later.

## Door detection (Part 7)
"Door ahead. Open the door to continue": said **once**, only for a door in the middle of your path that is close and is what blocks you.
Needs `models\door.onnx`. Switch it off with `DOOR_DETECTION = False` in `server/config.py`. It runs in the background on its own 2 threads, so walking guidance never waits for it (no stutter every 3rd frame).

## Progress
- [x] Part 1 — Foundation: phone ↔ laptop streaming, HTTPS, latency stats
- [x] Part 2 — YOLO detection + tracking (boxes on phone and viewer)
- [x] Part 3 — Depth Anything distance + floor / unknown-obstacle detection
- [x] Part 4 — Free-space planner (keep going / slightly left-right / turn / stop / steps)
- [x] Part 5 — Voice guidance, finished phone app, glasses (listen-only) mode
- [x] Part 6 — Outdoor route setup (OpenRouteService, saved places, voice destination, map)
- [x] Part 7 — Turn-by-turn navigation, compass, record a path, map search, door detection
- [ ] Part 8 — Testing & polish
