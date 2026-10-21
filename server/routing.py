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
    """Problem the phone should SAY (short). .detail = technical reason for the laptop log."""
    def __init__(self, msg, detail=""):
        super().__init__(msg)
        self.detail = detail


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
    raise RoutingError("Route service not reachable", detail=_why(last))


def _why(e):
    """Short technical reason for the laptop log (timed out / DNS / SSL ...)."""
    r = getattr(e, "reason", e)
    return f"{type(r).__name__}: {r}"[:160]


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
    """What the user said/typed -> list of candidates.
    Order: saved places, then OpenStreetMap names near you (Overpass), then
    OpenRouteService search. Near duplicates (< 40 m apart) are dropped."""
    places = list_places(lat, lon)
    hit = match_saved(text, places)
    results = []
    if hit:
        results.append(dict(hit, source="saved", label=hit["name"]))
    errors, tried = [], 0
    if lat is not None and lon is not None:
        tried += 1
        try:
            results += osm_search(text, lat, lon)
        except RoutingError as e:
            errors.append(e)
    if len(results) < 3:
        tried += 1
        try:
            results += search(text, lat, lon)
        except RoutingError as e:
            errors.append(e)
    out = []
    for r in results:                         # drop near-duplicates, keep the first (best) one
        if all(distance_m(r["lat"], r["lon"], o["lat"], o["lon"]) > 40 or r.get("source") == "saved"
               for o in out):
            out.append(r)
    if not out and errors and len(errors) == tried:     # every source failed (e.g. no internet)
        raise errors[0]
    return out[:6]


# ---------------------------------------------------------------------------
# OpenStreetMap search around you (Overpass) - finds small local places the
# ORS search index misses ("Starbucks" in the mall next door, metro stations
# named differently on the map, shops, gates, parks...). Free, no key.
# ---------------------------------------------------------------------------
OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
_STOP_WORDS = {"the", "and", "near", "next", "my", "to", "of", "for", "in", "at", "on", "a", "an",
               "please", "take", "me", "go", "find", "nearest", "apartment", "bangalore", "bengaluru"}
# words that describe WHAT a place is -> matched against its OpenStreetMap tags
_TAG_WORDS = {
    "metro": ["metro station", "subway", "station"], "station": ["station"], "bus": ["bus stop", "bus station"],
    "stop": ["bus stop"], "mall": ["mall"], "hospital": ["hospital"], "clinic": ["clinic"],
    "school": ["school"], "college": ["college", "university"], "park": ["park"], "temple": ["temple"],
    "atm": ["atm"], "bank": ["bank"], "cafe": ["cafe"], "pharmacy": ["pharmacy", "chemist"],
    "parking": ["parking"], "gate": ["gate", "entrance"], "library": ["library"], "canteen": ["canteen", "food court"],
}


def _tokens(text):
    return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) >= 3 and w not in _STOP_WORDS]


def _tag_words(tags):
    """OpenStreetMap tags -> plain words: railway=station + station=subway -> 'metro station subway'."""
    words = []
    for k in ("amenity", "shop", "railway", "station", "public_transport", "leisure", "tourism",
              "building", "highway", "entrance", "barrier", "healthcare"):
        v = tags.get(k)
        if v and v not in ("yes", "no"):
            words += v.replace("_", " ").split()
    if tags.get("station") == "subway" or tags.get("subway") == "yes" or tags.get("railway") == "subway_entrance":
        words += ["metro", "station"]
    if tags.get("highway") == "bus_stop":
        words += ["bus", "stop"]
    if tags.get("shop") == "mall":
        words += ["mall"]
    return words


def _match_score(query_tokens, name, tag_words):
    """0..1: how well a place matches the spoken words. Each spoken word is
    compared with each word of the place name (and its type), allowing small
    spelling / speech-recognition mistakes."""
    name_tokens = _tokens(name) + [w for w in tag_words if len(w) >= 3]
    if not name_tokens or not query_tokens:
        return 0.0
    total = 0.0
    for q in query_tokens:
        best = 0.0
        for n in name_tokens:
            if q == n:
                best = 1.0
                break
            if len(q) >= 4 and (n.startswith(q) or q.startswith(n)):
                best = max(best, 0.9)
            best = max(best, difflib.SequenceMatcher(None, q, n).ratio())
        total += best if best >= 0.6 else 0.0
    return total / len(query_tokens)


