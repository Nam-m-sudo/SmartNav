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

Words: obstacle dodging says **"Move slightly to your left"** / **"Move to your right"** (street turns from the map still say "turn left/right", so the two are never confused). A warning that stays the same for a long time (e.g. "Slow down") is repeated only every 12 s.

### Open Day fixes (Part 8 step 4)
- Outdoors, only **knee-high (30 cm+)** unknown obstacles count. Mud ridges, ruts and puddles on a broken road no longer give "Obstacle ahead, 1.8 metres. Slow down". Kerbs/steps are still checked separately; people and vehicles are always caught by YOLO.
- **"You have reached your destination"** cuts in over a normal warning (it used to wait behind "Slow down" and get lost), and is said once more 6 s later. "Turn left now" gets the same priority.
- "You are facing the wrong way" trusts the GPS walking direction over the compass, needs more proof from the compass alone, and repeats at most every 30 s.
- Spoken names: motorcycle → "bike", bicycle → "cycle". Outdoors the "Seen" line lists only things within 10 m.

### Awareness: vehicles, people, busy road, stairs (Part 8 step 5, `server/awareness.py`)
The planner only looks at your straight walking line. Awareness also watches the sides and things that MOVE (each object's position over the last 1.5 s; the phone's own turning is subtracted).

| Situation | It says |
|---|---|
| Parked vehicle / standing person in your path (from 6 m / 4.5 m away) | "Truck ahead, 5 metres. Move slightly to your left" (the side with open space) - NOT "Stop" |
| Things on both sides, gap in the middle | "Narrow gap. Go straight slowly" |
| Vehicle MOVING across in front | "Stop. Vehicle crossing in front of you. Wait" (far: "Vehicle moving in front. Slow down and wait") |
| Vehicle coming towards you | "Vehicle coming towards you. Move to your left" (close: starts with "Stop.") |
| Moving vehicle very close beside you | "Vehicle close on your left. Keep to your right" |
| Person within 1.3 m (even to the side) | "Person nearby. Walk slowly" / "Person coming towards you. Walk slowly" |
| Many vehicles around (outdoor) | once a minute at most: "Busy road. Many vehicles around. Stay on the footpath and walk carefully." |
| Stairs seen | "Stairs on your left. Do you want to go up or down? Say up, down, or no." then the phone listens (or tap ⬆ Up / ⬇ Down / ✕ No) |
| After "down" (or "up") | "Stairs on your left. Move to your left" → "Stop. Stairs going down start here. Hold the railing and go down one step at a time" → "On the stairs. Hold the railing and go down slowly" |

Voice order (Open Day fix 2): route messages and notices never talk over the obstacle voice - they wait until it has finished (+0.7 s), then speak. "Turn left now" / "You have reached your destination" go first in that queue.
Outdoors the planner now reacts from 3.5 m (was 2.5 m), and the floor is followed more steadily on rough ground.

Stairs (tested on the real staircase): very clear stairs (confidence 0.40+) are announced at once, so the question comes earlier; until you answer, the depth "Obstacle ahead" that IS the staircase is said as "Stairs ahead, 1.8 metres"; at the top, when the path ahead is clear and flat for 3 frames, it says "Flat floor now. You are off the stairs." and normal guidance resumes. Use the **Indoor** tab inside buildings (the outdoor depth model misjudges corridors).

Walls and people (Part 8 step 8): a wall within ~0.5 m beside you (seen 3 frames running) gives "On the stairs. Wall on your left. Keep to your right and go up slowly" / "Stairs ahead. Wall on your left. Move to your right". People get a side: "Person nearby on your right. Keep to your left", "Person in front of you. Move to your left" (the open side, never into a wall), "Person in front of you. Stop and wait" (walls both sides), and near the stairs "Stairs ahead, 3 metres. Person on your left. Keep to your right". On the stairs people are warned from 2 m.

Stairs need **`models/stairs.onnx`** (YOLOE-11s with the prompt "stairs", see `models/README.md`). Without it everything else still works.
Self-test: `python tests\test_awareness.py`. Settings: the "Part 8 step 5" block at the end of `server/config.py`.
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
- After a route is found, just walk: it speaks **"In 30 metres, turn left onto …"**, then **"Turn left now"**, and **"You have reached your destination"**.
- **Obstacles always win.** While "Stop" or another obstacle warning is being said, route instructions wait.
- **Off the route** for 3 GPS fixes: "You are off the route. Finding a new route" (automatic).
- **Facing the wrong way** (compass): "You are facing the wrong way. Turn around."
- **Weak GPS** (worse than ±40 m, e.g. under a canopy): "Route paused. Obstacle guidance continues". It resumes by itself.
- **Nearby place with no mapped path:** compass guidance, e.g. "Library, 40 metres, slightly right".
- **Record a path** (college campus): tap ⏺ **Record a path**, walk to the place, tap ■ **Stop and save**, and give it a name. Later say that name in Where to: it guides along exactly that path, in either direction, with its turns.
- **Tap the map** on any point: **Save as place** or **Go here**.
- **Search** now also looks through OpenStreetMap names around you (Overpass), so "the nearest metro station", "a coffee shop" and "a shopping mall" are found nearby.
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
For places with no mapped footpaths (inside an apartment complex or a college campus).

