"""Check the outputs built from tests/make_fixture.py (synthetic data). See README "Test".

Usage: check_fixture.py WORK_DIR
Always checks <WORK>/HU-*.{json,geojsonseq}; if present also the merged files, PMTiles headers and manifest.json.
"""
import json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
from build_region import distance_km, osmc_color  # noqa: E402

work = sys.argv[1]


def read_seq(name):
    with open(os.path.join(work, name), encoding="utf-8") as f:
        return {(feat := json.loads(line))["properties"]["osm_id"]: feat for line in f}


def near(a, b):
    return abs(a - b) <= 0.01 * b


# Parsers
assert osmc_color("Blue:white:blue_bar") == "blue" and osmc_color("grey:white") == "gray"
assert osmc_color("violet:white") is None and osmc_color("") is None and osmc_color(None) is None
assert distance_km("12,5 km") == 12.5 and distance_km("800 m") == 0.8 and distance_km("3") == 3.0
assert distance_km("1 mi") == 1.61 and distance_km("about 5 km") is None and distance_km(None) is None

# Stats and protected areas (Q1, Q2): C (protect_class 22) excluded, overlap of A (II) and B (V) counted in II
with open(os.path.join(work, "HU-stats.json"), encoding="utf-8") as f:
    st = json.load(f)
assert st["area_count"] == 3, st["area_count"]
assert near(st["by_category_km2"]["II"], 1342.8) and near(st["by_category_km2"]["V"], 3009.3), st["by_category_km2"]
assert [s["iso3166_2"] for s in st["subdivisions"]] == ["HU-AA", "HU-BB"]
areas = read_seq("HU-features.geojsonseq")
assert len(areas) == 3 and "Cultural C (excluded)" not in {a["properties"].get("name") for a in areas.values()}

# Routes (Q10, G21): bicycle excluded, super-route without ways skipped, repeated member used once
routes = read_seq("HU-routes.geojsonseq")
assert sorted(routes) == ["r5", "r6", "r9"], sorted(routes)
e, foot, odd = routes["r5"], routes["r6"], routes["r9"]
assert e["properties"] == {"osm_id": "r5", "name": "Trail E", "name:hu": "E túra", "ref": "K", "network": "rwn",
                           "osmc_color": "blue", "distance": 12.5}, e["properties"]
assert e["geometry"]["type"] == "LineString" and sorted(x for x, _ in e["geometry"]["coordinates"]) == [19.1, 19.3, 19.5, 19.9]
assert "tippecanoe" not in e
assert foot["properties"] == {"osm_id": "r6", "network": "lwn", "osmc_color": "gray", "distance": 0.8}, foot["properties"]
assert foot["tippecanoe"] == {"minzoom": 10}
assert odd["properties"] == {"osm_id": "r9", "name": "Odd colour", "network": "nwn"}, odd["properties"]
print("region outputs OK")

# Merge (the CI test feeds HU-routes twice and HU-features twice): one feature per osm_id, same geometry
for merged, single in (("all.geojsonseq", areas), ("all.routes.geojsonseq", routes)):
    if os.path.exists(os.path.join(work, merged)):
        m = read_seq(merged)
        with open(os.path.join(work, merged), encoding="utf-8") as f:
            assert sum(1 for _ in f) == len(single), f"{merged}: duplicate osm_ids"
        for k, feat in single.items():
            assert m[k]["properties"] == feat["properties"], k
            if feat["geometry"]["type"] == "LineString":
                assert sorted(map(tuple, m[k]["geometry"]["coordinates"])) == sorted(map(tuple, feat["geometry"]["coordinates"])), k
        print(f"{merged} OK")

# PMTiles headers (v3: min_zoom at byte 100, max_zoom at 101) and manifest
man_path = os.path.join(work, "manifest.json")
if os.path.exists(man_path):
    with open(man_path, encoding="utf-8") as f:
        man = json.load(f)
    assert man["schema_version"] == 1
    r = man["files"]["routes"]
    assert r["source_layer"] == "routes" and r["name"] == f"routes-{man['build']}.pmtiles" and r["url"].endswith("/" + r["name"])
    assert man["files"]["protected_areas"]["source_layer"] == "protected_areas" and "stats" in man["files"]
    # Service switches: default = Nominatim URL; services.yml "off" stores null and touches nothing else;
    # the next build keeps null (a removed key would turn it back on); a URL turns it on again
    nom = "https://nominatim.openstreetmap.org/reverse"
    assert man["services"] == {"reverse_geocode": nom}, man.get("services")
    import shutil, tempfile  # noqa: E401
    from publish import services, set_service  # noqa: E402
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "manifest.json")
        shutil.copy(man_path, p)
        set_service(p, "reverse_geocode", "off")
        with open(p, encoding="utf-8") as f:
            off = json.load(f)
        assert off == {**man, "services": {"reverse_geocode": None}}, off
        assert services(p) == {"reverse_geocode": None}
        set_service(p, "reverse_geocode", "https://proxy.example/reverse")
        assert services(p) == {"reverse_geocode": "https://proxy.example/reverse"}
        for bad in ("http://nominatim.openstreetmap.org/reverse", "", "https://", "https://a b", "false", "https://h/r?x=1", "https://h/r#f", "https://u@h/r"):
            try:
                set_service(p, "reverse_geocode", bad)
            except AssertionError:
                continue
            raise AssertionError(f"accepted {bad!r}")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({**man, "services": None}, f)
        assert services(p) == services(None) == services(os.path.join(d, "missing.json")) == {"reverse_geocode": nom}
        set_service(p, "reverse_geocode", "off")  # also works on "services": null
        assert services(p) == {"reverse_geocode": None}
    with open(os.path.join(work, r["name"]), "rb") as f:
        h = f.read(127)
    assert h[:7] == b"PMTiles" and h[7] == 3 and (h[100], h[101]) == (8, 14), (h[:8], h[100], h[101])
    assert r["bytes"] == os.path.getsize(os.path.join(work, r["name"]))
    # tile_stats.py reader: zooms 8-14 present; the fixture lines (lon 19.1-19.9, lat 47.5) lie in z8 tiles x 141-142, y 89
    from tile_stats import stats  # noqa: E402
    per = stats(os.path.join(work, r["name"]))
    assert sorted(per) == list(range(8, 15)), sorted(per)
    assert per[8][2][1] in ("8/141/89", "8/142/89"), per[8]
    print("manifest and routes PMTiles OK")
