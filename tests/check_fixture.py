"""Check the outputs built from tests/make_fixture.py (synthetic data). See README "Test".

Usage: check_fixture.py WORK_DIR
Always checks <WORK>/HU-*.{json,geojsonseq,jsonl}; if present also the merged files, PMTiles headers, the search files
(search_index.py) and manifest.json.
"""
import json, os, re, sys

import shapely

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

# Park card links (untrusted, opened in a browser): http(s) only, first valid key, first of a ;-list; no user info, white
# space, control or invisible characters, backslash, quotes; 255 characters = cut off by OSM
from build_region import two_digits, website, wikipedia  # noqa: E402
for ok in ("https://www.bnpi.hu/hu", "http://a-b.example:8080?id=1&x=2,3", "https://münchen.example/ä(b)#c", "https://a.example/" + "x" * 232):
    assert website({"website": ok}) == ok, ok
for bad in ("www.bnpi.hu", "javascript:alert(1)", "intent://a.example/#Intent;end", "file:///sdcard/x", "ftp://a.example", "https://", "https://localhost/",
            "https://known.example@other.example/", "https://a.example\\@b.example", "https://a.example/a b", "https://a.example/\n", "https://a.example/a\nb",
            "https://a.example/\u202ex", "https://a.example/\x00", 'https://a.example/"x', "https://a.example/<x>", "https://a.example/" + "x" * 233, ""):
    # surrounding white space is the only thing repaired
    assert website({"website": bad}) == ("https://a.example/" if bad == "https://a.example/\n" else None), bad
assert website({"website": "www.a.example", "contact:website": "https://b.example", "url": "https://c.example"}) == "https://b.example"
assert website({"url": "https://a.example/1;https://b.example/2"}) == "https://a.example/1" and website({}) is None
assert website({"url": "https://a.example/1;jsessionid=2"}) == "https://a.example/1;jsessionid=2"
assert [wikipedia({"wikipedia": v}) for v in ("hu:Bükki Nemzeti Park", "de:Urseetal#Naturschutzgebiet", "be-tarask:A: b", "hu: A")] == \
    ["hu:Bükki Nemzeti Park", "de:Urseetal", "be-tarask:A: b", None]
assert not any(wikipedia({"wikipedia": v}) for v in ("Bükki Nemzeti Park", "https://hu.wikipedia.org/wiki/A", "HU:A", "hu:", "hu:#A", "hu:A<b>", "hu:A\nb",
                                                     "hu:A\u200b", "hu.evil.example/x:A", "hu:" + "A" * 248, "")) and wikipedia({}) is None
assert [two_digits(v) for v in (1342.8, 0.01234, 0.996, 99.6, 7)] == [1300, 0.012, 1, 100, 7]

# Offline search rules (vault "70 - Design/71 - Search"). Fold vectors: byte-identical file in np-map
# (app/src/test/resources/fold_vectors.tsv); both tests assert FOLD_VECTORS_SHA256, so a one-sided edit fails
import hashlib  # noqa: E402
from build_region import number, search_kind, search_names, super_children  # noqa: E402
from search_fold import FOLD_VECTORS_SHA256, fold  # noqa: E402
from search_index import gap_km, importance, join, merge_parks, resolve  # noqa: E402
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fold_vectors.tsv"), "rb") as f:
    vec = f.read()
assert hashlib.sha256(vec).hexdigest() == FOLD_VECTORS_SHA256, hashlib.sha256(vec).hexdigest()
vec = [line.split("\t") for line in vec.decode("utf-8").split("\n") if line and not line.startswith("#")]
assert len(vec) == 32 and all(len(v) == 2 for v in vec), vec
for given, want in vec:
    assert fold(given) == want, (given, fold(given), want)