def osm_search(text, lat, lon, radius_m=None):
    toks = _tokens(clean_name(text))
    if not toks:
        return []
    radius_m = radius_m or config.OSM_SEARCH_RADIUS_M
    # match names on the first letters of each word (survives most spelling mistakes)
    stems = sorted({re.escape(t[:4]) for t in toks})
    rx = "|".join(stems)
    around = f"(around:{int(radius_m)},{lat:.6f},{lon:.6f})"
    parts = [f'nwr{around}["name"~"{rx}",i];', f'nwr{around}["name:en"~"{rx}",i];']
    if {"metro", "station"} & set(toks):
        parts.append(f'nwr{around}["station"="subway"];')
        parts.append(f'nwr{around}["railway"="station"];')
    if {"bus", "stop"} & set(toks):
        parts.append(f'nwr{around}["highway"="bus_stop"];')
    query = f"[out:json][timeout:{config.OVERPASS_TIMEOUT_S}];({''.join(parts)});out center tags 120;"
    data = _overpass(query)
    out = []
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        name = tags.get("name:en") or tags.get("name")
        if not name:
            continue
        plat = el.get("lat") or (el.get("center") or {}).get("lat")
        plon = el.get("lon") or (el.get("center") or {}).get("lon")
        if plat is None or plon is None:
            continue
        score = max(_match_score(toks, tags.get("name", ""), _tag_words(tags)),
                    _match_score(toks, tags.get("name:en", ""), _tag_words(tags)))
        if score < config.OSM_MIN_SCORE:
            continue
        d = distance_m(lat, lon, plat, plon)
        kind = " ".join(_tag_words(tags)[:2])
        out.append({"name": name, "label": name + (f" ({kind})" if kind else ""), "lat": plat, "lon": plon,
                    "distance_m": round(d), "score": round(score, 2), "source": "map"})
    # best match first; among equally good matches, the nearest
    out.sort(key=lambda r: (-round(r["score"], 1), r["distance_m"]))
    return out[:5]


