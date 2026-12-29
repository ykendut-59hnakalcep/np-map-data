"""config/areas-low-zoom.json on synthetic areas (check_low_zoom.py OUT_DIR): all shapes stay, small ones lose their data below z6."""
import json, os, subprocess, sys

out, cfg = sys.argv[1], json.load(open("config/areas-low-zoom.json", encoding="utf-8"))
os.makedirs(out, exist_ok=True)
sizes = {"r1": 2.0, "r2": 10.0, "r3": 500.0}   # km2 in area_km2; drawn large, so tippecanoe itself drops none
with open(f"{out}/in.geojsonseq", "w") as f:
    for i, (osm_id, km2) in enumerate(sizes.items()):
        x = 10 + 2 * i
        ring = [[x, 47], [x + 1, 47], [x + 1, 48], [x, 48], [x, 47]]
        f.write(json.dumps({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]}, "properties": {
            "osm_id": osm_id, "category": "IV", "name": osm_id, "area_km2": km2, "website": "https://example.org"}}) + "\n")
tip = os.path.expanduser("~/tippecanoe/")
subprocess.run([tip + "tippecanoe", "-q", "--force", "-o", f"{out}/a.pmtiles", "-l", "protected_areas", "-z8", *cfg["options"],
                "-j", json.dumps(cfg["filter"]), f"{out}/in.geojsonseq"], check=True)
for z, tappable, link in ((4, {"r3"}, False), (5, {"r2", "r3"}, False), (6, set(sizes), False), (7, set(sizes), True)):
    text = subprocess.run([tip + "tippecanoe-decode", "-c", f"-Z{z}", f"-z{z}", f"{out}/a.pmtiles"], check=True, capture_output=True, text=True).stdout
    props = [json.loads(line.rstrip(","))["properties"] for line in text.splitlines() if line.startswith('{ "type": "Feature"') or line.startswith('{"type":"Feature"')]
    assert props and all(p["category"] == "IV" for p in props), text[:500]
    assert {p["osm_id"] for p in props if "osm_id" in p} == tappable, (z, props)
    assert all(("name" in p) == ("osm_id" in p) == ("area_km2" in p) for p in props), (z, props)
    assert any("osm_id" not in p for p in props) == (z < 6), (z, props)
    assert any("website" in p for p in props) == link, (z, props)
print("low zoom ok")
