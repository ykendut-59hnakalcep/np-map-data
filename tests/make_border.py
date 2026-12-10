"""Write a neighbouring region XX next to the fixture's HU route files (synthetic, not real data), as a Geofabrik
extract on the other side of a border would give: XX holds only the border way wb, with a route of its own (r99, red)
and r5's direction unknown (its other member way is outside XX). route_segments.py must join both.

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
