"""Terrain-class raster for off-trail shortcuts (vault decision "2026-12-28 Off-trail shortcuts", research note
"2026-12-28 Off-trail shortcuts in the route planner" design B; format contract: vault "Data pipeline" section
"Terrain-class raster").

One byte per cell: slope band (bits 5-7) << 5 | terrain class (bits 0-4). Raster PMTiles v3, z12 only, tiles of
--tile-size x --tile-size cells (default 512, about 13 m at 47 deg N), row-major, north row first, each tile gzip
(tile type 0 = other, tile compression 2 = gzip). Class codes, slope bands and burn order: CLASSES, BANDS below.

usage: build_terrain.py --pbf EXTRACT --iso HU --dem DEM_FILE... --out DIR [--build ID] [--tile-size 512|256] [--keep]
  DEM_FILE: GDAL-readable elevation rasters in WGS84 degrees (Copernicus GLO-30 COGs; the test uses an ASCII grid).
  GDAL tools run behind the command prefix in $GDAL (e.g. "docker run --rm -v <dir>:<dir> <image>"), like
  build_rd5.sh; every path given to GDAL lies under --out or the DEM files' folder, so mount that.
Output: <out>/terrain-<ISO>[-<build>].pmtiles and <out>/terrain-measure.md (seconds per step, size, landcover
coverage, cells per class and slope band). Same input gives the same file (sorted features, gzip mtime 0).
"""
import argparse, gzip, json, math, os, shlex, struct, subprocess, sys, time
from pathlib import Path

import numpy as np
import osmium
import shapely
from pyproj import Geod, Transformer

from build_region import number
from tile_stats import tiles as read_tiles, zxy

ZOOM = 12
R_EARTH = 6378137.0
HALF = math.pi * R_EARTH  # Web Mercator half extent, 20037508.34 m
TO_MERC = Transformer.from_crs("EPSG:4326", "EPSG:3857", always_xy=True)

# Terrain classes (bits 0-4). Codes below 16 can be walked; 16 and up are obstacles. WATER, CLIFF and PRIVATE stay
# distinct codes: developer settings can make each of them passable on its own (owner 2026-12-28); NO_OFFTRAIL is a
# legal block the developer setting for protected areas lifts. The app's rule table maps codes to costs.
UNKNOWN, OPEN, FARMLAND, ORCHARD, FOREST, SCRUB, WETLAND, ROCK, SAND, STREAM, WAY = range(11)
WATER, CLIFF, BUILDING, RAILWAY, MOTORWAY, BARRIER, PRIVATE, MILITARY, AEROWAY, GLACIER, NO_OFFTRAIL, DEVELOPED = range(16, 28)
NODATA = 31
CLASSES = {UNKNOWN: "unknown (no OSM landcover polygon)", OPEN: "open (grass, meadow, heath, park)",
           FARMLAND: "farmland", ORCHARD: "orchard or vineyard", FOREST: "forest", SCRUB: "scrub", WETLAND: "wetland",
           ROCK: "scree, bare rock, shingle", SAND: "sand, beach, dune", STREAM: "stream, ditch or drain under 3 m",
           WAY: "mapped way (highway=* a walker may use)", WATER: "water", CLIFF: "cliff", BUILDING: "building",
           RAILWAY: "railway", MOTORWAY: "motorway, trunk, motorroad", BARRIER: "fence, wall, hedge, retaining wall",
           PRIVATE: "private land (access=private|no area)", MILITARY: "military area", AEROWAY: "aerodrome, runway",
           GLACIER: "glacier", NO_OFFTRAIL: "off-trail banned (access:offroad=no, protected area with access=no)",
           DEVELOPED: "settlement or facility land (residential, industrial, cemetery, quarry, sports...)",
           NODATA: "outside this country's polygon (read the neighbour's file)"}
# Slope bands (bits 5-7): band = floor(slope degrees / 10), 4 = 40 deg or more; 7 = no elevation
BANDS = {0: "0-10 deg", 1: "10-20 deg", 2: "20-30 deg", 3: "30-40 deg", 4: "40 deg or more", 7: "no elevation"}

NATURAL = {"wood": FOREST, "scrub": SCRUB, "heath": OPEN, "grassland": OPEN, "fell": OPEN, "tundra": OPEN,
           "wetland": WETLAND, "mud": WETLAND, "scree": ROCK, "bare_rock": ROCK, "shingle": ROCK, "sand": SAND,
           "beach": SAND, "dune": SAND, "glacier": GLACIER, "water": WATER}
