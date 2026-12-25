"""Check the outputs built from tests/make_fixture.py (synthetic data). See README "Test".

Usage: check_fixture.py WORK_DIR
Always checks <WORK>/HU-*.{json,geojsonseq}; if present also the merged files, PMTiles headers and manifest.json.
"""
import json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
from build_region import bike_lanes, distance_km, osmc_color, route_color  # noqa: E402

work = sys.argv[1]


def read_seq(name):
    with open(os.path.join(work, name), encoding="utf-8") as f:
        return {(feat := json.loads(line))["properties"]["osm_id"]: feat for line in f}


def near(a, b):
    return abs(a - b) <= 0.01 * b


# Parsers
assert osmc_color("Blue:white:blue_bar") == "blue" and osmc_color("grey:white") == "gray"
assert osmc_color("violet:white") is None and osmc_color("") is None and osmc_color(None) is None
assert osmc_color("black:blue:blue_rectangle") == "blue" and osmc_color("white::white_dot:1:black") == "white"
assert osmc_color("black:white:black_bar") == "black" and osmc_color("black") == "black" and osmc_color("red:white:blue_bar") == "red"
assert route_color({"jel": "kt"}) == "blue" and route_color({"jel": "t"}) is None and route_color({"colour": "Grey"}) == "gray"
assert route_color({"osmc:symbol": "red:white:red_bar", "colour": "blue", "jel": "z"}) == "red" and route_color({}) is None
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
# cover_box (park packs): z10 tiles of the area's bounds plus one tile around, "x_first,y_first,x_last,y_last". Park A
# 19.2-19.6 x 47.2-47.6 lies in columns 566-567 (566.6, 567.8) and rows 357-359 (357.7, 359.3)
boxes = {a["properties"]["name"]: a["properties"]["cover_box"] for a in areas.values()}
assert boxes == {"Park A": "565,356,568,360", "Landscape B": "566,355,571,359", "Reserve D": "569,355,572,358"}, boxes

# Routes (Q10, G21): bicycle/mtb only in the cycling files, super-route without ways skipped, repeated member used
# once, colour fallbacks
with open(os.path.join(work, "HU-route-rels.json"), encoding="utf-8") as f:
    rels = json.load(f)
assert sorted(rels) == ["r10", "r11", "r12", "r13", "r14", "r22", "r23", "r5", "r6", "r9"], sorted(rels)
assert rels["r22"] == {"osm_id": "r22", "ref": "L", "network": "lwn"} and rels["r23"] == {"osm_id": "r23"}, (rels["r22"], rels["r23"])
assert rels["r5"] == {"osm_id": "r5", "name": "Trail E", "name:hu": "E túra", "ref": "K", "network": "rwn",
                      "osmc_color": "blue", "distance": 12.5}, rels["r5"]
assert rels["r6"] == {"osm_id": "r6", "network": "lwn", "osmc_color": "gray", "distance": 0.8}, rels["r6"]
assert rels["r9"] == {"osm_id": "r9", "name": "Odd colour", "network": "nwn"}, rels["r9"]
assert rels["r10"] == {"osm_id": "r10", "name": "Jel blue", "network": "lwn", "osmc_color": "blue"}, rels["r10"]
assert rels["r11"] == {"osm_id": "r11", "ref": "R", "network": "rwn", "osmc_color": "red"}, rels["r11"]
assert rels["r12"] == {"osm_id": "r12", "osmc_color": "yellow"}, rels["r12"]
assert rels["r13"] == {"osm_id": "r13", "ref": "K+", "network": "lwn", "osmc_color": "blue"}, rels["r13"]
assert rels["r14"] == {"osm_id": "r14", "network": "rwn", "osmc_color": "green"}, rels["r14"]
# Routes per way with their direction: 1 along the way, -1 against it, 0 unknown (way_directions)
with open(os.path.join(work, "HU-route-ways.geojsonseq"), encoding="utf-8") as f:
    ways = {tuple(w["geometry"]["coordinates"][0]): w["properties"]["routes"] for w in map(json.loads, f)}
