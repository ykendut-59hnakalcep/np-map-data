"""Street search file of one country from an OSM extract (vault decision "2026-12-29 Street search files").

Usage: street_index.py PBF ISO OUT_DIR BUILD
Writes OUT_DIR/streets-<ISO>-<BUILD>.sqlite.gz: the columns, folding and FTS rules of the search files (search schema 1), so the
app's query runs unchanged (DDL). One places row of kind 200 per street name and settlement:
  osm      empty: the app does not use a street's id, and the way ids are a tenth of the file
  lat/lon  middle of the street's way that lies nearest to the middle of the bbox; w/s/e/n: bbox of all its ways, null below BOX_KM
  extra    {"place": settlement, "in": municipality, "part": suburb}; "in" only when the settlement is part of another one,
           "part" only when the place has several streets of the name (Budapest). All are also in the row's full-text
           document (not in its key), so "fo utca" is an exact match and "fo utca szeged" a word match

Which ways: named ways of ROADS; WALKS (footways, steps, paths, tracks) when they continue such a road under the same name or
their middle lies in a street network (near_roads); JOINED only as a continuation. Each way belongs to the country its own
middle lies in, so a street over a border has its part in each file and two extracts never give the same way twice.

Which settlement: a place=city/town/village node owns the smallest administrative boundary (level 3-10) that has its name and
contains it. A street belongs to the smallest owned boundary around it; when other settlement nodes lie in that boundary
(villages of one municipality) the nearest one is "place" and the owner "in". Outside every owned boundary: the nearest node
within MAX_KM. No such node: no "place", the row stays. Nearest = distance / REACH (a town reaches further than a village).
"""
import atexit, functools, json, math, os, re, sys
from collections import Counter, defaultdict

import numpy as np
import osmium
import shapely
from shapely import wkb

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_region import search_names, search_row  # noqa: E402
import search_fold  # noqa: E402
from search_index import LANGS, create, finish  # noqa: E402

ROADS = {"trunk": 10, "primary": 10, "secondary": 10, "tertiary": 5, "unclassified": 0, "residential": 0, "living_street": 0,
         "pedestrian": 0}  # highway value -> importance bonus
WALKS = ("footway", "steps", "path", "track")
JOINED = ("service", "cycleway")
CLASSES = (*ROADS, *WALKS, *JOINED)
JOIN_KM = 0.5   # pieces of one name in one settlement closer than this (bbox gap, chained) are one street
MAX_KM = 10     # a street outside every owned boundary takes the nearest settlement up to here
fold = functools.cache(search_fold.fold)  # street names repeat
REACH = {1: 4, 2: 2, 3: 1, 5: 1}  # settlement kind (search kinds: city, town, village, suburb) -> weight of its distance
POP = {1: 100_000, 2: 10_000, 3: 500}  # population when the node has none
CELL = (0.003, 0.002)  # degrees lon, lat: about 220 m at 47° N (near_roads)
KM = 110.57  # km per degree of latitude
BOX_KM = 0.5    # shorter streets have no bbox (null, as points): the app then zooms to the point
# The names and columns of the search files (search_index.DDL), but places and keys are views: names, settlements and
# subdivisions repeat, so each is stored once and the file is half as large. Kind 200; 201-209 stay reserved ("71 - Search" §3.4).
# streets: one row per key, id = docid; the further names of a street are rows with its id in main and only name and main set.
# keys_fts has no prefix="2,3" index: a seventh of the file, little time saved (decision note).
# spots.lat, lon: mean point of its streets, degrees x 1e5; streets.lat, lon: offset from it; w, s, e, n: distance from the point to the edge of the bbox, degrees x 1e4.
DDL = f"""
PRAGMA journal_mode = DELETE;
PRAGMA user_version = 1;
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;
CREATE TABLE names(id INTEGER PRIMARY KEY, key TEXT NOT NULL, name TEXT, {', '.join(f'name_{x} TEXT' for x in LANGS)});
CREATE TABLE spots(id INTEGER PRIMARY KEY, sub TEXT, extra TEXT, lat INTEGER NOT NULL, lon INTEGER NOT NULL);
CREATE TABLE streets(id INTEGER PRIMARY KEY, main INTEGER, name INTEGER NOT NULL, spot INTEGER, lat INTEGER, lon INTEGER,
  importance INTEGER, w INTEGER, s INTEGER, e INTEGER, n INTEGER);
CREATE VIEW places AS SELECT t.id AS rowid, '' AS osm, 200 AS kind, p.sub AS sub, (p.lat + t.lat) * 10 AS lat, (p.lon + t.lon) * 10 AS lon,
  (p.lon + t.lon - t.w * 10) * 10 AS w, (p.lat + t.lat - t.s * 10) * 10 AS s,
  (p.lon + t.lon + t.e * 10) * 10 AS e, (p.lat + t.lat + t.n * 10) * 10 AS n,
  t.importance AS importance, n.name AS name, {', '.join(f'n.name_{x} AS name_{x}' for x in LANGS)}, p.extra AS extra
  FROM streets t JOIN names n ON n.id = t.name JOIN spots p ON p.id = t.spot WHERE t.main IS NULL;
CREATE VIEW keys AS SELECT t.id AS rowid, coalesce(t.main, t.id) AS place, n.key AS key FROM streets t JOIN names n ON n.id = t.name;
CREATE VIRTUAL TABLE keys_fts USING fts4(content="", tokenize=simple, key);
"""