LANDUSE = {"forest": FOREST, "meadow": OPEN, "grass": OPEN, "village_green": OPEN, "recreation_ground": OPEN,
           "greenfield": OPEN, "farmland": FARMLAND, "plant_nursery": FARMLAND, "animal_keeping": FARMLAND,
           "orchard": ORCHARD, "vineyard": ORCHARD, "reservoir": WATER, "basin": WATER, "salt_pond": WATER,
           **{v: DEVELOPED for v in ("residential", "industrial", "commercial", "retail", "farmyard", "allotments",
                                     "garages", "cemetery", "quarry", "landfill", "construction", "railway",
                                     "brownfield", "depot", "religious", "education", "institutional", "port",
                                     "greenhouse_horticulture")}}
LEISURE = {"park": OPEN, "common": OPEN, "swimming_pool": WATER,
           **{v: DEVELOPED for v in ("golf_course", "pitch", "stadium", "sports_centre", "track", "garden",
                                     "water_park", "marina", "playground")}}
LANDCOVER_KEYS = (("natural", NATURAL), ("landuse", LANDUSE), ("leisure", LEISURE),
                  ("waterway", {"riverbank": WATER, "dock": WATER}),
                  ("landcover", {"grass": OPEN, "trees": FOREST, "scrub": SCRUB, "sand": SAND, "gravel": ROCK,
                                 "bare_rock": ROCK}),
                  ("amenity", {v: DEVELOPED for v in ("grave_yard", "school", "university", "college", "hospital",
                                                      "kindergarten", "prison", "parking")}),
                  ("power", {v: DEVELOPED for v in ("substation", "plant", "generator")}),
                  ("man_made", {v: DEVELOPED for v in ("wastewater_plant", "works", "water_works", "reservoir_covered")}))
MOTOR = {"motorway", "motorway_link", "trunk", "trunk_link"}
NOT_WALKABLE = {"construction", "proposed", "planned", "abandoned", "razed", "disused", "raceway", "bus_guideway",
                "elevator", "corridor", "via_ferrata", "escape", "emergency_bay"}
RAIL = {"rail", "light_rail", "narrow_gauge", "preserved", "monorail", "funicular", "subway"}
STREAMS = {"stream", "ditch", "drain", "brook"}
BARRIERS = {"fence", "wall", "hedge", "retaining_wall", "city_wall"}
MILITARY_VALUES = {"danger_area", "range", "training_area", "base", "barracks", "airfield", "naval_base"}
AERO_AREAS = {"aerodrome", "runway", "taxiway", "apron", "helipad", "heliport"}
FOOT_OK = {"yes", "designated", "permissive"}
AREA_KEYS = ("landuse", "leisure", "amenity", "natural", "man_made", "power", "tourism", "historic", "sport",
             "industrial", "office", "shop", "craft", "club")
# Where obstacles meet in a cell: hard (no developer switch lifts it) > water > cliff > private land > passable, so
# lifting one switch never opens a cell that holds another obstacle (a private lake stays water, a river through a
# military area stays military). Equal rank: the later layer wins. stack() applies it between layers; the burn order
# inside a raster (later wins) follows the same rank.
RANK = np.zeros(256, dtype=np.uint8)
RANK[16:] = 4
RANK[WATER], RANK[CLIFF], RANK[PRIVATE] = 3, 2, 1
R_ORDER = (PRIVATE, NO_OFFTRAIL, AEROWAY, MILITARY, BUILDING)
L_ORDER = (CLIFF, WATER, AEROWAY, RAILWAY, MOTORWAY, BARRIER)


def stack(cur, cand):
    """Cell classes after laying cand (0 = nothing) over cur by RANK."""
    return np.where((cand > 0) & (RANK[cand] >= RANK[cur]), cand, cur).astype(np.uint8)


assert stack(np.array([WATER, MILITARY, FOREST, CLIFF, BUILDING], np.uint8),
             np.array([PRIVATE, WATER, PRIVATE, WATER, 0], np.uint8)).tolist() == [WATER, MILITARY, PRIVATE, WATER, BUILDING]
assert [RANK[c] for c in R_ORDER] == sorted(RANK[c] for c in R_ORDER) and [RANK[c] for c in L_ORDER] == sorted(RANK[c] for c in L_ORDER)
STREAM_MAX_WIDTH = 3.0  # m: narrower streams, ditches and drains can be stepped over (class STREAM), wider ones are WATER