N = {"name": "X"}
assert search_kind({**N, "place": "village"}, "n") == 3 and search_kind({"place": "village"}, "n") is None
assert search_kind({**N, "place": "village"}, "a") is None and search_kind({**N, "natural": "peak"}, "a") is None  # nodes only
assert search_kind({**N, "amenity": "shelter"}, "n") == 42 and search_kind({**N, "amenity": "shelter", "shelter_type": "public_transport"}, "n") is None
assert search_kind({**N, "man_made": "tower"}, "a") is None and search_kind({**N, "man_made": "tower", "tower:type": "observation"}, "a") == 44
assert search_kind({**N, "tourism": "information"}, "n") is None and search_kind({**N, "tourism": "information", "information": "office"}, "n") == 48
assert [search_kind({**N, "natural": "water", "water": w}, "a") for w in ("lake", "reservoir", "pond")] == [53, 54, None]
assert search_kind({**N, "natural": "water", "water": "lake"}, "n") is None  # lakes: areas only
assert search_kind({**N, "tourism": "attraction", "historic": "castle"}, "a") == 64  # the specific tag wins
assert search_kind({**N, "tourism": "hotel"}, "n") is None and search_kind({**N, "place": "locality"}, "n") is None  # S1, noise
assert search_names({"name": "A", "name:hu": "B", "alt_name": "C; D;", "short_name": "E", "int_name": "F"}) == ({"name": "A", "name:hu": "B"}, ["C", "D", "E"])
assert number("1014 m") == 1014 and number("1 234") == 1234 and number("12,5") == 12.5 and number("abc") is None and number(None) is None
assert super_children({"type": "route_master", "route_master": "hiking"}, [("r", 1), ("r", 2)]) == [1, 2]
assert super_children({"type": "route", "route": "hiking"}, [("r", 1), ("w", 2)]) is None  # has ways: a route of its own
assert super_children({"type": "superroute", "route": "bicycle"}, [("r", 1)]) is None and super_children({"type": "superroute"}, [("r", 1)]) == [1]
# Superroute children: cycle guard and depth <= 4 (r0 -> r1 -> r2 -> r3 -> r4 still reach r4's child route)
assert resolve("r1", {"r1": {"children": ["r2", "r1", "r9"]}, "r2": {"children": ["r1", "r3", "r9"]}}, {"r3": {}, "r9": {}}) == ["r3", "r9"]
deep = {f"r{i}": {"children": [f"r{i + 1}"]} for i in range(9)}
assert resolve("r0", deep, {"r5": {}}) == ["r5"] and resolve("r0", deep, {"r6": {}}) == []
# Importance (design §5): settlement + population + wikidata; park II; route child; peak by ele; cap 255
assert [importance({"kind": k, "extra": x, **c}) for k, x, c in (
    (3, {"pop": 1234, "wd": 1}, {}), (10, {"cat": "II", "km2": 1}, {}), (10, {"cat": "V", "km2": 100}, {}),
    (20, {"net": "rwn"}, {"child": True}), (20, {}, {}), (30, {"ele": 1014}, {}), (30, {"ele": 9000}, {}),
    (1, {"pop": 10 ** 7, "wd": 1}, {}), (47, {}, {}), (3, {"pop": -5}, {}))] == [189, 230, 140, 120, 90, 140, 180, 255, 80, 150]


def park(osm, bbox, km2, name="Nagy-hegy"):
    return {"osm": osm, "kind": 10, "iso": "HU", "name": {"name": name}, "alt": [], "bbox": bbox, "extra": {"km2": km2}}


# Same name, 3.8 km apart: one row (largest part r2, joined bbox, the other part's names indexed); 60 km away or another
# name: own rows
parks = {p["osm"]: p for p in (park("w1", [19.0, 47.0, 19.1, 47.1], 5), park("r2", [19.15, 47.0, 19.2, 47.1], 9),
                               park("w3", [20.0, 47.0, 20.1, 47.1], 1), park("w4", [19.0, 47.0, 19.1, 47.1], 2, "Other"))}
parks["w1"]["alt"] = ["Nagy-hegy TT"]
assert merge_parks(parks) == 1 and sorted(parks) == ["r2", "w3", "w4"], sorted(parks)
assert parks["r2"]["bbox"] == [19.0, 47.0, 19.2, 47.1] and parks["r2"]["alt"] == ["Nagy-hegy", "Nagy-hegy TT"], parks["r2"]
print("search rules OK")