assert ways == {(19.1, 47.5): {"r13": 0, "r22": 0, "r23": 0, "r5": 1, "r9": 0}, (19.5, 47.5): {"r5": 1, "r6": 0},  # wa, wb
                (19.1, 47.6): {"r10": -1, "r11": 1, "r12": 1}, (19.7, 47.6): {"r10": 1, "r11": -1, "r12": -1},  # wc, wd
                (20.2, 47.3): {"r14": 0}}, ways                                                         # ring
# Cycling (bicycle/mtb): own files, route type kept, cycling networks only (r16's rwn dropped), proposed r17 left out
with open(os.path.join(work, "HU-cycling-rels.json"), encoding="utf-8") as f:
    crels = json.load(f)
assert crels == {
    "r7": {"osm_id": "r7", "name": "Cycle A", "route": "bicycle", "network": "lcn"},
    "r15": {"osm_id": "r15", "name": "EuroVelo 6", "route": "bicycle", "ref": "EV6", "network": "icn"},
    "r16": {"osm_id": "r16", "name": "MTB red", "route": "mtb", "ref": "M1", "osmc_color": "red"},
    "r18": {"osm_id": "r18", "name": "Cycle B", "route": "bicycle", "ref": "2", "network": "ncn"},
    "r19": {"osm_id": "r19", "route": "mtb", "network": "lcn"},
    "r20": {"osm_id": "r20", "route": "bicycle", "ref": "G", "network": "ncn", "osmc_color": "green"},
    "r21": {"osm_id": "r21", "route": "mtb", "ref": "M2", "network": "rcn", "osmc_color": "blue"}}, crels
with open(os.path.join(work, "HU-cycling-ways.geojsonseq"), encoding="utf-8") as f:
    cways = {tuple(w["geometry"]["coordinates"][0]): w["properties"]["routes"] for w in map(json.loads, f)}
assert cways == {(19.1, 47.5): {"r7": 0, "r15": 1, "r18": 0, "r19": 0, "r20": 0},
                 (19.5, 47.5): {"r15": 1, "r16": 0, "r21": 0}}, cways

# Slot key = the colour the app draws (route_segments.drawn; RouteLayer.kt routeColor, CyclingLayer.kt cyclingColor)
from route_segments import DRAWN_ORDER, drawn  # noqa: E402
assert [drawn(p) for p in ({"osmc_color": "red", "network": "iwn"}, {"network": "iwn"}, {"network": "lwn"}, {})] == ["red", "iwn", "lwn", "lwn"]
assert [drawn(p, True) for p in ({"route": "bicycle", "network": "icn", "osmc_color": "red"}, {"route": "bicycle", "network": "lcn"},
                                 {"route": "bicycle"}, {"route": "mtb", "network": "icn", "osmc_color": "red"})] == ["icn", "lcn", "lcn", "mtb"]
assert all(drawn(p) in DRAWN_ORDER for p in rels.values()) and all(drawn(p, True) in DRAWN_ORDER for p in crels.values())
# Bike lanes: sides along the way direction, one-way and opposite rules, side tag over both over plain
road = {"highway": "residential"}
assert bike_lanes({**road, "cycleway": "lane", "oneway": "-1"}) == {"left": "lane"}
assert bike_lanes({**road, "cycleway": "opposite_track", "oneway": "-1"}) == {"right": "track"}
assert bike_lanes({**road, "cycleway": "lane", "junction": "roundabout"}) == {"right": "lane"}
assert bike_lanes({**road, "cycleway:both": "shared_lane", "cycleway:left": "share_busway", "oneway": "yes"}) == {"left": "share_busway", "right": "shared_lane"}
assert bike_lanes({**road, "cycleway": "lane", "oneway": "yes", "oneway:bicycle": "no"}) == {"left": "lane", "right": "lane"}
assert bike_lanes({**road, "cycleway": "opposite_lane", "oneway": "yes", "oneway:bicycle": "no"}) == {"left": "lane"}
assert bike_lanes({**road, "cycleway": "no"}) == bike_lanes(road) == bike_lanes({"cycleway": "lane"}) == {}
with open(os.path.join(work, "HU-bike-lanes.geojsonseq"), encoding="utf-8") as f:
    lanes = sorted((round(x["geometry"]["coordinates"][0][0], 2), x["properties"]["side"], x["properties"]["kind"]) for x in map(json.loads, f))