def walkable(t):
    """A highway a walker may use: not foot=no, not access=no|private unless foot allows it."""
    foot = t.get("foot")
    return foot != "no" and (t.get("access") not in ("no", "private") or foot in FOOT_OK)


def way_classes(t):
    """[(layer, code)] of a way: W walkable highway, L linear obstacle (burnt all touched), S stream. Bridges and
    tunnels of railways and motorways are no obstacle on the ground (pass under / over them)."""
    out = []
    surface = t.get("bridge", "no") == "no" and t.get("tunnel", "no") == "no"
    hw = t.get("highway")
    if hw:
        if hw in MOTOR or t.get("motorroad") == "yes":
            if surface:
                out.append(("L", MOTORWAY))
        elif hw not in NOT_WALKABLE and walkable(t):
            out.append(("W", WAY))
    if t.get("railway") in RAIL and surface:
        out.append(("L", RAILWAY))
    ww = t.get("waterway")
    if ww and t.get("tunnel", "no") == "no":  # culverts are underground
        width = number(t.get("width"))
        if ww in ("river", "canal") or ww in STREAMS and width is not None and width >= STREAM_MAX_WIDTH:
            out.append(("L", WATER))
        elif ww in STREAMS:
            out.append(("S", STREAM))
    if t.get("barrier") in BARRIERS:
        out.append(("L", BARRIER))
    if t.get("natural") == "cliff":
        out.append(("L", CLIFF))
    if t.get("aeroway") in ("runway", "taxiway"):
        out.append(("L", AEROWAY))
    return out


def landcover(t):
    for key, table in LANDCOVER_KEYS:
        code = table.get(t.get(key))
        if code is not None:
            return code
    return None


def restriction(t):
    """Obstacle code of an area that wins over any landcover, or None. One code per area: the hardest."""
    if t.get("building", "no") != "no":
        return BUILDING
    if t.get("landuse") == "military" or t.get("military") in MILITARY_VALUES:
        return MILITARY
    if t.get("aeroway") in AERO_AREAS:
        return AEROWAY
    protected = t.get("boundary") in ("protected_area", "national_park") or t.get("leisure") == "nature_reserve"
    if t.get("access") in ("private", "no") and t.get("foot") not in FOOT_OK:
        if protected:
            return NO_OFFTRAIL
        if any(k in t for k in AREA_KEYS):
            return PRIVATE
    if t.get("access:offroad") == "no" or t.get("foot:offroad") == "no":
        return NO_OFFTRAIL
    return None


def area_classes(t):
    """[(layer, code)] of an area: A landcover (smaller polygons win), R restriction (wins over landcover)."""
    out = []
    lc = landcover(t)
    if lc is not None:
        out.append(("A", lc))
    r = restriction(t)
    if r is not None:
        out.append(("R", r))
    return out


def tile_id(z, x, y):
    """PMTiles v3 tile ID (zoom base + Hilbert index), the inverse of tile_stats.zxy."""
    d, s = 0, 1 << z >> 1
    while s > 0:
        rx, ry = int(x & s > 0), int(y & s > 0)
        d += s * s * ((3 * rx) ^ ry)
        if ry == 0:
            if rx == 1:
                x, y = s - 1 - (x & (s - 1)), s - 1 - (y & (s - 1))
            x, y = y, x
        s >>= 1
    return ((1 << 2 * z) - 1) // 3 + d


assert [tile_id(0, 0, 0), tile_id(1, 0, 0), tile_id(1, 0, 1), tile_id(1, 1, 1), tile_id(1, 1, 0)] == [0, 1, 2, 3, 4]
assert all(zxy(tile_id(z, x, y)) == (z, x, y) for z in range(5) for x in range(1 << z) for y in range(1 << z))
assert zxy(tile_id(12, 2264, 1431)) == (12, 2264, 1431)
assert all(c >= 16 for c in (*R_ORDER, *L_ORDER, NODATA)) and STREAM < 16 and WAY < 16