# Stats and protected areas (Q1, Q2): C (protect_class 22) excluded, overlap of A (II) and B (V) counted in II
with open(os.path.join(work, "HU-stats.json"), encoding="utf-8") as f:
    st = json.load(f)
assert st["area_count"] == 3, st["area_count"]
assert near(st["by_category_km2"]["II"], 1342.8) and near(st["by_category_km2"]["V"], 3009.3), st["by_category_km2"]
assert [s["iso3166_2"] for s in st["subdivisions"]] == ["HU-AA", "HU-BB"]
# Land only (Q3): the fixture's sea east of 20.9 is 5 % of the country, 10 % of HU-BB, nothing of HU-AA
from build_region import ea, km2, unit_stats  # noqa: E402
box_km2 = [km2(ea(shapely.box(w, 47, 21, 48))) for w in (19, 20)]
assert st["land_clip"] is True and near(st["land_area_km2"], 0.95 * box_km2[0]), st["land_area_km2"]
assert near(st["subdivisions"][0]["land_area_km2"], box_km2[1]) and near(st["subdivisions"][1]["land_area_km2"], 0.9 * box_km2[1]), st["subdivisions"]
# An area half at sea counts with its land half; one at sea only is counted but adds no km2
s = unit_stats(shapely.box(0, 0, 1e4, 1e4), shapely.box(5e3, 0, 1e4, 1e4),
               [("II", shapely.box(4e3, 0, 6e3, 1e3)), ("V", shapely.box(7e3, 0, 8e3, 1e3))],
               [{"osm_id": "r1", "category": "II", "area_km2": 2.0}, {"osm_id": "r2", "category": "V", "area_km2": 1.0}])
assert (s["land_area_km2"], s["protected_area_km2"], s["protected_ratio"], s["area_count"]) == (50.0, 1.0, 0.02, 2), s
assert s["by_category_km2"] == {"II": 1.0, "V": 0.0} and [r["osm_id"] for r in s["largest"]] == ["r1", "r2"], s
# Repaired shapes that mix a polygon and a line: a marine park (no land at all) and one inside the land. An area whose edge
# runs exactly through a corner of an island counts with the island's part
mixed = [shapely.GeometryCollection([shapely.box(x, 0, x + 1e3, 1e3), shapely.LineString([(x, 2e3), (x + 1e3, 3e3)])]) for x in (7e3, 1e3)]
island = shapely.Polygon([(6e3, 5e3), (7e3, 6e3), (6e3, 7e3)])
s = unit_stats(shapely.box(0, 0, 1e4, 1e4), shapely.box(5e3, 0, 1e4, 1e4).difference(island),
               [("II", mixed[0]), ("IV", mixed[1]), ("V", shapely.box(6e3, 6e3, 7e3, 8e3))],
               [{"osm_id": f"r{i}", "category": "II", "area_km2": 1.0} for i in range(3)])
assert s["by_category_km2"] == {"II": 0.0, "IV": 1.0, "V": 0.5} and s["area_count"] == 3, s
areas = read_seq("HU-features.geojsonseq")
assert len(areas) == 4 and "Cultural C (excluded)" not in {a["properties"].get("name") for a in areas.values()}
# cover_box (park packs): z10 tiles of the area's bounds plus one tile around, "x_first,y_first,x_last,y_last". Park A
# 19.2-19.6 x 47.2-47.6 lies in columns 566-567 (566.6, 567.8) and rows 357-359 (357.7, 359.3)
boxes = {a["properties"]["name"]: a["properties"]["cover_box"] for a in areas.values()}
assert boxes == {"Park A": "565,356,568,360", "Landscape B": "566,355,571,359", "Reserve D": "569,355,572,358",
                 "Outside E": "571,357,573,360"}, boxes

# Park card: whole-object area, 2 significant digits, the same number as the search file; links only when valid
card = {a["properties"]["name"]: {k: a["properties"].get(k) for k in ("area_km2", "website", "wikipedia")} for a in areas.values()}
assert card == {"Park A": {"area_km2": 1300, "website": "https://park-a.example/a?x=1", "wikipedia": "hu:Park A (Tájegység)"},
                "Landscape B": {"area_km2": 3300, "website": None, "wikipedia": None},
                "Reserve D": {"area_km2": 330, "website": None, "wikipedia": None},
                "Outside E": {"area_km2": 84, "website": None, "wikipedia": None}}, card