class Reader(osmium.SimpleHandler):
    """Named ways as compact columns (Germany has millions) and the boundaries by name."""

    def __init__(self, iso):
        super().__init__()
        self.iso, self.wkb = iso, osmium.geom.WKBFactory()
        self.country, self.subs, self.bounds = None, [], []  # subs: (level, code, geom); bounds: (folded name, geom)
        self.names, self.batch, self.done = {}, [], []       # names: (shown, indexed-only) as tuples -> index

    def way(self, w):
        t = w.tags
        if t.get("highway") not in CLASSES or not t.get("name"):
            return
        try:
            line = self.wkb.create_linestring(w)
        except (RuntimeError, osmium.InvalidLocationError):  # one point, or nodes outside the extract
            return
        shown, alt = search_names(t)
        name = self.names.setdefault((tuple(shown.items()), tuple(alt)), len(self.names))
        self.batch.append((w.id, name, CLASSES.index(t.get("highway")), line))
        if len(self.batch) == 100_000:
            self.flush()

    def flush(self):
        if self.batch:
            ids, name, cls, lines = zip(*self.batch)
            g = shapely.from_wkb(lines)
            mid = shapely.get_coordinates(shapely.line_interpolate_point(g, 0.5, normalized=True))
            self.done.append((np.array(ids), np.array(name), np.array(cls, dtype=np.int8), mid, shapely.bounds(g)))
            self.batch = []

    def area(self, a):
        t = a.tags
        if t.get("boundary") != "administrative" or a.from_way():
            return
        try:
            g = shapely.make_valid(wkb.loads(self.wkb.create_multipolygon(a), hex=True))
        except Exception as e:  # broken multipolygons are skipped, as in build_region.py
            print(f"skip boundary {a.orig_id()}: {e}", file=sys.stderr)
            return
        level, code = t.get("admin_level", ""), t.get("ISO3166-2", "")
        if level == "2":
            if self.iso in (t.get("ISO3166-1"), t.get("ISO3166-1:alpha2")):
                self.country = g
            return
        if re.fullmatch(self.iso + r"-[A-Z0-9]{1,3}", code):
            self.subs.append((int(level), code, g))
        self.bounds.append((fold(t.get("name", "")), g))


