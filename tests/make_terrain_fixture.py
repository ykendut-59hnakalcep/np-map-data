"""Write a tiny synthetic OSM file and DEM (not real data) for scripts/build_terrain.py; tests/check_terrain.py knows
where every object is.

usage: make_terrain_fixture.py OUT.osm OUT.asc
Country 19.002-19.058 E x 47.495-47.538 N (spans z12 tiles 2264/1431 and 2264/1432). South strip (lat < 47.520) is
farmland with smaller landcover polygons on top; the north part has no landcover (class unknown) and holds the obstacles.
DEM (ESRI ASCII grid, 1 arcsecond, WGS84): flat 100 m west of 19.030, 15 deg ramp to 19.040, 50 deg ramp to 19.045, flat
east of it (heights vary with longitude only).
"""
import math, sys

nodes, ways, rels = [], [], []


def tags(t):
    return "".join(f'<tag k="{k}" v="{v}"/>' for k, v in (t or {}).items())


def node(lon, lat):
    nodes.append(f'<node id="{len(nodes) + 1}" version="1" lat="{lat}" lon="{lon}"/>')
    return len(nodes)


def way(nds, t=None):
    nds = [n if isinstance(n, int) else node(*n) for n in nds]
    ways.append(f'<way id="{len(ways) + 1}" version="1">' + "".join(f'<nd ref="{n}"/>' for n in nds) + tags(t) + "</way>")
    return len(ways)


def box(x0, y0, x1, y1, t=None):
    a = node(x0, y0)
    return way([a, (x1, y0), (x1, y1), (x0, y1), a], t)


def rel(members, t):
    m = "".join(f'<member type="way" ref="{w}" role="{r}"/>' for w, r in members)
    rels.append(f'<relation id="{len(rels) + 1}" version="1">{m}{tags(t)}</relation>')


rel([(box(19.002, 47.495, 19.058, 47.538), "outer")],
    {"type": "boundary", "boundary": "administrative", "admin_level": "2", "ISO3166-1": "HU", "name": "Testland"})
# South strip: landcover, smaller polygons win
box(19.002, 47.495, 19.058, 47.520, {"landuse": "farmland"})
box(19.005, 47.505, 19.015, 47.515, {"landuse": "forest"})
box(19.008, 47.508, 19.010, 47.510, {"landuse": "meadow"})
rel([(box(19.017, 47.505, 19.025, 47.513), "outer"), (box(19.020, 47.508, 19.022, 47.510), "inner")],
    {"type": "multipolygon", "natural": "water"})  # lake with an island (hole: farmland shows through)
for i, t in enumerate([{"natural": "scrub"}, {"natural": "wetland"}, {"natural": "scree"}, {"natural": "sand"},
                       {"landuse": "orchard"}, {"natural": "heath"}, {"landuse": "vineyard"}]):
    box(19.030 + 0.004 * i, 47.506, 19.033 + 0.004 * i, 47.510, t)
# North part: restriction areas (lat 47.5205-47.5235)
box(19.035, 47.5205, 19.040, 47.5235, {"landuse": "military"})
box(19.042, 47.5205, 19.046, 47.5235, {"landuse": "meadow", "access": "private"})
box(19.047, 47.5205, 19.052, 47.5235, {"natural": "wood", "access:offroad": "no"})
box(19.053, 47.5205, 19.057, 47.5235, {"landuse": "residential"})
box(19.031, 47.5205, 19.034, 47.5235, {"natural": "water", "access": "private"})  # private lake: stays water
way([(19.0355, 47.5225), (19.0395, 47.5225)], {"waterway": "river"})  # river inside the military area: stays military
box(19.0130, 47.5320, 19.0136, 47.5324, {"building": "yes"})
box(19.022, 47.5355, 19.024, 47.5375, {"natural": "glacier"})
# E1: square fence with a gate on its south side; the path is split at the gate (two ways end there)
gate = node(19.008, 47.526)
sw = node(19.005, 47.526)
way([sw, gate, (19.011, 47.526), (19.011, 47.530), (19.005, 47.530), sw], {"barrier": "fence"})
way([(19.008, 47.5245), gate], {"highway": "path"})
way([gate, (19.008, 47.528)], {"highway": "path"})
# E2: diamond fence (diagonal edges), no way through; a track along its south-east edge 4 m outside and a path that
# ends on its west corner must not open it
west_corner = node(19.0145, 47.528)
way([west_corner, (19.018, 47.5255), (19.0215, 47.528), (19.018, 47.5305), west_corner], {"barrier": "fence"})
way([(19.01804, 47.52546), (19.02154, 47.52796)], {"highway": "track"})
way([(19.0125, 47.528), west_corner], {"highway": "footway"})
# Lines
way([(19.0035, 47.5255), (19.0035, 47.5315)], {"natural": "cliff"})
way([(19.002, 47.523), (19.028, 47.523)], {"waterway": "river"})
way([(19.012, 47.5222), (19.012, 47.5238)], {"highway": "footway", "bridge": "yes", "layer": "1"})
way([(19.026, 47.525), (19.026, 47.531)], {"waterway": "stream"})
way([(19.029, 47.525), (19.029, 47.531)], {"waterway": "stream", "width": "5 m"})
level_crossing = node(19.030, 47.534)
way([(19.002, 47.534), level_crossing, (19.040, 47.534)], {"railway": "rail"})
way([(19.040, 47.534), (19.045, 47.534)], {"railway": "rail", "bridge": "yes", "layer": "1"})
way([(19.045, 47.534), (19.058, 47.534)], {"railway": "rail"})
way([(19.030, 47.532), level_crossing, (19.030, 47.536)], {"highway": "unclassified"})
way([(19.050, 47.525), (19.050, 47.538)], {"highway": "motorway"})
way([(19.047, 47.530), (19.053, 47.530)], {"highway": "residential", "bridge": "yes", "layer": "1"})
way([(19.010, 47.5365), (19.020, 47.5365)], {"aeroway": "runway"})
# Sea in the north-east corner (the country polygon includes it, as territorial waters do): a coastline of two ways
# going west then north-west from outside the east edge to outside the north edge, land on its left (south-west)
coast_mid = node(19.0545, 47.5362)
way([(19.059, 47.5352), coast_mid], {"natural": "coastline"})
way([coast_mid, (19.0535, 47.5390)], {"natural": "coastline"})

with open(sys.argv[1], "w", encoding="utf-8") as f:
    f.write('<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">' + "".join(nodes + ways + rels) + "</osm>")

# DEM
X0, Y0, CELL, NCOLS, NROWS = 18.99, 47.48, 1 / 3600, 288, 252  # 18.99-19.07 E, 47.48-47.55 N
M_PER_DEG = 111319.49 * math.cos(math.radians(47.515))


def height(lon):
    z = 100 + max(0, min(lon, 19.040) - 19.030) * M_PER_DEG * math.tan(math.radians(15))
    return z + max(0, min(lon, 19.045) - 19.040) * M_PER_DEG * math.tan(math.radians(50))


row = " ".join(f"{height(X0 + (i + 0.5) * CELL):.2f}" for i in range(NCOLS))
with open(sys.argv[2], "w", encoding="ascii") as f:
    f.write(f"ncols {NCOLS}\nnrows {NROWS}\nxllcorner {X0}\nyllcorner {Y0}\ncellsize {CELL:.12f}\nNODATA_value -9999\n")
    f.write((row + "\n") * NROWS)