# countries: exactly the areas area_count counts; Outside E lies in the extract but not in the country
countries = {a["properties"]["name"]: a["properties"].get("countries") for a in areas.values()}
assert countries == {"Park A": "HU", "Landscape B": "HU", "Reserve D": "HU", "Outside E": None}, countries
assert sum(c == "HU" for c in countries.values()) == st["area_count"]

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
from regions import bbox, bounds, cover, cover_box, cover_tiles, tile_x, tile_y  # noqa: E402
assert (tile_x(19), tile_x(20), tile_x(21), tile_y(48), tile_y(47)) == (566, 568, 571, 355, 360)
# cover_box: the ring stops at the top and bottom of the z10 grid and goes round its left and right edge; ring=0 = the tiles of the bounds; the box holds the cover
assert cover_box(shapely.box(-180, 85, -179.99, 85.06)) == "1023,0,1,2" and cover_box(shapely.box(179.99, -85.06, 180, -85)) == "1022,1021,0,1023"
# Over the 180th meridian (Aleutians): west > east, x_first > x_last; Antarctica stays whole
pacific = shapely.MultiPolygon([shapely.box(178, 51, 180, 52), shapely.box(-180, 51, -179, 52), shapely.box(-170, 51, -169, 52)])
assert bbox(pacific) == [178, 51, -169, 52] and cover_box(pacific) == "1017,337,32,343", (bbox(pacific), cover_box(pacific))
assert cover(shapely.box(-180, 51.9, -179.9, 51.95))[0][1:] == [0, 1] and cover(shapely.box(-180, 51.9, -179.9, 51.95))[1][1:] == [1023, 1023]
assert bounds(shapely.box(-180, -85, 180, -70)) == (-180, -85, 180, -70) and cover_box(shapely.box(-180, -85, 180, -70)).startswith("0,")
assert join([178, 51, 179, 52], [-179, 50, -178, 51]) == [178, 50, -178, 52] == join([178, 51, -179, 52], [-179, 50, -178, 51])
assert join([19, 47, 20, 48], [21, 47, 22, 49]) == [19, 47, 22, 49] and gap_km([179.9, 0, 180, 1], [-180, 0, -179.9, 1]) == 0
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

# Search input (build_region.write_search): named places, peaks, POIs, areas, protected areas and every hiking route
# with ways; unnamed peak, place=locality, the public transport shelter and the village outside the country left out
with open(os.path.join(work, "HU-search.jsonl"), encoding="utf-8") as f:
    srows = [json.loads(line) for line in f]
named = {}
for r in srows:
    if r["kind"] != 20:
        named.setdefault(r["name"]["name"], []).append(r)
assert {k: sorted(r["kind"] for r in v) for k, v in named.items()} == {
    "Szentgyörgy": [3], "Matra Peak": [30], "Hut F": [40], "Castle G": [64, 64], "Park A": [10], "Landscape B": [10],
    "Reserve D": [10]}, named.keys()
v = named["Szentgyörgy"][0]
assert v == {"osm": v["osm"], "kind": 3, "name": {"name": "Szentgyörgy"}, "alt": [], "lon": 20.2, "lat": 47.2, "bbox": None,
             "extra": {"pop": 1234, "wd": 1}, "sub": "HU-BB"} and v["osm"][0] == "n", v