assert lanes == [(19.15, "left", "lane"), (19.15, "right", "lane"), (19.25, "right", "lane"), (19.35, "left", "lane"), (19.45, "right", "track")], lanes
# Regions file input (scripts/regions.py): z10 cover as row runs [y, x_first, x_last], a row split where a tile is not
# touched; country and the stats' subdivisions with their names. Fixture: lon 19 / 20 / 21 lie in z10 columns 566 / 568 /
# 571, lat 48 / 47 in rows 355 / 360, the subdivisions touch column 568 and, with the one-tile ring, overlap in columns 567-569
import shapely  # noqa: E402
from regions import cover, cover_box, cover_tiles, tile_x, tile_y  # noqa: E402
assert (tile_x(19), tile_x(20), tile_x(21), tile_y(48), tile_y(47)) == (566, 568, 571, 355, 360)
# cover_box: the ring stops at the edges of the z10 grid; ring=0 = the tiles of the bounds; the box holds the cover
assert cover_box(shapely.box(-180, 85, -179.99, 85.06)) == "0,0,1,2" and cover_box(shapely.box(179.99, -85.06, 180, -85)) == "1022,1021,1023,1023"
assert cover_box(shapely.box(19.2, 47.2, 19.6, 47.6), ring=0) == "566,357,567,359"
for g in (shapely.box(19.2, 47.2, 19.6, 47.6), shapely.MultiPolygon([shapely.box(19.0, 47.6, 19.1, 47.65), shapely.box(19.8, 47.6, 19.9, 47.65)])):
    x0, y0, x1, y1 = map(int, cover_box(g).split(","))
    assert all(x0 <= x <= x1 and y0 <= y <= y1 for x, y in cover_tiles(cover(g))), (cover_box(g), cover(g))
two = shapely.MultiPolygon([shapely.box(19.0, 47.6, 19.1, 47.65), shapely.box(19.8, 47.6, 19.9, 47.65)])
assert cover(two, ring=0) == [[357, 566, 566], [357, 568, 568]], cover(two, ring=0)
assert cover(two) == [[y, 565, 569] for y in (356, 357, 358)], cover(two)  # the one-tile ring joins the gap
assert cover_tiles([[357, 566, 567], [358, 568, 568]]) == [(566, 357), (567, 357), (568, 358)]
with open(os.path.join(work, "HU-regions.json"), encoding="utf-8") as f:
    regs = json.load(f)
rows = range(354, 362)  # rows 355-360 plus the one-tile ring
assert regs == [
    {"code": "HU", "name": "Testland", "parent": None, "bbox": [19.0, 47.0, 21.0, 48.0], "cover": [[y, 565, 572] for y in rows]},
    {"code": "HU-AA", "name": "West", "parent": "HU", "bbox": [19.0, 47.0, 20.0, 48.0], "cover": [[y, 565, 569] for y in rows]},
    {"code": "HU-BB", "name": "East", "parent": "HU", "bbox": [20.0, 47.0, 21.0, 48.0], "cover": [[y, 567, 572] for y in rows]},
], regs
print("region outputs OK")

# Merge (the CI test feeds HU-features twice): one feature per osm_id, same properties
if os.path.exists(os.path.join(work, "all.geojsonseq")):
    m = read_seq("all.geojsonseq")
    with open(os.path.join(work, "all.geojsonseq"), encoding="utf-8") as f:
        assert sum(1 for _ in f) == len(areas), "all.geojsonseq: duplicate osm_ids"
    assert all(m[k]["properties"] == a["properties"] for k, a in areas.items())
    print("all.geojsonseq OK")

