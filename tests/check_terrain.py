"""Check the terrain raster built from tests/make_terrain_fixture.py (synthetic data).

usage: check_terrain.py FILE.pmtiles [TILE_SIZE]
Checks the classification rules, the PMTiles header and metadata, the class and slope band at known points, that
fenced enclosures cannot be entered by 8-neighbour steps except through a mapped way, and the class set.
"""
import gzip, json, math, os, struct, sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
from build_terrain import (AEROWAY, BARRIER, BUILDING, CLASSES, CLIFF, DEVELOPED, FARMLAND, FOREST, GLACIER, HALF,  # noqa: E402
                           MILITARY, MOTORWAY, NODATA, NO_OFFTRAIL, OPEN, ORCHARD, PRIVATE, RAILWAY, ROCK, SAND, SCRUB,
                           STREAM, UNKNOWN, WATER, WAY, WETLAND, ZOOM, area_classes, tile_id, way_classes)
from tile_stats import tiles  # noqa: E402

# Rules
assert way_classes({"highway": "path"}) == [("W", WAY)]
assert way_classes({"highway": "track", "access": "private"}) == [] and way_classes({"highway": "track", "access": "private", "foot": "yes"}) == [("W", WAY)]
assert way_classes({"highway": "primary", "foot": "no"}) == [] and way_classes({"highway": "proposed"}) == []
assert way_classes({"highway": "trunk"}) == [("L", MOTORWAY)] and way_classes({"highway": "primary", "motorroad": "yes"}) == [("L", MOTORWAY)]
assert way_classes({"highway": "motorway", "bridge": "yes"}) == [] and way_classes({"railway": "rail", "tunnel": "yes"}) == []
assert way_classes({"railway": "tram"}) == [] and way_classes({"railway": "abandoned"}) == []
assert way_classes({"waterway": "stream"}) == [("S", STREAM)] and way_classes({"waterway": "stream", "width": "2.5"}) == [("S", STREAM)]
assert way_classes({"waterway": "ditch", "width": "3 m"}) == [("L", WATER)] and way_classes({"waterway": "river"}) == [("L", WATER)]
assert way_classes({"waterway": "river", "tunnel": "culvert"}) == [] and way_classes({"barrier": "guard_rail"}) == []
assert way_classes({"barrier": "hedge", "highway": "path"}) == [("W", WAY), ("L", BARRIER)]
assert area_classes({"landuse": "forest", "access": "private"}) == [("A", FOREST), ("R", PRIVATE)]
assert area_classes({"natural": "water", "landuse": "reservoir"}) == [("A", WATER)]
assert area_classes({"boundary": "protected_area", "access": "no"}) == [("R", NO_OFFTRAIL)]
assert area_classes({"building": "yes", "landuse": "military"}) == [("R", BUILDING)]
assert area_classes({"landuse": "residential"}) == [("A", DEVELOPED)] and area_classes({"barrier": "fence"}) == []
assert area_classes({"highway": "service", "access": "private"}) == [] and area_classes({"building": "no"}) == []
assert area_classes({"natural": "water", "access": "private"}) == [("A", WATER), ("R", PRIVATE)]  # stack() keeps WATER
print("terrain rules OK")

path = sys.argv[1]
with open(path, "rb") as f:
    head = f.read(127)
    (root_off, root_len, meta_off, meta_len, *_), flags = struct.unpack_from("<11Q", head, 8), head[96:102]
    f.seek(meta_off)
    meta = json.loads(gzip.decompress(f.read(meta_len)))
    assert root_off == 127 and root_off + root_len <= 16384
    assert tuple(flags) == (1, 2, 2, 0, ZOOM, ZOOM), tuple(flags)  # clustered, gzip, gzip, type other, z12-z12
    T = meta["tile_size"]
    assert T == int(sys.argv[2] if len(sys.argv) > 2 else 512) and meta["impassable"] == "class >= 16"
    assert meta["classes"] == {str(c): v for c, v in CLASSES.items()} and "Copernicus" in meta["attribution"]
    data = {}
    for tid, off, n in tiles(path):
        f.seek(struct.unpack_from("<Q", head, 56)[0] + off)
        data[tid] = gzip.decompress(f.read(n))
        assert len(data[tid]) == T * T
assert set(data) == {tile_id(ZOOM, 2264, 1431), tile_id(ZOOM, 2264, 1432)}, sorted(data)