pk = named["Matra Peak"][0]
assert pk["name"] == {"name": "Matra Peak", "name:hu": "Kékes"} and pk["extra"] == {"ele": 1014} and pk["sub"] == "HU-AA", pk
assert named["Hut F"][0]["alt"] == ["Mátraháza menedékház", "Other Hut"], named["Hut F"]
castle = sorted(named["Castle G"], key=lambda r: r["osm"][0])
assert [r["osm"][0] for r in castle] == ["n", "w"] and castle[1]["bbox"] == [20.4, 47.4, 20.45, 47.45], castle
assert 20.4 < castle[1]["lon"] < 20.45 and 47.4 < castle[1]["lat"] < 47.45 and castle[0]["bbox"] is None, castle
pa = named["Park A"][0]
assert pa["alt"] == ["Park A Nemzeti Park"] and pa["name"] == {"name": "Park A", "name:hu": "A park"}, pa
assert pa["extra"]["cat"] == "II" and pa["extra"]["cover"] == "565,356,568,360" and near(pa["extra"]["km2"], 1342.8), pa
assert {k: pa["extra"][k] for k in card["Park A"]} == card["Park A"], pa
assert pa["bbox"] == [19.2, 47.2, 19.6, 47.6] and pa["osm"] == "w4", pa
sroutes = {r["osm"]: r for r in srows if r["kind"] == 20}
assert sorted(sroutes) == sorted(rels), sorted(sroutes)  # every hiking route with ways, named or not
r5 = sroutes["r5"]
assert (r5["lon"], r5["lat"], r5["bbox"], r5["name"]) == (19.5, 47.5, [19.1, 47.5, 19.9, 47.5], {"name": "Trail E", "name:hu": "E túra"}), r5
assert {k: v for k, v in r5["extra"].items() if k != "len"} == {"ref": "K", "net": "rwn", "km": 12.5} and abs(r5["extra"]["len"] - 60.27) < 0.1, r5
assert sroutes["r6"]["name"] == {} and sroutes["r6"]["extra"]["km"] == 0.8, sroutes["r6"]
with open(os.path.join(work, "HU-search-supers.json"), encoding="utf-8") as f:
    sup = json.load(f)
assert sup == {"r8": {"name": {"name": "Super (no ways)"}, "alt": [], "ref": "OKT", "net": "iwn", "wd": 0, "children": ["r5"]},
               "r24": {"name": {"name": "Master H"}, "alt": [], "ref": None, "net": None, "wd": 0, "children": ["r10", "r24"]}}, sup
print("search input OK")

# Merge (the CI test feeds HU-features twice and XX's from tests/make_border.py): one feature per osm_id, same properties
# but countries, which holds the codes of every region that counts the area
if os.path.exists(os.path.join(work, "all.geojsonseq")):
    m = read_seq("all.geojsonseq")
    with open(os.path.join(work, "all.geojsonseq"), encoding="utf-8") as f:
        assert sum(1 for _ in f) == len(areas), "all.geojsonseq: duplicate osm_ids"
    assert {a["properties"]["name"]: a["properties"].get("countries") for a in m.values()} == \
        {"Park A": "HU", "Landscape B": "HU,XX", "Reserve D": "HU", "Outside E": "XX"}, m
    assert all({**m[k]["properties"], "countries": 0} == {**a["properties"], "countries": 0} for k, a in areas.items())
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
    assert all(pa_fields.get(k) == "String" for k in ("category", "cover_box", "countries", "website", "wikipedia")), pa_fields
    assert pa_fields.get("area_km2") == "Number", pa_fields
    print("manifest, routes, cycling and bike lanes PMTiles OK; protected areas carry cover_box, countries and the park card data")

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