def read(pbf, tmp, iso):
    """(settlement nodes as search_row(), Reader) of the extract; tmp: the filtered copy (deleted)."""
    nodes, names = [], set()
    kinds = {"city": 1, "town": 2, "village": 3, "suburb": 5}
    with osmium.BackReferenceWriter(tmp, ref_src=pbf, overwrite=True) as out:
        for o in osmium.FileProcessor(pbf).with_filter(osmium.filter.KeyFilter("place", "highway", "boundary")):
            t, typ = o.tags, o.type_str()
            if typ == "n":
                if t.get("place") in kinds and t.get("name") and o.location.valid():
                    nodes.append(search_row(f"n{o.id}", kinds[t.get("place")], t, o.location.lon, o.location.lat))
                    names.add(fold(t.get("name")))
            elif typ == "w":
                if t.get("highway") in CLASSES and t.get("name"):
                    out.add(o)
            # nodes come before relations in an extract, so only boundaries named like a settlement are assembled
            elif t.get("boundary") == "administrative" and re.fullmatch("[2-9]|10", t.get("admin_level", "")) and (
                    t.get("admin_level") == "2" or t.get("ISO3166-2", "").startswith(iso + "-") or fold(t.get("name", "")) in names):
                out.add(o)
    r = Reader(iso)
    r.apply_file(tmp, locations=True, idx="flex_mem")
    r.flush()
    os.remove(tmp)
    return nodes, r


def owned(nodes, bounds):
    """[(node index, boundary)]: each city, town or village with the smallest boundary of its name around it."""
    by_name = defaultdict(list)
    for name, g in bounds:
        by_name[name].append(g)
    out = []
    for i, n in enumerate(nodes):
        if n["kind"] <= 3:
            around = [g for g in by_name.get(fold(n["name"]["name"]), ()) if shapely.intersects_xy(g, n["lon"], n["lat"])]
            if around:
                out.append((i, min(around, key=shapely.area)))
    return out


def smallest(polygons, xy):
    """Index of the smallest polygon around each point, -1 = none."""
    order = sorted(range(len(polygons)), key=lambda i: shapely.area(polygons[i]))
    out = np.full(len(xy), len(order))
    if order:
        pt, rank = shapely.STRtree(shapely.points(xy)).query([polygons[i] for i in order], predicate="intersects")[::-1]
        np.minimum.at(out, pt, rank)
    return np.array([*order, -1])[out]


def nearest(xy, nodes, idx):
    """For each point the nearest of nodes[idx] (distance / REACH) as an index into nodes, and its distance in km."""
    at = np.array([(nodes[i]["lon"], nodes[i]["lat"]) for i in idx])
    d = np.hypot((xy[:, None, 0] - at[None, :, 0]) * np.cos(np.radians(xy[:, None, 1])), xy[:, None, 1] - at[None, :, 1]) * KM
    best = np.argmin(d / np.array([REACH[nodes[i]["kind"]] for i in idx]), axis=1)
    return np.array(idx)[best], d[np.arange(len(xy)), best]


