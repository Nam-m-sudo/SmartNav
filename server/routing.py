"""
Part 6 - Outdoor route setup: places, search and walking routes.

Analogy: think of three helpers.
  - a NOTEBOOK of places you have stood at and named ("Main gate", "Library"),
    kept in data/places.json on the laptop          -> the most reliable for the demo
  - a MAP LIBRARIAN (OpenRouteService geocoding) who finds a place by name
    when it isn't in the notebook                    -> "Nayandahalli Metro Station"
  - a ROUTE PLANNER (OpenRouteService directions) who draws the walking route
    and writes the turn-by-turn steps                -> "Turn left onto Mysore Road"

The API key is read from ors_key.txt in the project folder (or the
SMARTNAV_ORS_KEY environment variable). It never goes into Git.
"""

import difflib
import json
import math
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import config

# new addresses first, old ones as fallback (old ones shut down Nov 2026)
DIRECTIONS_URLS = [
    "https://api.heigit.org/openrouteservice/v2/directions/foot-walking/geojson",
    "https://api.openrouteservice.org/v2/directions/foot-walking/geojson",
]
GEOCODE_URLS = [
    "https://api.heigit.org/pelias/v1/search",
    "https://api.openrouteservice.org/geocode/search",
]

_lock = threading.Lock()


class RoutingError(Exception):
    """Something the phone should say out loud, e.g. 'No internet on the laptop'."""


# ---------------------------------------------------------------------------
# API key
# ---------------------------------------------------------------------------
def api_key():
    import os
    key = os.environ.get("SMARTNAV_ORS_KEY", "").strip()
    if not key and config.ORS_KEY_FILE.exists():
        key = config.ORS_KEY_FILE.read_text(encoding="utf-8-sig").strip()
    return key


def has_key():
    return bool(api_key())