# Route segments (the CI test adds a neighbouring region XX from tests/make_border.py: border way wb with an extra
# route r99 and r5's direction unknown there). Each way once, one feature per drawn colour with slot/slots, in
# DRAWN_ORDER, segments along their reference route, rwn+ colours re-slotted at z8-z9
if os.path.exists(os.path.join(work, "all.routes.geojsonseq")):
    import shapely  # noqa: E402

    with open(os.path.join(work, "all.routes.geojsonseq"), encoding="utf-8") as f:
        segs = [json.loads(line) for line in f]
    ring = [s for s in segs if s["properties"]["osm_ids"] == "r14"]
    assert len(ring) == 1 and ring[0]["properties"] == {"osmc_color": "green", "network": "rwn", "osm_ids": "r14"}, ring
    rc = ring[0]["geometry"]["coordinates"]
    assert rc[0] == rc[-1] and shapely.is_ccw(shapely.LineString(rc)) and "tippecanoe" not in ring[0], ring
    assert {tuple(c) for c in rc} == {(20.2, 47.3), (20.3, 47.3), (20.3, 47.4), (20.2, 47.4)}, rc
    got = sorted((json.dumps(s["properties"], sort_keys=True), s["geometry"]["coordinates"], json.dumps(s.get("tippecanoe")))
                 for s in segs if s is not ring[0])
    wa, wb = [[19.1, 47.5], [19.3, 47.5], [19.5, 47.5]], [[19.5, 47.5], [19.9, 47.5]]
    wdc = [[19.7, 47.6], [19.4, 47.6], [19.1, 47.6]]  # reference r10 runs wd then wc: east to west
    z10, z9 = {"minzoom": 10}, {"maxzoom": 9}
    want = sorted((json.dumps(p, sort_keys=True), g, json.dumps(t)) for p, g, t in [
        # wa: r5 (rwn, K) and r13 (lwn, K+) are both blue: one line, best network, refs joined, ids in numeric order;
        # no colour: r9 (nwn) apart from r22 (lwn) + r23 (none), which share the lwn-coloured line from z10
        ({"osmc_color": "blue", "network": "rwn", "ref": "K; K+", "osm_ids": "r5,r13", "slot": 0, "slots": 2}, wa, z9),
        ({"network": "nwn", "osm_ids": "r9", "slot": 1, "slots": 2}, wa, z9),
        ({"osmc_color": "blue", "network": "rwn", "ref": "K; K+", "osm_ids": "r5,r13", "slot": 0, "slots": 3}, wa, z10),
        ({"network": "nwn", "osm_ids": "r9", "slot": 1, "slots": 3}, wa, z10),
        ({"network": "lwn", "ref": "L", "osm_ids": "r22,r23", "slot": 2, "slots": 3}, wa, z10),
        # wb: union of HU {r5, r6} and XX {r5, r6, r99}; r5's direction from HU wins over XX's unknown
        ({"osmc_color": "blue", "network": "rwn", "ref": "K", "osm_ids": "r5"}, wb, z9),
        ({"osmc_color": "red", "network": "lwn", "ref": "X", "osm_ids": "r99", "slot": 0, "slots": 3}, wb, z10),
        ({"osmc_color": "blue", "network": "rwn", "ref": "K", "osm_ids": "r5", "slot": 1, "slots": 3}, wb, z10),
        ({"osmc_color": "gray", "network": "lwn", "osm_ids": "r6", "slot": 2, "slots": 3}, wb, z10),
        ({"osmc_color": "red", "network": "rwn", "ref": "R", "osm_ids": "r11"}, wdc, z9),
        ({"osmc_color": "red", "network": "rwn", "ref": "R", "osm_ids": "r11", "slot": 0, "slots": 3}, wdc, z10),
        ({"osmc_color": "blue", "network": "lwn", "osm_ids": "r10", "slot": 1, "slots": 3}, wdc, z10),
        ({"osmc_color": "yellow", "osm_ids": "r12", "slot": 2, "slots": 3}, wdc, z10),
    ])
    assert got == want, "\n".join(map(str, got))
    print("all.routes.geojsonseq OK")