def tile_y(lat, z=ZOOM):
    return math.floor((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * (1 << z))


def tile_x(lon, z=ZOOM):
    return math.floor((lon + 180) / 360 * (1 << z))


def varints(values):
    out = bytearray()
    for v in values:
        while v >= 0x80:
            out.append(v & 0x7F | 0x80)
            v >>= 7
        out.append(v)
    return bytes(out)


def directory(entries):
    """entries [(tile id, offset, length, run length)] ascending -> gzip directory (PMTiles v3 spec)."""
    ids = [e[0] for e in entries]
    offs = [0 if i and e[1] == entries[i - 1][1] + entries[i - 1][2] else e[1] + 1 for i, e in enumerate(entries)]
    raw = varints([len(entries)] + [b - a for a, b in zip([0] + ids, ids)] + [e[3] for e in entries]
                  + [e[2] for e in entries] + offs)
    return gzip.compress(raw, 9, mtime=0)


def write_pmtiles(path, tiles, meta, bounds):
    """tiles {tile id: gzip bytes}; identical tiles stored once (same offset), consecutive ones as one run."""
    data, entries, seen = bytearray(), [], {}
    for tid in sorted(tiles):
        blob = tiles[tid]
        if blob not in seen:
            seen[blob] = len(data)
            data += blob
        off = seen[blob]
        last = entries[-1] if entries else None
        if last and last[1] == off and last[0] + last[3] == tid:
            last[3] += 1
        else:
            entries.append([tid, off, len(blob), 1])
    root, leaves = directory(entries), b""
    leaf_size = 4096
    while len(root) > 16384 - 127:  # header + root must fit the first 16 KiB
        pointers, parts = [], []
        for i in range(0, len(entries), leaf_size):
            leaf = directory(entries[i:i + leaf_size])
            pointers.append([entries[i][0], sum(map(len, parts)), len(leaf), 0])
            parts.append(leaf)
        root, leaves = directory(pointers), b"".join(parts)
        leaf_size *= 2
    metadata = gzip.compress(json.dumps(meta, sort_keys=True).encode(), 9, mtime=0)
    root_off = 127
    meta_off = root_off + len(root)
    leaf_off = meta_off + len(metadata)
    data_off = leaf_off + len(leaves)
    w, s, e, n = bounds
    header = b"PMTiles" + bytes([3]) + struct.pack(
        "<11Q", root_off, len(root), meta_off, len(metadata), leaf_off, len(leaves), data_off, len(data),
        sum(x[3] for x in entries), len(entries), len(seen)) + bytes([1, 2, 2, 0, ZOOM, ZOOM]) + struct.pack(
        "<4i", round(w * 1e7), round(s * 1e7), round(e * 1e7), round(n * 1e7)) + bytes([ZOOM]) + struct.pack(
        "<2i", round((w + e) / 2 * 1e7), round((s + n) / 2 * 1e7))
    assert len(header) == 127
    Path(path).write_bytes(header + root + metadata + leaves + bytes(data))


class Reader(osmium.SimpleHandler):
    """Collects WKB per layer: A landcover, R restriction areas, L linear obstacles, W walkable ways, S streams."""

    def __init__(self, iso):
        super().__init__()
        self.iso, self.wkb, self.country = iso, osmium.geom.WKBFactory(), None
        self.layers = {k: ([], []) for k in "ARLWS"}  # (codes, wkb bytes)
        self.skipped = 0

    def add(self, classes, make):
        try:
            g = bytes.fromhex(make())
        except Exception:  # missing nodes at the extract edge, too few points, broken multipolygon
            self.skipped += 1
            return
        for layer, code in classes:
            self.layers[layer][0].append(code)
            self.layers[layer][1].append(g)

    def way(self, w):
        classes = way_classes(w.tags)
        if classes:
            self.add(classes, lambda: self.wkb.create_linestring(w))

    def area(self, a):
        t = a.tags
        if t.get("boundary") == "administrative" and t.get("admin_level") == "2" and not a.from_way() \
                and self.iso in (t.get("ISO3166-1"), t.get("ISO3166-1:alpha2")):
            try:
                self.country = shapely.from_wkb(bytes.fromhex(self.wkb.create_multipolygon(a)))
            except Exception as e:
                print(f"country polygon broken: {e}", file=sys.stderr)
        classes = area_classes(t)
        if classes:
            self.add(classes, lambda: self.wkb.create_multipolygon(a))


def merc(geoms):
    return shapely.transform(geoms, lambda xy: np.column_stack(TO_MERC.transform(xy[:, 0], xy[:, 1])))


def polygons_valid(g):
    """Invalid polygons made valid, keeping only their polygonal parts. Returns (geoms, number fixed)."""
    bad = np.flatnonzero(~shapely.is_valid(g))
    for i in bad:
        v = shapely.make_valid(g[i])
        if v.geom_type not in ("Polygon", "MultiPolygon"):
            parts = [p for p in shapely.get_parts(v) if p.geom_type in ("Polygon", "MultiPolygon")]
            v = shapely.union_all(parts) if parts else shapely.Polygon()
        g[i] = v
    return g, len(bad)


def write_geojson(path, codes, geoms):
    """FeatureCollection in EPSG:3857 (legacy crs member, so GDAL burns the coordinates as they are), property c."""
    keep = ~shapely.is_empty(geoms)
    with open(path, "w", encoding="utf-8") as f:
        f.write('{"type":"FeatureCollection","crs":{"type":"name","properties":{"name":"urn:ogc:def:crs:EPSG::3857"}},'
                '"features":[\n')
        first = True
        for c, gj in zip(np.asarray(codes)[keep], shapely.to_geojson(geoms[keep])):
            f.write(("" if first else ",\n") + f'{{"type":"Feature","properties":{{"c":{int(c)}}},"geometry":{gj}}}')
            first = False
        f.write("\n]}\n")
    return int(keep.sum())


def crossing_pieces(ways, obstacles, radius):
    """Pieces of walkable ways within radius of the points where they cross a linear obstacle: a way that crosses it
    (shapely crosses), or two or more ways that end at the same point on it (a way split at a gate). These cells stay
    open in the obstacle; elsewhere an obstacle wins over a way that runs along it.
    shortcut: two ways ending at one obstacle point from the same side also open it (rare); check sides if it matters."""
    if not len(ways) or not len(obstacles):
        return np.empty(0, dtype=object)
    tree = shapely.STRtree(obstacles)
    wi, oi = tree.query(ways, predicate="crosses")
    parts, idx = shapely.get_parts(shapely.intersection(ways[wi], obstacles[oi]), return_index=True)
    point = shapely.get_type_id(parts) == 0
    way_idx, centres = list(wi[idx[point]]), list(parts[point])
    n = len(ways)
    ends = np.concatenate([shapely.get_point(ways, 0), shapely.get_point(ways, -1)])
    on = np.unique(tree.query(ends, predicate="intersects")[0])
    groups = {}
    for e, (x, y) in zip(on, shapely.get_coordinates(ends[on])):
        groups.setdefault((x, y), set()).add(int(e % n))
    for (x, y), ws in sorted(groups.items()):
        if len(ws) >= 2:
            for w in sorted(ws):
                way_idx.append(w)
                centres.append(shapely.Point(x, y))
    if not way_idx:
        return np.empty(0, dtype=object)
    pieces = shapely.intersection(ways[np.array(way_idx)], shapely.buffer(np.array(centres, dtype=object), radius))
    print(f"crossings: {int(point.sum())} crossing points, {sum(len(w) >= 2 for w in groups.values())} split-way points",
          file=sys.stderr)
    return pieces


def gdal(*args):
    cmd = shlex.split(os.environ.get("GDAL", "")) + [str(a) for a in args]
    subprocess.run(cmd, check=True)


def close_diagonals(cls, lin):
    """Make obstacles 4-connected so an 8-neighbour step cannot pass between two diagonal obstacle cells: in every
    2x2 block whose only obstacles are one diagonal pair, the bottom passable cell takes the class of the bottom
    obstacle cell. Row 0 is context (never changed), so bands can be done top-down. In place; marks lin."""
    while True:
        imp = cls >= 16
        a, b, c, d = imp[:-1, :-1], imp[:-1, 1:], imp[1:, :-1], imp[1:, 1:]
        pa = np.nonzero(a & d & ~b & ~c)  # set bottom-left from bottom-right
        pb = np.nonzero(b & c & ~a & ~d)  # set bottom-right from bottom-left
        if not len(pa[0]) and not len(pb[0]):
            return
        cls[pa[0] + 1, pa[1]] = cls[pa[0] + 1, pa[1] + 1]
        lin[pa[0] + 1, pa[1]] = True
        cls[pb[0] + 1, pb[1] + 1] = cls[pb[0] + 1, pb[1]]
        lin[pb[0] + 1, pb[1] + 1] = True


_t = np.array([[16, 0, 0], [0, 16, 0], [0, 0, 0]], dtype=np.uint8)
_l = np.zeros_like(_t, dtype=bool)
close_diagonals(_t, _l)
assert _t.tolist() == [[16, 0, 0], [16, 16, 0], [0, 0, 0]] and _l.sum() == 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pbf", required=True)
    ap.add_argument("--iso", required=True)
    ap.add_argument("--dem", required=True, nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--build", default="")
    ap.add_argument("--tile-size", type=int, default=512, choices=(256, 512))
    ap.add_argument("--keep", action="store_true", help="keep the intermediate GeoJSON and raster files")
    args = ap.parse_args()
    out = Path(args.out).resolve()
    tmp = out / f"terrain-{args.iso}-tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    T = args.tile_size
    steps, t0 = [], time.monotonic()

    def step(name):
        nonlocal t0
        now = time.monotonic()
        steps.append((name, round(now - t0)))
        print(f"step {name}: {now - t0:.0f} s", file=sys.stderr)
        t0 = now

    # 1. OSM
    h = Reader(args.iso)
    h.apply_file(str(args.pbf), locations=True, idx="flex_mem")
    if h.country is None:
        sys.exit(f"no admin_level=2 boundary with ISO3166-1={args.iso}")
    counts = {k: len(v[0]) for k, v in h.layers.items()}
    print(f"{args.iso}: features per layer {counts}, {h.skipped} skipped (no geometry)", file=sys.stderr)
    step("read OSM (pyosmium)")

    # 2. Grid: the z12 tiles of the country's bounding box, EPSG:3857
    west, south, east, north = h.country.bounds
    x0, x1, y0, y1 = tile_x(west), tile_x(east), tile_y(north), tile_y(south)
    tile_m = 2 * HALF / (1 << ZOOM)
    te = (-HALF + x0 * tile_m, HALF - (y1 + 1) * tile_m, -HALF + (x1 + 1) * tile_m, HALF - y0 * tile_m)
    W, H = (x1 - x0 + 1) * T, (y1 - y0 + 1) * T
    res = tile_m / T
    grid = ["-te", *(repr(v) for v in te), "-ts", W, H]
    cache = ["--config", "GDAL_CACHEMAX", str(min(8192, W * H // 2 ** 20 + 256))]  # whole raster in one chunk
    print(f"grid: tiles x {x0}-{x1}, y {y0}-{y1}, {W} x {H} cells of {res:.2f} m (Mercator)", file=sys.stderr)

    # 3. Vector layers for GDAL
    def geoms(layer, polygonal):
        codes, wkbs = h.layers[layer]
        g = merc(shapely.from_wkb(wkbs)) if wkbs else np.empty(0, dtype=object)
        h.layers[layer] = ([], [])
        fixed = 0
        if polygonal and len(g):
            g, fixed = polygons_valid(g)
        return np.asarray(codes, dtype=np.uint8), g, fixed

    files, fixed = {}, {}
    codes, g, fixed["A"] = geoms("A", True)
    order = np.lexsort((np.arange(len(g)), -shapely.area(g))) if len(g) else np.empty(0, dtype=int)
    files["A"] = write_geojson(tmp / "A.geojson", codes[order], g[order])  # largest first: smaller polygons win
    del g
    codes, g, fixed["R"] = geoms("R", True)
    order = np.lexsort((np.arange(len(g)), [R_ORDER.index(c) for c in codes])) if len(g) else np.empty(0, dtype=int)
    files["R"] = write_geojson(tmp / "R.geojson", codes[order], g[order])
    del g
    codes, g, _ = geoms("S", False)
    files["S"] = write_geojson(tmp / "S.geojson", codes, g)
    lcodes, lg, _ = geoms("L", False)
    order = np.lexsort((np.arange(len(lg)), [L_ORDER.index(c) for c in lcodes])) if len(lg) else np.empty(0, dtype=int)
    files["L"] = write_geojson(tmp / "L.geojson", lcodes[order], lg[order])
    wcodes, wg, _ = geoms("W", False)
    files["W"] = write_geojson(tmp / "W.geojson", wcodes, wg)
    pieces = crossing_pieces(wg, lg, 1.5 * res)
    files["C"] = write_geojson(tmp / "C.geojson", np.full(len(pieces), WAY, dtype=np.uint8), pieces)
    del lg, wg, pieces
    country_m = merc(shapely.make_valid(h.country))
    files["K"] = write_geojson(tmp / "K.geojson", [1], np.array([country_m], dtype=object))
    print(f"features written {files}, invalid polygons fixed {fixed}", file=sys.stderr)
    step("vector layers (shapely, crossings)")

    # 4. DEM onto the grid (bilinear, Float32, -32768 = none)
    gdal("gdalbuildvrt", "-q", "-overwrite", tmp / "dem.vrt", *[Path(p).resolve() for p in args.dem])
    gdal("gdalwarp", "-q", "-overwrite", "-s_srs", "EPSG:4326", "-t_srs", "EPSG:3857", *grid, "-r", "bilinear",
         "-ot", "Float32", "-dstnodata", "-32768", "-of", "ENVI", "-multi", "-wo", "NUM_THREADS=ALL_CPUS",
         "-wm", "1024", tmp / "dem.vrt", tmp / "dem.bin")
    step("DEM warp (gdalwarp)")

    # 5. Rasterise: all touched for obstacles and the country (border cells belong to both countries)
    for name, touched in (("A", False), ("S", False), ("R", True), ("L", True), ("W", False), ("C", True), ("K", True)):
        burn = ["-a", "c"] if files[name] else ["-burn", "0"]  # an empty layer has no field c
        gdal("gdal_rasterize", "-q", *cache, *burn, "-ot", "Byte", "-init", "0", *grid, "-of", "ENVI",
             *(["-at"] if touched else []), tmp / f"{name}.geojson", tmp / f"{name}.bin")
    step("rasterise (gdal_rasterize)")

    # 6. Combine per tile row, slope, tiles
    ras = {k: np.memmap(tmp / f"{k}.bin", dtype=np.uint8, mode="r", shape=(H, W)) for k in "ASRLWCK"}
    dem = np.memmap(tmp / "dem.bin", dtype="<f4", mode="r", shape=(H, W))
    class_cells, band_cells = np.zeros(32, dtype=np.int64), np.zeros(8, dtype=np.int64)
    class_band = np.zeros((32, 8), dtype=np.int64)  # GLO-30 is a surface model: false steep cells at forest edges show here
    covered = inside = 0
    area_m2 = 0.0
    out_tiles = {}
    halo = None
    for ty in range(y1 - y0 + 1):
        r0, r1 = ty * T, (ty + 1) * T
        k = ras["K"][r0:r1] > 0
        a = np.array(ras["A"][r0:r1])
        inside += int(k.sum())
        covered += int((k & (a != UNKNOWN)).sum())
        cls = a
        s = ras["S"][r0:r1]
        cls = np.where((s > 0) & (cls < 16), s, cls)
        cls = stack(cls, np.array(ras["R"][r0:r1]))
        lv = np.array(ras["L"][r0:r1])
        lin = lv > 0
        cls = stack(cls, lv)
        if halo is not None:
            c2, l2 = np.vstack([halo, cls]), np.vstack([np.zeros((1, W), bool), lin])
            close_diagonals(c2, l2)
            cls, lin = c2[1:], l2[1:]
        else:
            close_diagonals(cls, lin)
        halo = cls[-1:].copy()
        way = ((ras["W"][r0:r1] > 0) & ~lin) | (ras["C"][r0:r1] > 0)
        cls = np.where(way, WAY, cls)
        cls = np.where(k, cls, NODATA).astype(np.uint8)
        # slope: central differences on the ground cell size res * cos(lat) = res / cosh(y / R)
        lo, hi = max(r0 - 1, 0), min(r1 + 1, H)
        z = np.array(dem[lo:hi], dtype=np.float64)
        z[z <= -32767] = np.nan
        if r0 == 0:
            z = np.vstack([z[:1], z])
        if r1 == H:
            z = np.vstack([z, z[-1:]])
        z = np.pad(z, ((0, 0), (1, 1)), mode="edge")
        ymerc = te[3] - (np.arange(r0, r1) + 0.5) * res
        ground = res / np.cosh(ymerc / R_EARTH)
        grad = np.hypot(z[1:-1, 2:] - z[1:-1, :-2], z[2:, 1:-1] - z[:-2, 1:-1]) / (2 * ground[:, None])
        with np.errstate(invalid="ignore"):
            deg = np.degrees(np.arctan(grad))
        band = np.full(cls.shape, 7, dtype=np.uint8)
        ok = ~np.isnan(deg)
        band[ok] = np.minimum(deg[ok] // 10, 4).astype(np.uint8)
        class_cells += np.bincount(cls[k], minlength=32)
        band_cells += np.bincount(band[k], minlength=8)
        class_band += np.bincount(cls[k].astype(np.int64) * 8 + band[k], minlength=256).reshape(32, 8)
        area_m2 += float((k.sum(axis=1) * ground ** 2).sum())
        cell = (band << 5 | cls).astype(np.uint8)
        for tx in range(x1 - x0 + 1):
            c0 = tx * T
            if k[:, c0:c0 + T].any():
                out_tiles[tile_id(ZOOM, x0 + tx, y0 + ty)] = gzip.compress(
                    np.ascontiguousarray(cell[:, c0:c0 + T]).tobytes(), 9, mtime=0)
    del ras, dem
    step("combine, slope, gzip tiles")

    # 7. PMTiles
    name = f"terrain-{args.iso}{'-' + args.build if args.build else ''}.pmtiles"
    meta = {"name": name, "format": "np-map-terrain", "format_version": 1, "tile_size": T, "zoom": ZOOM,
            "cell": "byte = slope_band << 5 | class; rows north to south; gzip", "impassable": "class >= 16",
            "classes": {str(c): v for c, v in CLASSES.items()}, "slope_bands": {str(b): v for b, v in BANDS.items()},
            "iso": args.iso, "build": args.build,
            "attribution": "© OpenStreetMap contributors (ODbL); slope produced using Copernicus WorldDEM-30 © DLR "
                           "e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by "
                           "the European Union and ESA; all rights reserved"}
    path = out / name
    write_pmtiles(path, out_tiles, meta, (west, south, east, north))
    size = path.stat().st_size
    step("write PMTiles")

    # Checks (data-pipeline rule: counts, area sanity, validity)
    assert out_tiles, "no tile inside the country"
    assert inside > 0 and 0 <= covered <= inside
    assert set(np.flatnonzero(class_cells)) <= set(CLASSES), np.flatnonzero(class_cells)
    assert set(np.flatnonzero(band_cells)) <= set(BANDS), np.flatnonzero(band_cells)
    geod_km2 = abs(Geod(ellps="WGS84").geometry_area_perimeter(shapely.make_valid(h.country))[0]) / 1e6
    ratio = area_m2 / 1e6 / geod_km2
    assert 0.97 < ratio < 1.03, f"cell area {area_m2 / 1e6:.1f} km2 vs country polygon {geod_km2:.1f} km2"
    back = list(read_tiles(path))
    assert sum(1 for _ in back) == len(out_tiles), "PMTiles read back: tile count differs"
    if not args.keep:
        for f in tmp.iterdir():
            f.unlink()
        tmp.rmdir()

    share = covered / inside
    with open(out / "terrain-measure.md", "w", encoding="utf-8") as f:
        f.write(f"## Terrain raster {args.iso}, {T} px tiles (z{ZOOM}, {res * math.cos(math.radians((south + north) / 2)):.1f} m "
                f"cells at the mid latitude)\n\n| Step | Seconds |\n|---|---|\n")
        f.writelines(f"| {n} | {s} |\n" for n, s in steps)
        f.write(f"\n| Measure | Value |\n|---|---|\n| file | {name} |\n| bytes | {size:,} |\n| tiles | {len(out_tiles):,} "
                f"({len(set(out_tiles.values())):,} distinct) |\n| cells inside the country | {inside:,} |\n"
                f"| area from cells / polygon | {area_m2 / 1e6:,.1f} / {geod_km2:,.1f} km² |\n"
                f"| share covered by an OSM landcover polygon | {share:.1%} |\n"
                f"| features A/R/L/W/S/C | {files['A']:,} / {files['R']:,} / {files['L']:,} / {files['W']:,} / "
                f"{files['S']:,} / {files['C']:,} |\n| invalid polygons fixed | {fixed} |\n| skipped (no geometry) | {h.skipped:,} |\n")
        f.write("\n| Class | Name | Cells | Share |\n|---|---|---|---|\n")
        f.writelines(f"| {c} | {CLASSES[c]} | {class_cells[c]:,} | {class_cells[c] / inside:.2%} |\n"
                     for c in sorted(CLASSES) if class_cells[c])
        f.write("\n| Slope band | Range | Cells | Share |\n|---|---|---|---|\n")
        f.writelines(f"| {b} | {BANDS[b]} | {band_cells[b]:,} | {band_cells[b] / inside:.2%} |\n"
                     for b in sorted(BANDS) if band_cells[b])
        bands = sorted(BANDS)
        f.write("\n| Class / slope band | " + " | ".join(map(str, bands)) + " | share in band 4 |\n|---|"
                + "---|" * (len(bands) + 1) + "\n")
        for c in sorted(CLASSES):
            if class_cells[c]:
                row = " | ".join(f"{class_band[c, b]:,}" for b in bands)
                f.write(f"| {c} {CLASSES[c].split(' (')[0]} | {row} | {class_band[c, 4] / class_cells[c]:.2%} |\n")
    assert class_band.sum(axis=1).tolist() == class_cells.tolist()
    print((out / "terrain-measure.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