# ---------------------------------------------------------------------------
# Distance helpers
# ---------------------------------------------------------------------------
def distance_m(lat1, lon1, lat2, lon2):
    """Straight-line distance between two GPS points (haversine), metres."""
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def bearing_deg(lat1, lon1, lat2, lon2):
    """Compass direction from point 1 to point 2 (0 = north, 90 = east)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


# ---------------------------------------------------------------------------
# Saved places (the notebook)
# ---------------------------------------------------------------------------
def _load_places():
    try:
        return json.loads(config.PLACES_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return []


def _save_places(places):
    config.PLACES_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = config.PLACES_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(places, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(config.PLACES_FILE)


def list_places(lat=None, lon=None):
    with _lock:
        places = _load_places()
    for p in places:
        if lat is not None and lon is not None:
            p["distance_m"] = round(distance_m(lat, lon, p["lat"], p["lon"]))
    return places


def save_place(name, lat, lon, accuracy_m=None):
    name = clean_name(name)
    if not name:
        raise RoutingError("Please give the place a name")
    with _lock:
        places = [p for p in _load_places() if p["name"].lower() != name.lower()]   # same name = replace
        places.append({"name": name, "lat": round(lat, 7), "lon": round(lon, 7),
                       "accuracy_m": round(accuracy_m) if accuracy_m else None,
                       "saved": time.strftime("%Y-%m-%d %H:%M")})
        _save_places(places)
    return name


def delete_place(name):
    with _lock:
        places = _load_places()
        kept = [p for p in places if p["name"].lower() != name.lower()]
        _save_places(kept)
    return len(kept) < len(places)


def clean_name(text):
    """'take me to the library.' -> 'Library'  (spoken commands have extra words)"""
    t = (text or "").strip().strip(".!?").strip()
    t = re.sub(r"^(please\s+)?(take me to|navigate to|go to|i want to go to|directions to|"
               r"route to|walk to|find)\s+", "", t, flags=re.I)
    t = re.sub(r"^(the)\s+", "", t, flags=re.I)
    return t[:1].upper() + t[1:] if t else ""


def match_saved(text, places):
    """Best saved place for what the user said, or None. Forgiving of speech
    recognition mistakes ('libary', 'main get')."""
    q = clean_name(text).lower()
    if not q or not places:
        return None
    names = {p["name"].lower(): p for p in places}
    if q in names:
        return names[q]
    for n, p in names.items():                     # "gate" matches "Main gate"
        if q in n or n in q:
            return p
    close = difflib.get_close_matches(q, list(names), n=1, cutoff=0.72)
    return names[close[0]] if close else None


# ---------------------------------------------------------------------------
# OpenRouteService calls
# ---------------------------------------------------------------------------
def _request(urls, params=None, body=None):
    """Try the new address, then the old one. Returns parsed JSON."""
    key = api_key()
    if not key:
        raise RoutingError("Route service key is missing. Put it in ors key dot txt")
    last = None
    for base in urls:
        url = base + ("?" + urllib.parse.urlencode(params) if params else "")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, headers={
            "Authorization": key,
            "Accept": "application/json, application/geo+json",
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "SmartNav-student-project",
        })
        try:
            with urllib.request.urlopen(req, timeout=config.ORS_TIMEOUT_S) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            last = e
            if e.code in (401, 403):
                raise RoutingError("Route service key was not accepted") from e
            if e.code == 429:
                raise RoutingError("Route service limit reached. Try again in a minute") from e
            if e.code in (400, 404) and "route" in base and "2010" in detail:
                raise RoutingError("No walking route found to that place") from e
            if e.code == 404 or e.code >= 500:
                continue                         # try the other address
            raise RoutingError(f"Route service error {e.code}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = e
            continue
    if isinstance(last, urllib.error.HTTPError):
        raise RoutingError(f"Route service error {last.code}")
    raise RoutingError("The laptop has no internet connection")


def search(text, lat=None, lon=None, size=5):
    """Find places by name (OpenRouteService / Pelias). Near the user first."""
    q = clean_name(text)
    if not q:
        return []
    params = {"text": q, "size": size, "boundary.country": config.ORS_COUNTRY}
    if lat is not None and lon is not None:
        params["focus.point.lat"] = round(lat, 6)
        params["focus.point.lon"] = round(lon, 6)
        # stay within walking range so "Library" doesn't find one in another city
        params["boundary.circle.lat"] = round(lat, 6)
        params["boundary.circle.lon"] = round(lon, 6)
        params["boundary.circle.radius"] = config.SEARCH_RADIUS_KM
    data = _request(GEOCODE_URLS, params=params)
    out = []
    for f in data.get("features", []):
        plon, plat = f["geometry"]["coordinates"][:2]
        props = f.get("properties", {})
        item = {"name": props.get("name") or props.get("label") or q,
                "label": props.get("label") or props.get("name") or q,
                "lat": plat, "lon": plon, "source": "search"}
        if lat is not None and lon is not None:
            item["distance_m"] = round(distance_m(lat, lon, plat, plon))
        out.append(item)
    if lat is not None:
        out.sort(key=lambda p: p.get("distance_m", 0))
    return out


def find_destination(text, lat=None, lon=None):
    """What the user said/typed -> list of candidates (saved places first)."""
    places = list_places(lat, lon)
    hit = match_saved(text, places)
    results = []
    if hit:
        results.append(dict(hit, source="saved", label=hit["name"]))
    if not hit or len(results) < 3:
        try:
            for r in search(text, lat, lon):
                if not hit or distance_m(r["lat"], r["lon"], hit["lat"], hit["lon"]) > 30:
                    results.append(r)
        except RoutingError:
            if not results:
                raise
    return results


# ORS step "type" numbers -> short words (used for speech in Part 7)
STEP_TYPES = {0: "left", 1: "right", 2: "sharp left", 3: "sharp right", 4: "slight left",
              5: "slight right", 6: "straight", 7: "roundabout", 8: "roundabout exit",
              9: "u-turn", 10: "arrive", 11: "depart", 12: "keep left", 13: "keep right"}


def walking_route(from_lat, from_lon, to_lat, to_lon, to_name="destination"):
    """Walking route with turn-by-turn steps.
    Returns {distance_m, duration_s, coords [[lat,lon],...], steps [...], summary}."""
    straight = distance_m(from_lat, from_lon, to_lat, to_lon)
    if straight < config.ARRIVED_RADIUS_M:
        raise RoutingError(f"You are already at {to_name}")
    body = {"coordinates": [[from_lon, from_lat], [to_lon, to_lat]],
            "instructions": True, "language": "en", "units": "m",
            "radiuses": [config.ROUTE_SNAP_RADIUS_M, config.ROUTE_SNAP_RADIUS_M]}
    data = _request(DIRECTIONS_URLS, body=body)
    feats = data.get("features") or []
    if not feats:
        raise RoutingError("No walking route found to that place")
    f = feats[0]
    coords = [[c[1], c[0]] for c in f["geometry"]["coordinates"]]          # -> [lat, lon]
    props = f.get("properties", {})
    summ = props.get("summary", {})
    steps = []
    for seg in props.get("segments", []):
        for s in seg.get("steps", []):
            wp = s.get("way_points", [0, 0])
            i = min(wp[0], len(coords) - 1)
            steps.append({
                "instruction": s.get("instruction", ""),
                "name": s.get("name", "") if s.get("name") not in ("-", None) else "",
                "type": s.get("type"),
                "turn": STEP_TYPES.get(s.get("type"), ""),
                "distance_m": round(s.get("distance", 0)),
                "duration_s": round(s.get("duration", 0)),
                "lat": coords[i][0], "lon": coords[i][1],
                "way_points": wp,
            })
    dist = summ.get("distance", sum(s["distance_m"] for s in steps))
    dur = summ.get("duration", dist / 1.2)
    if straight <= config.DIRECT_MAX_M and dist > config.DETOUR_FACTOR * straight + 50:
        # e.g. 57 m away but the map route is 750 m round the outside: the paths
        # inside this campus / apartment complex are not on the map
        return direct_route(from_lat, from_lon, to_lat, to_lon, to_name, map_route_m=dist)
    route = {"to": {"name": to_name, "lat": to_lat, "lon": to_lon},
             "from": {"lat": from_lat, "lon": from_lon},
             "distance_m": round(dist), "duration_s": round(dur),
             "coords": coords, "steps": steps}
    route["summary"] = route_summary(route)
    return route


COMPASS = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"]


def compass_word(deg):
    return COMPASS[int(((deg % 360) + 22.5) // 45) % 8]


def direct_route(from_lat, from_lon, to_lat, to_lon, to_name, map_route_m=None):
    """Straight-line guidance to a nearby place (Part 7 steers by compass)."""
    d = distance_m(from_lat, from_lon, to_lat, to_lon)
    b = bearing_deg(from_lat, from_lon, to_lat, to_lon)
    route = {"to": {"name": to_name, "lat": to_lat, "lon": to_lon},
             "from": {"lat": from_lat, "lon": from_lon},
             "direct": True, "bearing_deg": round(b),
             "distance_m": round(d), "duration_s": round(d / 1.2),
             "coords": [[from_lat, from_lon], [to_lat, to_lon]],
             "steps": [
                 {"instruction": f"Walk towards {to_name}, {compass_word(b)}", "name": "", "type": 11,
                  "turn": "depart", "distance_m": round(d), "duration_s": round(d / 1.2),
                  "lat": from_lat, "lon": from_lon, "way_points": [0, 1]},
                 {"instruction": f"Arrive at {to_name}", "name": "", "type": 10, "turn": "arrive",
                  "distance_m": 0, "duration_s": 0, "lat": to_lat, "lon": to_lon, "way_points": [1, 1]}]}
    route["summary"] = (f"{to_name} is {say_distance(d)} away, towards the {compass_word(b)}. "
                        f"There is no mapped path here, so I will guide you straight towards it.")
    if map_route_m:
        route["map_route_m"] = round(map_route_m)
    return route


def say_distance(m):
    if m >= 1000:
        km = round(m / 1000, 1)
        return f"{km:g} kilometre" + ("" if km == 1 else "s")
    m = int(round(m / 10.0) * 10) if m >= 30 else int(round(m))
    return f"{m} metre" + ("" if m == 1 else "s")


def say_duration(s):
    mins = max(1, round(s / 60))
    return f"{mins} minute" + ("" if mins == 1 else "s")


def route_summary(route):
    """One sentence the phone speaks after the route is found."""
    text = (f"Route to {route['to']['name']}: {say_distance(route['distance_m'])}, "
            f"about {say_duration(route['duration_s'])} walking.")
    first = next((s for s in route["steps"] if s["type"] != 10), None)
    if first:
        text += " " + spoken_step(first)
    return text


def spoken_step(step):
    """'Head north on Mysore Road for 120 metres' - short and clear."""
    ins = step["instruction"].rstrip(".")
    if step["type"] == 10:
        return "You will arrive at your destination."
    if step["distance_m"] >= 5:
        ins += f" for {say_distance(step['distance_m'])}"
    return ins + "."