# Cycling segments: one line per drawn colour (network; mtb one colour; tagged colours ignored and not written), in
# DRAWN_ORDER (icn, ncn, rcn, lcn, mtb); names joined like refs; icn and ncn lines also at z8-z9, the lcn / mtb-lcn
# lines only from z10
if os.path.exists(os.path.join(work, "all.cycling.geojsonseq")):
    with open(os.path.join(work, "all.cycling.geojsonseq"), encoding="utf-8") as f:
        got = sorted((json.dumps(s["properties"], sort_keys=True), s["geometry"]["coordinates"], json.dumps(s.get("tippecanoe")))
                     for s in map(json.loads, f))
    wa, wb = [[19.1, 47.5], [19.3, 47.5], [19.5, 47.5]], [[19.5, 47.5], [19.9, 47.5]]
    ev6 = {"route": "bicycle", "network": "icn", "ref": "EV6", "name": "EuroVelo 6", "osm_ids": "r15"}
    ncn = {"route": "bicycle", "network": "ncn", "ref": "2; G", "name": "Cycle B", "osm_ids": "r18,r20"}  # r20 green, r18 none
    z10, z9 = {"minzoom": 10}, {"maxzoom": 9}
    want = sorted((json.dumps(p, sort_keys=True), g, json.dumps(t)) for p, g, t in [
        # wa: icn, ncn, lcn and mtb are four colours
        ({**ev6, "slot": 0, "slots": 2}, wa, z9),
        ({**ncn, "slot": 1, "slots": 2}, wa, z9),
        ({**ev6, "slot": 0, "slots": 4}, wa, z10),
        ({**ncn, "slot": 1, "slots": 4}, wa, z10),
        ({"route": "bicycle", "network": "lcn", "name": "Cycle A", "osm_ids": "r7", "slot": 2, "slots": 4}, wa, z10),
        ({"route": "mtb", "network": "lcn", "osm_ids": "r19", "slot": 3, "slots": 4}, wa, z10),
        # wb: mtb r16 (red) and r21 (blue, rcn) share one mtb line next to EV6
        ({**ev6, "slot": 0, "slots": 2}, wb, None),
        ({"route": "mtb", "network": "rcn", "ref": "M1; M2", "name": "MTB red", "osm_ids": "r16,r21", "slot": 1, "slots": 2}, wb, None),
    ])
    assert got == want, "\n".join(map(str, got))
    print("all.cycling.geojsonseq OK")