1. Outdoor tab -> stand at the START (e.g. Building A entrance) -> wait until `GPS: ±… m` shows.
2. Tap **⏺ Record a path**. It asks *"Where are you now?"* -> say (or type in the box first) the start name.
3. Walk the path normally (phone upright, like when navigating). The box shows points, metres and **GPS now: ±X m (good / ok / weak)**.
   Points worse than ±25 m are skipped. If the GPS stays bad it says *"GPS weak here"*.
4. At the END (e.g. Main gate) tap **■ Stop and save path** -> say the end name.
5. It says the length and how good the GPS was. **Both names** are now saved places (🛤️):
   say *"Main gate"* at Building A -> guided along the path; say *"Building A entrance"* at the gate -> guided back the same way.
- One place can be the end of several paths (Main gate -> Library, Main gate -> Canteen): the path nearest to you is used.
- Quality: **good** = median GPS ±10 m or better, **ok** = ±20 m, **weak** = worse (it still saves, but warns; record again in daylight / open area).
- Old paths (recorded before this step, one name) still work.
- Deleting a 🛤️ place deletes its recorded path(s).
- Paths are in `data\paths.json`, places in `data\places.json` -> back up the `data` folder after recording.

### Tips for good recordings
- Daylight, sky visible. Stay ~3 m away from tall walls / under canopies when you can.
- Before tapping Record, wait 20-30 s at the start until GPS shows ±10 m or better.
- Walk at normal speed, don't stop for long in the middle, follow the exact route a visitor should take.
- Names: short and different from each other ("Main gate", "Building A entrance", "Library block") - you will SAY them later.

## Outdoor obstacle tuning (Part 8 step 3)
Outdoors the ground is not flat like a room floor (ramps, driveway slopes, road camber), and the old code
called the rising ground "Step ahead" or "Obstacle ahead". Now (OUTDOOR mode only - indoor is unchanged):
- **Ground following:** the ground height is followed outwards in 25 cm steps; slopes up to ~12 deg are ground.
  Only things rising SHARPLY above the ground right there are obstacles. (`GROUND_*` in config.py)
- **Steps / kerbs** need a sharp edge with flat ground just before it, seen in 3 of 4 frames.
- **Calmer planner:** the side with more OPEN SPACE overall is chosen (not the building side), a side must be
  clearly better (+1 m), less "sticking" to the last side, a new instruction must repeat 3 times. (`PLANNER_OUTDOOR`)
- **Ground-contact distance** for people, vehicles, animals, plants, benches: where the box touches the ground + phone height.
- Recorded paths now say **"Getting route to ..."**.
- **A recorded path is never lost:** if the laptop is not reachable when you tap Stop and save, the phone keeps it
  and saves it automatically when the connection is back ("Path saved now"). Keep the page open until then
  (with the tunnel, a new tunnel link = a new page, which cannot see the kept path).
- Fewer tiny "slight" turns on recorded paths (GPS wobble smoothing 4 m -> 6 m).

### Torch for walking at night (step 3 fix 1)
Below Repeat / What's around there is **🔦 Torch**. Tap it after Start: the phone's flashlight lights the ground 2-4 m ahead.
Works on iPhone Safari (iOS 17.5 or newer) and Android Chrome. The 0.5x lens may have no torch on some iPhones -
then it says so: Settings -> Camera lens -> **Normal 1x**, and tap Torch again. Stop switches it off.

### Doors and desks (step 3 fix 2, tuned on the college recording)
- "Door ahead. Open the door to continue" now also works **close up** (the door model cannot see a door that fills
  the picture): a CLOSED door seen ahead in the last 5 s + one flat surface right in front = still that door.
- Closed vs open: the middle of a CLOSED door is one flat surface at one distance; an OPEN doorway shows the room behind.
  Walking through an opened door -> no door message.
