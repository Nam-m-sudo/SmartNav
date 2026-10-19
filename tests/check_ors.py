"""
Checks your OpenRouteService key and internet (run on the laptop, server NOT needed):

    venv\\Scripts\\activate
    python tests\\check_ors.py                      (searches near Nayandahalli)
    python tests\\check_ors.py "Main gate" 12.94 77.52   (your own place and position)
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
import routing  # noqa: E402

text = sys.argv[1] if len(sys.argv) > 1 else "Nayandahalli Metro Station"
lat = float(sys.argv[2]) if len(sys.argv) > 2 else 12.9416      # Nayandahalli area
lon = float(sys.argv[3]) if len(sys.argv) > 3 else 77.5226

print("1) Key file ......", "found" if routing.has_key() else "MISSING - save it as ors_key.txt in the SmartNav folder")
if not routing.has_key():
    sys.exit(1)
try:
    res = routing.search(text, lat, lon)
except routing.RoutingError as e:
    print("2) Place search .. FAILED:", e, e.detail)
    res = [{"label": "test point 400 m away", "name": "test point", "lat": lat + 0.003, "lon": lon + 0.002}]
print(f"2) Place search .. OK, {len(res)} result(s) for '{text}':")
for r in res:
    print(f"     {r['label'][:60]:60s} {r.get('distance_m', '?')} m away")
if not res:
    print("   (nothing found - try another name; saved places will still work)")
    sys.exit(0)
best = res[0]
try:
    route = routing.walking_route(lat, lon, best["lat"], best["lon"], best["name"])
except routing.RoutingError as e:
    print("3) Walking route . FAILED:", e)
    sys.exit(1)
kind = "DIRECT (both map services failed)" if route.get("fallback") else route.get("provider", "direct")
print(f"3) Walking route . {kind}: {route['distance_m']} m, {round(route['duration_s'] / 60)} min, {len(route['steps'])} steps")
for line in routing.last_route_errors:
    print("     problem ->", line)
try:
    b = routing._osrm_route(lat, lon, best["lat"], best["lon"], best["name"])
    print(f"4) Backup router  OK (OSRM): {b['distance_m']} m, {len(b['steps'])} steps")
except routing.RoutingError as e:
    print("4) Backup router  FAILED:", e, e.detail)
for s in route["steps"][:6]:
    print(f"     - {s['instruction']} ({s['distance_m']} m)")
print("\nSpoken summary:", route["summary"])
print("\nPASS - OpenRouteService is working with your key." if route.get("provider") == "ORS"
      else "\nNOTE - OpenRouteService did not answer; the app will use the backup shown above.")