def _overpass(query):
    last = None
    for url in OVERPASS_URLS:
        req = urllib.request.Request(url, data=urllib.parse.urlencode({"data": query}).encode(),
                                     headers={"User-Agent": "SmartNav-student-project"})
        try:
            with urllib.request.urlopen(req, timeout=config.OVERPASS_TIMEOUT_S) as r:
                return json.loads(r.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            last = e
            continue
    raise RoutingError("Map search is not reachable right now")


# ---------------------------------------------------------------------------
# Recorded paths ("Record a path"): walk a path once, be guided along it later
# ---------------------------------------------------------------------------
def _load_paths():
    try:
        return json.loads(config.PATHS_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def path_quality(q):
    """Recording quality from the phone's GPS numbers -> 'good' / 'ok' / 'weak'."""
    q = q or {}
    med = q.get("median_acc_m")
    kept, skipped = q.get("kept") or 0, q.get("skipped") or 0
    frac = skipped / max(1, kept + skipped)
    if med is None:
        return "unknown", frac
    if med <= config.PATH_GOOD_ACC_M and frac < 0.2:
        return "good", frac
    if med <= config.PATH_OK_ACC_M and frac < 0.4:
        return "ok", frac
    return "weak", frac


def _add_endpoint(places, name, lat, lon, key, end):
    """A path end becomes a saved place. One place can be the end of SEVERAL
    paths (e.g. 'Main gate' -> library, 'Main gate' -> canteen): it keeps a
    list of (path, which end) and the route picks the right path later."""
    for p in places:
        if p["name"].lower() == name.lower():
            links = [l for l in p.get("paths") or ([[p["path"], "end"]] if p.get("path") else [])
                     if l[0] != key]
            if not links:                      # was a plain place (or only this path) -> becomes the path end
                p.update(lat=round(lat, 7), lon=round(lon, 7))
            p["paths"] = links + [[key, end]]
            p["path"] = p["paths"][0][0]
            p["saved"] = time.strftime("%Y-%m-%d %H:%M")
            return
    places.append({"name": name, "lat": round(lat, 7), "lon": round(lon, 7), "path": key,
                   "paths": [[key, end]], "saved": time.strftime("%Y-%m-%d %H:%M")})


def save_path(name, points, start_name=None, quality=None):
    """points = [[lat, lon], ...] in walking order.
    name       = the DESTINATION (where you stopped recording)
    start_name = where you started (optional)
    Both ends are saved as places, so you can later say either name and be
    guided along the path in that direction."""
    end_name = clean_name(name)
    start_name = clean_name(start_name or "")
    if not end_name:
        raise RoutingError("Please give the path a name")
    if start_name and start_name.lower() == end_name.lower():
        raise RoutingError("The start and the end have the same name. Please use two different names")
    pts = _thin([[float(a), float(b)] for a, b in points], config.PATH_MIN_STEP_M)
    if len(pts) < 2 or path_length(pts) < config.PATH_MIN_LENGTH_M:
        raise RoutingError("The recorded path is too short. Walk a bit further while recording")
    key = f"{start_name} to {end_name}" if start_name else end_name
    grade, frac = path_quality(quality)
    with _lock:
        paths = _load_paths()
        paths[key] = {"points": pts, "length_m": round(path_length(pts)),
                      "start": start_name or None, "end": end_name,
                      "quality": grade, "gps": quality or {},
                      "saved": time.strftime("%Y-%m-%d %H:%M")}
        config.PATHS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = config.PATHS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(paths, indent=1), encoding="utf-8")
        tmp.replace(config.PATHS_FILE)
        places = _load_places()
        _add_endpoint(places, end_name, pts[-1][0], pts[-1][1], key, "end")
        if start_name:
            _add_endpoint(places, start_name, pts[0][0], pts[0][1], key, "start")
        _save_places(places)
    return {"name": key, "start": start_name or None, "end": end_name,
            "length_m": round(path_length(pts)), "quality": grade, "skipped_frac": round(frac, 2),
            "median_acc_m": (quality or {}).get("median_acc_m")}


def list_paths():
    return [{"name": k, "start": v.get("start"), "end": v.get("end", k), "length_m": v["length_m"],
             "quality": v.get("quality", "unknown"), "saved": v.get("saved")}
            for k, v in _load_paths().items()]


def delete_path(name):
    with _lock:
        paths = _load_paths()
        if name not in paths:
            return False
        del paths[name]
        config.PATHS_FILE.write_text(json.dumps(paths, indent=1), encoding="utf-8")
        kept = []
        for p in _load_places():
            links = p.get("paths") or ([[p["path"], "end"]] if p.get("path") else None)
            if links is None:
                kept.append(p)                        # an ordinary saved place
                continue
            links = [l for l in links if l[0] != name]
            if links:                                 # still the end of another path
                p["paths"], p["path"] = links, links[0][0]
                kept.append(p)
        _save_places(kept)
    return True


def route_to_place(from_lat, from_lon, to):
    """Destination is a recorded-path end: choose WHICH path and WHICH direction.
    to = {"name", "path", "paths": [[path, "start"|"end"], ...]}"""
    links = to.get("paths") or [[to["path"], None]]
    paths = _load_paths()
    best = None
    for key, end in links:
        if key not in paths:
            continue
        pts = paths[key]["points"]
        near = min(distance_m(from_lat, from_lon, *p) for p in pts)     # how far you are from this path
        if best is None or near < best[0]:
            best = (near, key, end)
    if best is None:
        raise RoutingError("That recorded path was not found")
    return path_route(from_lat, from_lon, best[1], toward=best[2])


def path_length(pts):
    return sum(distance_m(*pts[i], *pts[i + 1]) for i in range(len(pts) - 1))


def _thin(pts, min_step):
    out = [pts[0]]
    for p in pts[1:]:
        if distance_m(*out[-1], *p) >= min_step:
            out.append(p)
    if len(pts) > 1 and out[-1] != pts[-1]:
        out.append(pts[-1])
    return out


def _simplify(coords, tol_m):
    """Douglas-Peucker on [lat, lon] points -> indices of the points to keep."""
    if len(coords) < 3:
        return list(range(len(coords)))
    lat0 = coords[0][0]
    kx = 111320 * math.cos(math.radians(lat0))
    xy = [((c[1] - coords[0][1]) * kx, (c[0] - lat0) * 111320) for c in coords]

    def rdp(a, b):
        (x1, y1), (x2, y2) = xy[a], xy[b]
        dx, dy = x2 - x1, y2 - y1
        norm = math.hypot(dx, dy) or 1e-9
        best, idx = 0.0, None
        for i in range(a + 1, b):
            d = abs(dy * (xy[i][0] - x1) - dx * (xy[i][1] - y1)) / norm
            if d > best:
                best, idx = d, i
        if idx is None or best < tol_m:
            return [a, b]
        return rdp(a, idx)[:-1] + rdp(idx, b)

    return rdp(0, len(coords) - 1)


def _turn_word(delta):
    a = abs(delta)
    side = "right" if delta > 0 else "left"
    if a < 60:
        return f"slight {side}", (5 if delta > 0 else 4)
    if a > 140:
        return "u-turn", 9
    return side, (1 if delta > 0 else 0)


def path_route(from_lat, from_lon, path_name, toward=None):
    """Route that follows a recorded path from where you are now.
    toward = "end"   -> walk it the way it was recorded (to its end name)
             "start" -> walk it backwards (to its start name)
             None    -> old paths: whichever end you are further from
    Turns are found where the path changes direction by more than PATH_TURN_DEG."""
    paths = _load_paths()
    if path_name not in paths:
        raise RoutingError("That recorded path was not found")
    info = paths[path_name]
    pts = info["points"]
    end_name = info.get("end") or path_name
    start_name = info.get("start") or ("the start of " + end_name)
    if toward is None:      # (lets one old recording work in both directions)
        toward = "start" if distance_m(from_lat, from_lon, *pts[-1]) < distance_m(from_lat, from_lon, *pts[0]) else "end"
    if toward == "start":
        pts = pts[::-1]
        to_name = start_name
    else:
        to_name = end_name
    i0 = min(range(len(pts)), key=lambda i: distance_m(from_lat, from_lon, *pts[i]))
    if i0 == len(pts) - 1:
        raise RoutingError(f"You are already at {to_name}")
    off = distance_m(from_lat, from_lon, *pts[i0])
    coords = ([[from_lat, from_lon]] if off > 3 else []) + pts[i0:]
    coords = _thin(coords, 2.0)
    # cumulative distance along the path
    cum = [0.0]
    for i in range(1, len(coords)):
        cum.append(cum[-1] + distance_m(*coords[i - 1], *coords[i]))
    total = cum[-1]

    # GPS wobbles by a few metres, so first SIMPLIFY the line (Douglas-Peucker):
    # keep only the points where it really bends by more than PATH_SIMPLIFY_M.
    key = _simplify(coords, config.PATH_SIMPLIFY_M)
    turns = []
    for k in range(1, len(key) - 1):
        i_prev, i, i_next = key[k - 1], key[k], key[k + 1]
        if cum[i] - cum[i_prev] < 4 or cum[i_next] - cum[i] < 4:
            continue                                   # tiny zig-zag, not a real turn
        b1 = bearing_deg(*coords[i_prev], *coords[i])
        b2 = bearing_deg(*coords[i], *coords[i_next])
        delta = (b2 - b1 + 540) % 360 - 180
        if abs(delta) >= config.PATH_TURN_DEG:
            turns.append((i, delta))

    first_key = key[1] if len(key) > 1 else len(coords) - 1
    start_b = bearing_deg(*coords[0], *coords[first_key])
    # distances measured along the SIMPLIFIED line (the wobbly raw points make
    # the path look ~20% longer than it is)
    kcum = {key[0]: 0.0}
    for a_, b_ in zip(key, key[1:]):
        kcum[b_] = kcum[a_] + distance_m(*coords[a_], *coords[b_])
    total = kcum[key[-1]]
    marks = [(0, None)] + turns + [(len(coords) - 1, None)]
    steps = []
    for k, (i, delta) in enumerate(marks[:-1]):
        nxt = marks[k + 1][0]
        seg = round(kcum[nxt] - kcum[i])
        if delta is None:
            ins, typ, turn = f"Head {compass_word(start_b)} along the recorded path", 11, "depart"
        else:
            turn, typ = _turn_word(delta)
            ins = "Make a u-turn" if typ == 9 else f"Turn {turn}"
        steps.append({"instruction": ins, "name": "", "type": typ, "turn": turn, "distance_m": seg,
                      "duration_s": round(seg / 1.2), "lat": coords[i][0], "lon": coords[i][1],
                      "way_points": [i, nxt]})
    end = len(coords) - 1
    steps.append({"instruction": f"Arrive at {to_name}", "name": "", "type": 10, "turn": "arrive",
                  "distance_m": 0, "duration_s": 0, "lat": coords[end][0], "lon": coords[end][1],
                  "way_points": [end, end]})
    route = {"to": {"name": to_name, "lat": coords[end][0], "lon": coords[end][1]},
             "from": {"lat": from_lat, "lon": from_lon}, "recorded": True, "path": path_name,
             "distance_m": round(total), "duration_s": round(total / 1.2), "coords": coords, "steps": steps}
    route["summary"] = (f"Following your recorded path to {to_name}: {say_distance(total)}, "
                        f"{len(turns)} turn{'s' if len(turns) != 1 else ''}. " + spoken_step(steps[0]))
    if off > 25:
        route["summary"] += f" The path starts {say_distance(off)} from you."
    if info.get("quality") == "weak":
        route["summary"] += " This path was recorded with weak GPS, so turns may come a little early or late."
    return route


# ORS step "type" numbers -> short words (used for speech in Part 7)
STEP_TYPES = {0: "left", 1: "right", 2: "sharp left", 3: "sharp right", 4: "slight left",
              5: "slight right", 6: "straight", 7: "roundabout", 8: "roundabout exit",
              9: "u-turn", 10: "arrive", 11: "depart", 12: "keep left", 13: "keep right"}


last_route_errors = []          # why the map services failed last time (for the laptop log)


def walking_route(from_lat, from_lon, to_lat, to_lon, to_name="destination"):
    """Walking route with turn-by-turn steps.
    Returns {distance_m, duration_s, coords [[lat,lon],...], steps [...], summary}.

    Tries, in order:  OpenRouteService (your key)  ->  OSRM foot router (free,
    no key)  ->  straight compass guidance (if the place is within walking
    distance). So a route service being down never leaves the user stuck."""
    global last_route_errors
    straight = distance_m(from_lat, from_lon, to_lat, to_lon)
    if straight < config.ARRIVED_RADIUS_M:
        raise RoutingError(f"You are already at {to_name}")
    errors, route = [], None
    for provider, fn in (("ORS", _ors_route), ("OSRM", _osrm_route)):
        try:
            route = fn(from_lat, from_lon, to_lat, to_lon, to_name)
            route["provider"] = provider
            break
        except RoutingError as e:
            errors.append(f"{provider}: {e}" + (f" ({e.detail})" if e.detail else ""))
    last_route_errors = errors
    if route is None:
        if straight <= config.WALK_MAX_KM * 1000:
            r = direct_route(from_lat, from_lon, to_lat, to_lon, to_name)
            r["fallback"] = True
            r["summary"] = ("Map routes are not available right now. " +
                            r["summary"].replace(" There is no mapped path here, so I will guide you straight towards it.",
                                                 " I will guide you by direction."))
            return r
        raise RoutingError("Route services are not reachable. Check the laptop's internet")
    dist = route["distance_m"]
    if straight <= config.DIRECT_MAX_M and dist > config.DETOUR_FACTOR * straight + 50:
        # e.g. 57 m away but the map route is 750 m round the outside: the paths
        # inside this campus / apartment complex are not on the map
        return direct_route(from_lat, from_lon, to_lat, to_lon, to_name, map_route_m=dist)
    return route


def _make_route(from_lat, from_lon, to_lat, to_lon, to_name, coords, steps, dist, dur):
    route = {"to": {"name": to_name, "lat": to_lat, "lon": to_lon},
             "from": {"lat": from_lat, "lon": from_lon},
             "distance_m": round(dist), "duration_s": round(dur),
             "coords": coords, "steps": steps}
    route["summary"] = route_summary(route)
    return route


def _ors_route(from_lat, from_lon, to_lat, to_lon, to_name):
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
    return _make_route(from_lat, from_lon, to_lat, to_lon, to_name, coords, steps, dist, dur)


# ---------------------------------------------------------------------------
# Backup router: OSRM "foot" server run by FOSSGIS (free, no key, OSM data)
# ---------------------------------------------------------------------------
OSRM_FOOT_URLS = ["https://routing.openstreetmap.de/routed-foot/route/v1/driving/"]
OSRM_MOD = {"left": 0, "right": 1, "sharp left": 2, "sharp right": 3, "slight left": 4,
            "slight right": 5, "straight": 6, "uturn": 9}


def _osrm_route(from_lat, from_lon, to_lat, to_lon, to_name):
    q = (f"{from_lon:.6f},{from_lat:.6f};{to_lon:.6f},{to_lat:.6f}"
         "?overview=full&geometries=geojson&steps=true")
    last = None
    for base in OSRM_FOOT_URLS:
        req = urllib.request.Request(base + q, headers={"User-Agent": "SmartNav-student-project (navigation aid)"})
        try:
            with urllib.request.urlopen(req, timeout=config.ORS_TIMEOUT_S) as r:
                data = json.loads(r.read().decode("utf-8"))
            break
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            last = e
    else:
        raise RoutingError("Backup route service not reachable", detail=_why(last))
    if data.get("code") != "Ok" or not data.get("routes"):
        raise RoutingError("No walking route found to that place", detail=str(data.get("code")))
    rt = data["routes"][0]
    coords = [[c[1], c[0]] for c in rt["geometry"]["coordinates"]]
    steps = []
    for s in rt["legs"][0]["steps"]:
        m = s.get("maneuver", {})
        lon, lat = m.get("location", [coords[0][1], coords[0][0]])
        idx = min(range(len(coords)), key=lambda k: (coords[k][0] - lat) ** 2 + (coords[k][1] - lon) ** 2)
        kind, mod, name = m.get("type", ""), m.get("modifier", "straight"), s.get("name", "")
        if kind == "depart":
            typ, text = 11, f"Head {compass_word(m.get('bearing_after', 0))}" + (f" on {name}" if name else "")
        elif kind == "arrive":
            typ, text = 10, "Arrive at your destination"
        elif kind in ("roundabout", "rotary"):
            typ, text = 7, "Enter the roundabout" + (f" and take exit {m['exit']}" if m.get("exit") else "")
        else:
            typ = OSRM_MOD.get(mod, 6)
            text = ("Continue straight" if typ == 6 else "Make a u-turn" if typ == 9 else f"Turn {mod}")
            text += f" onto {name}" if name else ""
        steps.append({"instruction": text, "name": name, "type": typ, "turn": STEP_TYPES.get(typ, ""),
                      "distance_m": round(s.get("distance", 0)), "duration_s": round(s.get("duration", 0)),
                      "lat": lat, "lon": lon, "way_points": [idx, idx]})
    # OSRM's foot "duration" uses ~5 km/h; keep it
    return _make_route(from_lat, from_lon, to_lat, to_lon, to_name, coords, steps,
                       rt.get("distance", 0), rt.get("duration", rt.get("distance", 0) / 1.2))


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