def nearest_open(xy, nodes):
    """nearest() among all cities, towns and villages for points outside every owned boundary; -1 beyond MAX_KM."""
    idx = [i for i, n in enumerate(nodes) if n["kind"] <= 3]
    out = np.full(len(xy), -1)
    grid = defaultdict(list)  # half-degree squares, so each square only looks at the nodes around it
    for i in idx:
        grid[math.floor(nodes[i]["lon"] * 2), math.floor(nodes[i]["lat"] * 2)].append(i)
    squares = np.floor(xy * 2).astype(int)
    for x, y in np.unique(squares, axis=0):
        around = [i for dx in (-1, 0, 1) for dy in (-1, 0, 1) for i in grid.get((x + dx, y + dy), ())]
        rows = np.flatnonzero((squares == (x, y)).all(axis=1))
        for part in np.array_split(rows, len(rows) // 5000 + 1) if around else ():
            best, km = nearest(xy[part], nodes, around)
            out[part] = np.where(km <= MAX_KM, best, -1)
    return out


def chains(boxes):
    """Groups of row numbers whose boxes [w, s, e, n] lie within JOIN_KM of each other, directly or through others."""
    left, out = np.arange(len(boxes)), []
    cos = math.cos(math.radians(boxes[0][1]))
    while len(left):
        group, todo, left = [left[0]], [left[0]], left[1:]
        while todo and len(left):
            a, b = boxes[todo.pop()], boxes[left]
            dx = np.maximum(0, np.maximum(b[:, 0] - a[2], a[0] - b[:, 2])) * cos
            near = np.hypot(dx, np.maximum(0, np.maximum(b[:, 1] - a[3], a[1] - b[:, 3]))) * KM <= JOIN_KM
            group += list(left[near])
            todo += list(left[near])
            left = left[~near]
        out.append(np.array(sorted(group)))
    return out


def cells(xy):
    """CELL grid square of each point as one integer."""
    c = np.floor(xy / CELL).astype(np.int64)
    return c[:, 0] * 1_000_000 + c[:, 1]


def near_roads(xy, roads):
    """True for the points whose CELL or one of its 8 neighbours is among the squares of the roads (roughly 200-600 m)."""
    c, hit = cells(xy), np.zeros(len(xy), dtype=bool)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            hit |= np.isin(c + dx * 1_000_000 + dy, roads)
    return hit


def importance(place, cls):
    """0-100, below settlements and most POIs: the size of the place, then the class of the road."""
    v = 30
    if place:
        v += min(50, 8 * math.log10(1 + max(0, place["extra"].get("pop") or POP[place["kind"]])))
    return round(v + max(ROADS.get(CLASSES[c], 0) for c in cls))


def streets(nodes, r, iso):
    """Rows of one country file (write), in place and name order."""
    assert r.country is not None, f"no admin_level=2 boundary with ISO3166-1={iso}"
    ids, name, cls, mid, box = (np.concatenate(c) for c in zip(*r.done))
    shapely.prepare(r.country)
    keep = shapely.intersects_xy(r.country, mid[:, 0], mid[:, 1])
    print(f"{iso} streets: {len(ids):,} named ways, {np.count_nonzero(~keep):,} outside the country", file=sys.stderr)
    order = np.argsort(ids[keep])  # way order: same input, same file
    ids, name, cls, mid, box = (c[keep][order] for c in (ids, name, cls, mid, box))
    names = [(dict(shown), alt) for shown, alt in r.names]

    # unit = where a street lies: an owned boundary (0 ...), else a node (-2 - index), else nothing (-1)
    own = owned(nodes, r.bounds)
    unit = smallest([g for _, g in own], mid)
    open_ = np.flatnonzero(unit < 0)
    found = nearest_open(mid[open_], nodes)
    unit[open_] = np.where(found < 0, -1, -2 - found)
    inner = defaultdict(list)  # owned boundary -> every settlement and suburb node in it
    for i, u in enumerate(smallest([g for _, g in own], np.array([(n["lon"], n["lat"]) for n in nodes]))):
        inner[u].append(i)

    keys = {}
    key = np.array([keys.setdefault(fold(shown["name"]), len(keys)) for shown, _ in names])[name]
    roads = np.unique(np.concatenate([cells(mid[cls < len(ROADS)]), cells(box[cls < len(ROADS)][:, :2]), cells(box[cls < len(ROADS)][:, 2:])]))
    order = np.lexsort((ids, key, unit))
    starts = np.flatnonzero(np.r_[True, (np.diff(key[order]) != 0) | (np.diff(unit[order]) != 0)])
    found = []  # (unit, ways of one street, the way that holds the point)
    for part in np.split(order, starts[1:]):
        for group in chains(box[part]) if len(part) > 1 else [np.array([0])]:
            ways = part[group]
            b = box[ways]
            centre = [(b[:, 0].min() + b[:, 2].max()) / 2, (b[:, 1].min() + b[:, 3].max()) / 2]
            found.append((unit[ways[0]], ways, ways[np.argmin(np.hypot(*(mid[ways] - centre).T))]))
    at = np.array([p for _, _, p in found])
    walk = np.array([cls[ways].min() for _, ways, _ in found])  # below len(ROADS): has a road
    ok = (walk < len(ROADS)) | (walk < len(ROADS) + len(WALKS)) & near_roads(mid[at], roads)
    dropped = Counter(CLASSES[c] for c in walk[~ok])

    place, part = np.full((2, len(found)), -1)
    units = np.array([u for u, _, _ in found])
    place[units < -1] = -2 - units[units < -1]
    order = np.argsort(units, kind="stable")
    order = order[units[order] >= 0]
    for rows in np.split(order, np.flatnonzero(np.diff(units[order])) + 1) if len(order) else ():
        owner = own[units[rows[0]]][0]
        best, _ = nearest(mid[at[rows]], nodes, sorted({owner, *inner[units[rows[0]]]}))
        suburb = np.array([nodes[i]["kind"] == 5 for i in best])  # not a settlement of its own: only tells twins apart
        place[rows], part[rows] = np.where(suburb, owner, best), np.where(suburb, best, -1)

    level = min((lv for lv, _, _ in r.subs), default=None)
    subs = sorted((code, g) for lv, code, g in r.subs if lv == level)
    sub = np.full(len(found), len(subs))
    if subs:
        s, p = shapely.STRtree(shapely.points(mid[at])).query([g for _, g in subs], predicate="intersects")
        np.minimum.at(sub, p, s)
    out = []
    for i in np.flatnonzero(ok):
        u, ways, p = found[i]
        shown, alt = {}, []
        for n in dict.fromkeys(name[[p, *ways]]):  # the names of the way that holds the point win
            shown = {**names[n][0], **shown}
            alt += [names[n][0]["name"], *names[n][1]]
        b, node = box[ways], nodes[place[i]] if place[i] >= 0 else None
        where = {"place": node["name"]["name"]} if node else {}
        if u >= 0 and nodes[own[u][0]]["name"]["name"] != where["place"]:
            where["in"] = nodes[own[u][0]]["name"]["name"]
        ks = list(dict.fromkeys(k for k in map(fold, [*shown.values(), *alt]) if k))
        if fold(shown["name"]):  # a name without letters and digits cannot be found
            out.append({"way": int(ids[p]), "name": shown, "lon": mid[p][0], "lat": mid[p][1],
                        "bbox": [*b[:, :2].min(axis=0), *b[:, 2:].max(axis=0)], "sub": subs[sub[i]][0] if sub[i] < len(subs) else None,
                        "importance": importance(node, cls[ways]), "keys": ks, "part": nodes[part[i]]["name"]["name"] if part[i] >= 0 else None, "extra": where})
    twins = Counter((x["keys"][0], *x["extra"].values()) for x in out)
    for x in out:
        suburb = x.pop("part")
        if suburb and twins[x["keys"][0], *x["extra"].values()] > 1:
            x["extra"]["part"] = suburb
        x["near"] = " ".join(map(fold, x["extra"].values()))
    out.sort(key=lambda x: (x["sub"] or "", x["extra"].get("in", x["extra"].get("place", "")), x["extra"].get("place", ""), x["extra"].get("part", ""), x["keys"][0], x["way"]))
    same = Counter((x["keys"][0], *x["extra"].values()) for x in out)
    print(f"{iso} streets: {len(out):,} rows; {len(own):,} of {sum(n['kind'] <= 3 for n in nodes):,} settlement nodes own a boundary, "
          f"{np.count_nonzero(units[ok] >= 0):,} rows in one, {np.count_nonzero(units[ok] < -1):,} by nearest node, "
          f"{np.count_nonzero(units[ok] == -1):,} without a place; {sum('in' in x['extra'] for x in out):,} with \"in\"; "
          f"{sum(c for c in same.values() if c > 1):,} share name, place and part with another row; left out {dict(dropped)}", file=sys.stderr)
    return out


def write(path, iso, build, rows):
    """One street file (DDL) from the rows of streets(), then the checks of the search files (search_index.finish)."""
    con = create(path, DDL, iso, build)
    name_ids = {v: i for i, v in enumerate(sorted({v for x in rows for v in named(x)}, key=lambda v: [s or "" for s in v]), 1)}
    where = [(x["sub"], json.dumps(x["extra"], ensure_ascii=False, separators=(",", ":")) if x["extra"] else None) for x in rows]
    points = defaultdict(list)
    for spot, x in zip(where, rows):
        points[spot].append((round(x["lat"] * 1e5), round(x["lon"] * 1e5)))
    spots = {spot: (i, *(round(sum(c) / len(c)) for c in zip(*p))) for i, (spot, p) in enumerate(points.items(), 1)}
    main, more, docs = [], [], []
    for i, x in enumerate(rows, 1):
        first, *others = named(x)
        spot, lat0, lon0 = spots[where[i - 1]]
        lat, lon = round(x["lat"] * 1e5), round(x["lon"] * 1e5)
        w, s, e, n = x["bbox"]
        box = [None] * 4
        if math.hypot((e - w) * math.cos(math.radians(lat / 1e5)), n - s) * KM >= BOX_KM:  # rounded outward
            box = [math.ceil(d * 1e4) for d in (lon / 1e5 - w, lat / 1e5 - s, e - lon / 1e5, n - lat / 1e5)]
        main.append((i, None, name_ids[first], spot, lat - lat0, lon - lon0, x["importance"], *box))
        docs.append((first[0], x["near"]))
        more += [(i, name_ids[v], v[0], x["near"]) for v in others]
    con.executemany(f"INSERT INTO names VALUES ({', '.join('?' * (3 + len(LANGS)))})", ((i, *v) for v, i in name_ids.items()))
    con.executemany("INSERT INTO spots VALUES (?, ?, ?, ?, ?)", ((i, *v, *at) for v, (i, *at) in spots.items()))
    con.executemany(f"INSERT INTO streets VALUES ({', '.join('?' * 11)})", main)
    con.executemany("INSERT INTO streets(main, name) VALUES (?, ?)", (v[:2] for v in more))
    docs += [v[2:] for v in more]
    con.executemany("INSERT INTO keys_fts(docid, key) VALUES (?, ?)", ((i, " ".join(filter(None, d))) for i, d in enumerate(docs, 1)))
    return finish(con, path, iso, len(rows), [k for k, _ in docs])


def named(x):
    """The names rows of a street: its shown names with their key, then (key, no name) for every other key."""
    shown = x["name"]["name"]
    langs = [x["name"].get(f"name:{lang}") for lang in LANGS]
    return [(x["keys"][0], shown, *(None if v == shown else v for v in langs)), *((k, None, *[None] * len(LANGS)) for k in x["keys"][1:])]


def main(pbf, iso, out, build):
    assert re.fullmatch(r"[A-Z]{2}", iso) and re.fullmatch(r"[0-9A-Za-z._-]+", build), (iso, build)
    os.makedirs(out, exist_ok=True)
    nodes, r = read(pbf, os.path.join(out, f"{iso}-streets.osm.pbf"), iso)
    rows = streets(nodes, r, iso)
    # Checks: named, inside the country, bbox holds the point; search_index.finish checks counts, keys and size limits
    assert rows and all(x["name"].get("name") and x["keys"] for x in rows), f"{iso}: no streets or an empty name"
    xy = np.array([(x["lon"], x["lat"]) for x in rows])
    box = np.array([x["bbox"] for x in rows])
    assert shapely.intersects_xy(r.country, xy[:, 0], xy[:, 1]).all(), f"{iso}: a street outside the country"
    assert (box[:, :2] <= xy + 1e-9).all() and (xy <= box[:, 2:] + 1e-9).all() and len({x["way"] for x in rows}) == len(rows)
    name = f"streets-{iso}-{build}.sqlite.gz"
    n, k, raw, gz = write(os.path.join(out, name), iso, build, rows)
    print(f"{name}: {n:,} streets, {k:,} keys, {raw:,} B ({raw / n:.0f} per street), gz {gz:,} B ({gz / n:.1f} per street)", file=sys.stderr)


def peak(iso):
    import resource
    print(f"{iso} streets: peak memory {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:,.0f} MiB", file=sys.stderr)


if __name__ == "__main__":
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    if sys.platform != "win32":  # for the runner limits, as build_region.py; also after an error
        atexit.register(peak, sys.argv[2])
    main(*sys.argv[1:])
