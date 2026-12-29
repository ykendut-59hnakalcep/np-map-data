"""Write a neighbouring region XX next to the fixture's HU route files (synthetic, not real data), as a Geofabrik
extract on the other side of a border would give: XX holds only the border way wb, with a route of its own (r99, red)
and r5's direction unknown (its other member way is outside XX). route_segments.py must join both.
Search input of XX: a shorter copy of r5 reaching further east (search_index.py keeps HU's longer copy and joins the
bboxes), a copy of HU's peak row (one row per osm id: the first region, HU, keeps it) and XX's own village.

Protected areas of XX: Landscape B, counted in both countries (merge_features.py must join the codes), and Outside E, which
only XX counts.

Usage: make_border.py WORK_DIR   (after build_region.py on tests/make_fixture.py output)
"""
import json, os, sys

work = sys.argv[1]
with open(os.path.join(work, "HU-route-ways.geojsonseq"), encoding="utf-8") as f:
    wb = next(feat for feat in map(json.loads, f) if feat["geometry"]["coordinates"][0] == [19.5, 47.5])
assert wb["properties"]["routes"] == {"r5": 1, "r6": 0}, wb["properties"]
wb["properties"]["routes"] = {"r5": 0, "r6": 0, "r99": 1}
with open(os.path.join(work, "HU-route-rels.json"), encoding="utf-8") as f:
    rels = json.load(f)
xx = {"r5": rels["r5"], "r6": rels["r6"], "r99": {"osm_id": "r99", "ref": "X", "network": "lwn", "osmc_color": "red"}}
with open(os.path.join(work, "XX-route-ways.geojsonseq"), "w", encoding="utf-8") as f:
    f.write(json.dumps(wb) + "\n")
with open(os.path.join(work, "XX-route-rels.json"), "w", encoding="utf-8") as f:
    json.dump(xx, f, ensure_ascii=False)
with open(os.path.join(work, "HU-features.geojsonseq"), encoding="utf-8") as f:
    parks = [a for a in map(json.loads, f) if a["properties"]["name"] in ("Landscape B", "Outside E")]
with open(os.path.join(work, "XX-features.geojsonseq"), "w", encoding="utf-8") as f:
    for a in parks:
        a["properties"]["countries"] = "XX"
        f.write(json.dumps(a, ensure_ascii=False) + "\n")
with open(os.path.join(work, "HU-search.jsonl"), encoding="utf-8") as f:
    hu = {r["osm"]: r for r in map(json.loads, f)}
peak = next(r for r in hu.values() if r["kind"] == 30)
r5 = {**hu["r5"], "lon": 20.0, "bbox": [19.9, 47.5, 20.1, 47.5], "sub": None, "extra": {**hu["r5"]["extra"], "len": 0.1}}
village = {"osm": "n999999", "kind": 3, "name": {"name": "Határfalu"}, "alt": [], "lon": 21.2, "lat": 47.5, "bbox": None,
           "sub": "XX-AA", "extra": {}}
with open(os.path.join(work, "XX-search.jsonl"), "w", encoding="utf-8") as f:
    for r in (r5, peak, village):
        f.write(json.dumps(r, ensure_ascii=False) + "\n")
with open(os.path.join(work, "XX-search-supers.json"), "w", encoding="utf-8") as f:
    json.dump({}, f)