def pixel(lon, lat):
    x = math.radians(lon) * 6378137.0
    y = math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)) * 6378137.0
    n = (1 << ZOOM) * T
    return int((x + HALF) / (2 * HALF) * n), int((HALF - y) / (2 * HALF) * n)


def cell(px, py):
    t = data.get(tile_id(ZOOM, px // T, py // T))
    return 0xFF if t is None else t[(py % T) * T + px % T]  # no tile: outside every country


def at(lon, lat):
    return cell(*pixel(lon, lat))


expect = {(19.006, 47.506): FOREST, (19.009, 47.509): OPEN, (19.018, 47.506): WATER, (19.021, 47.509): FARMLAND,
          (19.020, 47.515): FARMLAND, (19.0315, 47.508): SCRUB, (19.0355, 47.508): WETLAND, (19.0395, 47.508): ROCK,
          (19.0435, 47.508): SAND, (19.0475, 47.508): ORCHARD, (19.0515, 47.508): OPEN, (19.0555, 47.508): ORCHARD,
          (19.0375, 47.522): MILITARY, (19.0325, 47.522): WATER, (19.0375, 47.5225): MILITARY, (19.044, 47.522): PRIVATE, (19.0495, 47.522): NO_OFFTRAIL,
          (19.055, 47.522): DEVELOPED, (19.0133, 47.5322): BUILDING, (19.023, 47.5365): GLACIER,
          (19.015, 47.5365): AEROWAY, (19.0035, 47.528): CLIFF, (19.020, 47.523): WATER, (19.012, 47.523): WAY,
          (19.026, 47.528): STREAM, (19.029, 47.528): WATER, (19.035, 47.528): UNKNOWN,
          (19.008, 47.526): WAY, (19.005, 47.528): BARRIER, (19.030, 47.534): WAY, (19.010, 47.534): RAILWAY,
          (19.0425, 47.534): UNKNOWN, (19.050, 47.527): MOTORWAY, (19.050, 47.530): WAY,
          (19.001, 47.510): NODATA, (19.060, 47.530): NODATA,
          (19.0565, 47.5370): WATER, (19.0555, 47.5375): WATER, (19.0565, 47.5350): UNKNOWN, (19.0520, 47.5370): UNKNOWN}
wrong = {p: (at(*p) & 31, c) for p, c in expect.items() if at(*p) & 31 != c}
assert not wrong, f"(lon, lat): (got, want) {wrong}"
slope = {(19.020, 47.515): 0, (19.035, 47.515): 1, (19.0425, 47.515): 4, (19.052, 47.515): 0}
wrong = {p: (at(*p) >> 5, b) for p, b in slope.items() if at(*p) >> 5 != b}
assert not wrong, f"slope bands (got, want) {wrong}"
values = [v for t in data.values() for v in t]
classes = {v & 31 for v in values}
assert classes == set(CLASSES), sorted(set(CLASSES) ^ classes)
assert all(v >> 5 != 7 for v in values if v & 31 != NODATA), "a cell inside the country has no elevation"
assert {v >> 5 for v in values} <= {0, 1, 2, 3, 4, 7}
print("terrain cells OK")


def reachable(start, goal, west, south, east, north):
    """8-neighbour search over passable cells (class < 16) inside the box."""
    (gx0, gy1), (gx1, gy0) = pixel(west, south), pixel(east, north)
    s, g = pixel(*start), pixel(*goal)
    assert cell(*s) & 31 < 16 and cell(*g) & 31 < 16, (cell(*s), cell(*g))
    seen, todo = {s}, deque([s])
    while todo:
        x, y = todo.popleft()
        if (x, y) == g:
            return True
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                p = (x + dx, y + dy)
                if gx0 <= p[0] <= gx1 and gy0 <= p[1] <= gy1 and p not in seen and cell(*p) & 31 < 16:
                    seen.add(p)
                    todo.append(p)
    return False


assert reachable((19.0065, 47.5250), (19.008, 47.528), 19.004, 47.524, 19.0125, 47.531), "E1: gate not open"
box2 = (19.012, 47.524, 19.024, 47.5315)
assert reachable((19.0125, 47.5265), (19.0235, 47.531), *box2), "E2: outside not connected (control)"
assert not reachable((19.0125, 47.5265), (19.018, 47.528), *box2), "E2: fence leaks (diagonal step or way along it)"
print(f"terrain connectivity OK ({T} px tiles, {os.path.getsize(path)} bytes)")