- Said once; the same door again within 20 s is only shown on screen (no more "Turn right" while facing a closed door).
- A person right in front always wins over a door. 0.5x lens: a door counts from 35 % of the picture height (1x: 45 %).
- Names: "dining table" is said as **"Desk"**, "tv" as **"Screen"** (`SPEAK_NAMES` in config.py).
- Known limit: a closed **glass** door is see-through, so it is not recognised as closed.

### Recording test data (frame recorder)
Start **`start_server_record.bat`** instead of `start_server.bat`. Everything works as normal, and every picture the phone
sends (max 2 per second, clean - no boxes/labels) is saved in `logs\frames\<date_time>\` with `frames.csv`
(what was said for each picture). Zip that folder and send it for tuning. (`logs\` is not in Git.)

### If the hotspot drops when the laptop is in the bag
Windows switches WiFi off / sleeps on battery. Once:
1. Device Manager -> Network adapters -> your Wi-Fi adapter -> Properties -> Power Management -> untick
   *Allow the computer to turn off this device to save power*.
2. Control Panel -> Power Options -> Change plan settings -> Change advanced power settings ->
   Wireless Adapter Settings -> Power Saving Mode -> On battery: **Maximum Performance**; Sleep -> Sleep after -> On battery: **Never**.
3. Lid close -> On battery: **Do nothing** (Part 8 step 1).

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

## Open Day final rules (Part 8 step 9) - what the voice says
**Indoor and outdoor obstacles** (depth): only when something is within about **1.5 m**, always with a direction:
"Obstacle ahead. Move slightly to your left/right" · "Narrow gap. Go straight slowly" · "Stop. Chair ahead. Move to your right" ·
"Wall ahead. Turn to your left" · "Landing. Turn to your right" (a wall soon after steps) · "Stop. Path blocked" (only when nothing is open).
**"Walking fast. Slow down"** only when the phone's step counter says you walk fast (>2.2 steps/s) and something is within 3 m.
**Steps** (depth only - the stairs model is OFF, `STAIRS_DETECTION` in config): "Steps ahead. Walk carefully" · "Steps going down ahead. Walk carefully" (under 1 m: "Stop. Steps going down"). A whole flight rising ahead (a steady 19-45 degree slope across the full width, 3 of 4 frames, floor visible) also counts as steps instead of "Path blocked".
**Doors**: must be found in 2 of the last 3 checks (confidence 0.35+); the door model is off outdoors (speed).
**Vehicles**: MOVING vehicle in your path within 3 m (half in your path counts) -> "Stop. Moving vehicle in front of you" at once ·
parked vehicle in your path from 6 m -> "Car ahead, 4 metres. Move to your right"; within 2 m -> "Car in front of you. Move to your left" ·
vehicles around you, not in your path -> nothing · many vehicles -> "Busy road ..." once a minute.
**People** (never "Stop"): nearest person in front ~2 m -> "Person coming nearby, 2 metres" (once) · ~1 m -> "Person close. Move to your left/right" · crowds beside you -> nothing.
Voice a little faster (rate 1.15); route messages always after the obstacle sentence.
Tests: `python tests\test_openday.py` (the agreed test cases), `python tests\test_awareness.py`, `node tests\test_voice.js`, `node tests\test_navigate.js`.

### Fixes after the night test (30 Oct, 10 pm)
- Outdoors: no more "New route ... 180 metres ..." loop. The re-route pause (45 s) survives a new route, "off the route" only counts after you have reached the route once (starting inside a campus is fine: "The route starts to your left, 40 metres"), and a re-route just says "New route found."
- Stairs: once you are on a staircase (steps seen in the last 12 s) the next steps are "Steps ahead. Walk carefully" (calm, no beep), not "Stop. Path blocked" / "Stop. Steps in front of you" swapping. "Landing. Turn to your right" still works.
- "Busy road" at most once every 2 minutes.

### Fixes after the 10:45 pm test
- Cupboard / big object ahead: the open side is worked out from 3 m away (while the gap is still visible) and used up close, plus the side of the object's box with more room -> "Cupboard ahead. Move to your left" instead of "Stop. Path blocked".
- Stairs: the stairs model is back ON indoors but WITHOUT the up/down question (`STAIRS_ASK = False`): it only makes sure "Steps ahead. Walk carefully" / "Steps on your right. Walk carefully" come early (about 9 s earlier on your stairs video). When the thing in your path is the staircase, it is not steered around. Outdoors it does not run (speed). `STAIRS_DETECTION = False` switches it off completely.
- A whole flight is recognised from depth at steeper slopes too (your stairs measured 0.8-1.3 rise per metre) and announced from 3 m.