# Search files (scripts/search_index.py; the CI test adds region XX from tests/make_border.py), read with the app's query
from glob import glob  # noqa: E402
from search_query import hits, open_gz  # noqa: E402
gzs = sorted(glob(os.path.join(work, "search-*.sqlite.gz")))
if gzs:
    import shutil, sqlite3, tempfile  # noqa: E401
    sqlite3.connect(":memory:").execute("CREATE VIRTUAL TABLE t USING fts4(x)")  # the runner's SQLite has FTS4
    build = re.fullmatch(r"search-HU-(.+)\.sqlite\.gz", os.path.basename(gzs[0])).group(1)
    assert [os.path.basename(p) for p in gzs] == [f"search-HU-{build}.sqlite.gz", f"search-XX-{build}.sqlite.gz"], gzs
    tmp = tempfile.mkdtemp()

    def open_search(iso):
        return open_gz(os.path.join(work, f"search-{iso}-{build}.sqlite.gz"), os.path.join(tmp, f"{iso}.sqlite"))

    con = open_search("HU")
    assert con.execute("PRAGMA user_version").fetchone()[0] == 1
    assert dict(con.execute("SELECT key, value FROM meta").fetchall()) == {"schema": "1", "build": build, "country": "HU"}
    ddl = " ".join(r[0] for r in con.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL"))
    assert "fts4" in ddl and "fts5" not in ddl.lower() and "STRICT" not in ddl and "GENERATED" not in ddl.upper(), ddl
    places = {r["osm"]: dict(r) for r in con.execute("SELECT * FROM places")}
    assert len(places) == 15 and sorted(o for o, r in places.items() if r["kind"] == 20) == ["r10", "r11", "r13", "r22", "r24", "r5", "r8", "r9"], sorted(places)
    # Tiers (A2): name:hu exact -> 0, alt_name prefix -> 1, a later word -> 2
    h = hits(con, "kékes")
    assert [(x["name"], x["name_hu"], x["kind"], x["tier"], x["extra"]) for x in h] == [("Matra Peak", "Kékes", 30, 0, '{"ele":1014}')], h
    assert [(x["name"], x["tier"]) for x in hits(con, "Matraháza")] == [("Hut F", 1)] and [(x["name"], x["tier"]) for x in hits(con, "meneDEK")] == [("Hut F", 2)]
    # Superroute r8: one row, ref in tier 0, the child's bbox joined over the border (XX copy) and its middle point
    h = hits(con, "OKT")
    assert len(h) == 1 and (h[0]["osm"], h[0]["kind"], h[0]["tier"], h[0]["importance"]) == ("r8", 20, 0, 220), h
    assert (h[0]["w"], h[0]["s"], h[0]["e"], h[0]["n"], h[0]["lon"], h[0]["lat"]) == (19100000, 47500000, 20100000, 47500000, 19500000, 47500000), h
    assert {k: v for k, v in json.loads(h[0]["extra"]).items() if k != "km"} == {"ref": "OKT", "net": "iwn"}, h
    h = hits(con, "e tura")  # child with its own name: kept, importance rwn 160 - 40
    assert [(x["osm"], x["tier"], x["importance"], x["name"], x["name_hu"]) for x in h] == [("r5", 0, 120, "Trail E", "E túra")], h
    assert (h[0]["w"], h[0]["e"]) == (19100000, 20100000), h
    h = hits(con, "master")  # route_master with a cycle: r10's bbox; "master h" starts with the query: tier 1
    assert [(x["osm"], x["tier"], x["w"], x["s"], x["e"], x["n"]) for x in h] == [("r24", 1, 19100000, 47600000, 19700000, 47600000)], h
    assert [(x["osm"], x["importance"]) for x in hits(con, "jel blue")] == [("r10", 70)]
    h = hits(con, "castle g")  # node beside its area dropped
    assert len(h) == 1 and h[0]["osm"][0] == "w" and h[0]["kind"] == 64 and h[0]["w"] == 20400000, h
    h = hits(con, "szentgyorgy")
    assert [(x["kind"], x["sub"], x["importance"], x["tier"], x["w"]) for x in h] == [(3, "HU-BB", 189, 0, None)], h
    h = hits(con, "park a")
    assert (h[0]["osm"], h[0]["tier"], h[0]["importance"], h[0]["name_hu"], h[0]["extra"]) == ("w4", 0, 230, "A park",
        '{"cat":"II","cover":"565,356,568,360","area_km2":1300.0,"website":"https://park-a.example/a?x=1","wikipedia":"hu:Park A (Tájegység)"}'), h
    assert [x["tier"] for x in hits(con, "park a nemzeti")] == [1]  # official_name
    assert hits(con, "outside") == hits(con, "field h") == hits(con, "bus stop") == hits(con, "trail x") == [], "left out"
    assert hits(con, "K")[0]["osm"] in ("r13", "r5")  # one letter still matches (the app asks for 2)
    con.close()
    con = open_search("XX")
    assert [(r["osm"], r["name"], r["kind"], r["sub"]) for r in con.execute("SELECT * FROM places")] == [("n999999", "Határfalu", 3, "XX-AA")]
    con.close()
    shutil.rmtree(tmp)
    print("search files OK")
    if os.path.exists(man_path):
        from publish import sha256  # noqa: E402
        se = man["files"]["search"]
        assert se["schema"] == 1 and sorted(se["countries"]) == ["HU"], se  # countries of the stats only
        a = se["countries"]["HU"]
        path = os.path.join(work, a["name"])
        assert a["name"] == f"search-HU-{man['build']}.sqlite.gz" and a["url"] == f"{folder}{a['name']}", a
        assert re.fullmatch(r"https://github\.com/[^/]+/[^/]+/releases/download/data-[^/]+/search-[A-Z]{2}-[^/]+\.sqlite\.gz", a["url"]), a
        assert a["bytes"] == os.path.getsize(path) <= 64 << 20 and a["sha256"] == sha256(path), a
        print("manifest files.search OK:", se)
        # files.streets (scripts/street_index.py): the same shape; SK has no new file and keeps its previous entry
        st_ = man["files"]["streets"]
        path = os.path.join(work, f"streets-HU-{man['build']}.sqlite.gz")
        with open(os.path.join(work, "previous-manifest.json"), encoding="utf-8") as f:
            prev = json.load(f)["files"]["streets"]
        assert st_ == {"schema": 1, "countries": {
            "HU": {"name": os.path.basename(path), "url": folder + os.path.basename(path),
                   "bytes": os.path.getsize(path), "sha256": sha256(path)}, "SK": prev["countries"]["SK"]}}, st_
        from publish import streets  # noqa: E402
        assert streets(work, "none", ["HU", "SK"], folder, prev) == prev  # no street file at all: every entry kept
        assert streets(work, "none", ["HU"], folder, None) is None  # nor a previous entry: no files.streets
        assert streets(work, "none", ["HU"], folder, {**prev, "schema": 2}) is None  # another schema is not kept
        assert list(streets(work, man["build"], ["HU"], folder, {**prev, "schema": 2})["countries"]) == ["HU"]
        print("manifest files.streets OK:", st_)
        # files.terrain (test.yml): the data build carries the previous manifest's entry over unchanged (HU and SK of an
        # older terrain build) ...
        with open(os.path.join(work, "previous-manifest.json"), encoding="utf-8") as f:
            old = json.load(f)["files"]["terrain"]
        assert man["files"]["terrain"] == old, man["files"]["terrain"]
        # ... and terrain.yml's publish (--terrain-only, work/tr, build t1, tag data-terrain-t1) changes only files.terrain: HU gets the new file,
        # SK (no file: a failed build) keeps its old entry, XX (not a region) stays out
        with open(os.path.join(work, "tr", "manifest.json"), encoding="utf-8") as f:
            tm = json.load(f)
        te = tm["files"]["terrain"]
        path = os.path.join(work, "tr", "terrain-HU-t1.pmtiles")
        tfolder = folder.replace(f"/{man['tag']}/", "/data-terrain-t1/")
        assert te == {"schema": 1, "tile_size": 256, "countries": {
            "HU": {"name": "terrain-HU-t1.pmtiles", "url": tfolder + "terrain-HU-t1.pmtiles",
                   "bytes": os.path.getsize(path), "sha256": sha256(path)},
            "SK": old["countries"]["SK"]}}, te
        assert {**tm, "files": {**tm["files"], "terrain": old}} == man, "--terrain-only changed more than files.terrain"
        from publish import terrain, update_terrain  # noqa: E402
        assert terrain(work, "none", ["HU"], None) is None  # no file of that build: no files.terrain
        with tempfile.TemporaryDirectory() as d:  # no terrain file at all: fails, so terrain.yml makes no release
            try:
                update_terrain(d, "t1", "b/", man_path)
            except AssertionError:
                pass
            else:
                raise AssertionError("--terrain-only accepted a build without terrain files")
        print("manifest files.terrain OK (carried over, merged):", te)