# PMTiles headers (v3: min_zoom at byte 100, max_zoom at 101) and manifest
man_path = os.path.join(work, "manifest.json")
if os.path.exists(man_path):
    with open(man_path, encoding="utf-8") as f:
        man = json.load(f)
    assert man["schema_version"] == 1
    r = man["files"]["routes"]
    assert r["source_layer"] == "routes" and r["name"] == f"routes-{man['build']}.pmtiles" and r["url"].endswith("/" + r["name"])
    assert man["files"]["protected_areas"]["source_layer"] == "protected_areas" and "stats" in man["files"]
    cy = man["files"]["cycling"]
    assert cy["source_layer"] == "cycling" and cy["name"] == f"cycling-{man['build']}.pmtiles" and cy["url"].endswith("/" + cy["name"])
    bl = man["files"]["bike_lanes"]
    assert bl["source_layer"] == "bike_lanes" and bl["name"] == f"bike-lanes-{man['build']}.pmtiles" and bl["url"].endswith("/" + bl["name"])
    assert len(read_seq("all.bike-lanes.geojsonseq")) == len(lanes)  # fed twice, merged to one per way and side
    # files.routing (test.yml passes --rd5 with one synthetic file): the release folder of this build, as the app's
    # DataManifest.routingBaseUrl wants it (trailing slash), and lookup version 11 (app RoutingCells.LOOKUP_VERSION)
    folder = man["files"]["stats"]["url"].rsplit("/", 1)[0] + "/"
    assert man["files"]["routing"] == {"base_url": folder, "lookup_version": 11}, man["files"]["routing"]
    assert folder.endswith(f"/releases/download/{man['tag']}/"), folder
    import tempfile  # noqa: E401
    from publish import routing  # noqa: E402
    sys.path.insert(0, os.path.dirname(__file__))
    from make_rd5 import write_rd5  # noqa: E402
    with tempfile.TemporaryDirectory() as d:
        write_rd5(os.path.join(d, "E15_N45.rd5"), 11)
        assert routing(d, "b/") == {"base_url": "b/", "lookup_version": 11}
        write_rd5(os.path.join(d, "E20_N45.rd5"), 10)
        try:
            routing(d, "b/")
        except AssertionError:
            pass
        else:
            raise AssertionError("accepted rd5 files of two lookup versions")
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
    from tile_stats import stats  # noqa: E402
    for e in (r, cy):  # routes and cycling: same flags
        with open(os.path.join(work, e["name"]), "rb") as f:
            h = f.read(127)
        assert h[:7] == b"PMTiles" and h[7] == 3 and (h[100], h[101]) == (8, 13), (e["name"], h[:8], h[100], h[101])
        assert e["bytes"] == os.path.getsize(os.path.join(work, e["name"]))
        # tile_stats.py reader: zooms 8-13 present (weekly.yml stops at z13); the fixture lines (lon 19.1-19.9, lat 47.5) lie in z8 tiles x 141-142, y 89
        per = stats(os.path.join(work, e["name"]))
        assert sorted(per) == list(range(8, 14)), (e["name"], sorted(per))
        assert per[8][2][1] in ("8/141/89", "8/142/89"), (e["name"], per[8])
    with open(os.path.join(work, bl["name"]), "rb") as f:
        h = f.read(127)
    assert h[:7] == b"PMTiles" and (h[100], h[101]) == (11, 13), (h[:8], h[100], h[101])
    assert sorted(stats(os.path.join(work, bl["name"]))) == [11, 12, 13]
    # cover_box reaches the protected-areas tiles: tippecanoe lists the layer's fields in the PMTiles metadata
    import gzip, struct  # noqa: E401
    with open(os.path.join(work, man["files"]["protected_areas"]["name"]), "rb") as f:
        h = f.read(127)
        f.seek(struct.unpack_from("<Q", h, 24)[0])
        meta = f.read(struct.unpack_from("<Q", h, 32)[0])
    meta = json.loads(gzip.decompress(meta) if h[97] == 2 else meta)
    meta = json.loads(meta["json"]) if "json" in meta else meta  # MBTiles-style nesting, in case
    pa_fields = next(x["fields"] for x in meta["vector_layers"] if x["id"] == "protected_areas")
    assert pa_fields.get("cover_box") == "String" and "category" in pa_fields, pa_fields
    print("manifest, routes, cycling and bike lanes PMTiles OK; protected areas carry cover_box")

    # Regions file (files.regions): same regions as HU-regions.json plus bytes per PMTiles file, each checked against a
    # brute-force sum over all tiles (z >= 10 below a cover tile, z < 10 above one; identical tiles once). The fixture
    # data lies inside the country cover, so the country holds every tile byte; the subdivisions overlap in columns 567-569
    from publish import sha256  # noqa: E402
    from tile_stats import tiles, zxy  # noqa: E402
    rg = man["files"]["regions"]
    rpath = os.path.join(work, rg["name"])
    assert rg["name"] == f"regions-{man['build']}.json" and rg["url"].endswith("/" + rg["name"]) and "source_layer" not in rg
    assert rg["bytes"] == os.path.getsize(rpath) and rg["sha256"] == sha256(rpath)
    with open(rpath, encoding="utf-8") as f:
        rf = json.load(f)
    assert (rf["schema_version"], rf["build"], rf["cover_zoom"]) == (1, man["build"], 10), rf
    assert [{k: v for k, v in x.items() if k != "bytes"} for x in rf["regions"]] == regs, rf["regions"]

    def inside(cov, z, x, y):
        if z >= 10:
            return (x >> (z - 10), y >> (z - 10)) in cov
        return any((cx >> (10 - z), cy >> (10 - z)) == (x, y) for cx, cy in cov)

    for key in ("protected_areas", "routes", "cycling", "bike_lanes"):
        ts = list(tiles(os.path.join(work, man["files"][key]["name"])))
        everything = sum(n for _, n in {(o, n) for _, o, n in ts})
        for x in rf["regions"]:
            cov = set(cover_tiles(x["cover"]))
            want = sum(n for _, n in {(o, n) for t, o, n in ts if inside(cov, *zxy(t))})
            assert x["bytes"][key] == want, (x["code"], key, x["bytes"][key], want)
        hu, aa, bb = (x["bytes"][key] for x in rf["regions"])
        assert hu == everything > 0 and aa <= hu and bb <= hu <= aa + bb, (key, hu, aa, bb, everything)
    assert all(sorted(x["bytes"]) == ["bike_lanes", "cycling", "protected_areas", "routes"] for x in rf["regions"])
    print("regions file OK:", [(x["code"], x["bytes"]) for x in rf["regions"]])
