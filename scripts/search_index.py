"""Offline search files (vault "70 - Design/71 - Search" §3): one gzipped SQLite FTS4 file per country.

Usage: search_index.py OUT_DIR WORK_DIR BUILD
Reads WORK_DIR/<ISO>-search.jsonl and <ISO>-search-supers.json (build_region.py) of every region and writes
OUT_DIR/search-<ISO>-<BUILD>.sqlite.gz (search schema 1, §3.3). The files must open with the framework SQLite of
API 28 (3.22): FTS4, no FTS5, no STRICT tables, no generated columns.

Steps:
  merge        one row per osm id across regions (extracts overlap at borders). Routes: the copy with the longest line
               keeps its point and country (its middle point lies there), the bboxes are joined
  superroutes  every recorded superroute / route_master resolves to its hiking children with ways (recursively, cycle
               guard, depth <= MAX_DEPTH): one kind-20 row with the parent's names, ref and network, the children's
               joined bbox and the middle of the longest child; children named like the parent are dropped, the others
               stay at importance - CHILD_PENALTY; a superroute with no child is dropped
  duplicates   POI nodes with an area of the same kind and folded name within POI_M metres are dropped (the area has a
               bbox); protected areas with the same folded name in one country within PARK_KM km are one row (the
               largest part's osm id, point and card, the joined bbox)
  importance   0-255 (§5, research "2026-12-26 Offline name search" §4)
  keys         every indexed name folded (search_fold.fold), one keys row and one keys_fts document per distinct key
"""
import gzip, json, math, os, re, shutil, sqlite3, sys
from glob import glob

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from search_fold import fold  # noqa: E402

SCHEMA = 1  # PRAGMA user_version and meta.schema; manifest files.search.schema
LANGS = ("hu", "en", "de", "sk", "cs", "pl")  # places.name_<lang> columns
PROTECTED_KIND, ROUTE_KIND = 10, 20
MAX_GZ, MAX_RAW = 64 << 20, 256 << 20  # the app refuses larger files (§3.2)
MAX_DEPTH, CHILD_PENALTY, POI_M, PARK_KM = 4, 40, 200, 5
SETTLEMENT = {1: 250, 2: 200, 3: 150, 4: 100, 5: 120}  # + up to 40 from the population
ROUTE_NET = {"iwn": 220, "nwn": 200, "rwn": 160, "lwn": 110}  # none: 90
POI = {32: 100, 40: 140, 41: 120, 42: 90, 43: 110, 44: 120, 45: 110, 46: 100, 47: 80, 48: 130, 50: 90, 51: 110,
       52: 120, 53: 120, 54: 110, 60: 110, 61: 140, 62: 140, 63: 130, 64: 140, 65: 120, 66: 110, 67: 100, 68: 120,
       69: 110, 70: 110, 80: 120, 81: 100, 82: 100}
EXTRA = ("cat", "cover", "area_km2", "website", "wikipedia", "ele", "ref", "net", "km")  # places.extra keys (the rest are importance inputs)
DDL = """
PRAGMA journal_mode = DELETE;
PRAGMA user_version = 1;
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;
CREATE TABLE places(osm TEXT NOT NULL, kind INTEGER NOT NULL, sub TEXT, lat INTEGER NOT NULL, lon INTEGER NOT NULL,
  w INTEGER, s INTEGER, e INTEGER, n INTEGER, importance INTEGER NOT NULL, name TEXT NOT NULL, name_hu TEXT,
  name_en TEXT, name_de TEXT, name_sk TEXT, name_cs TEXT, name_pl TEXT, extra TEXT);
CREATE TABLE keys(place INTEGER NOT NULL, key TEXT NOT NULL);
CREATE VIRTUAL TABLE keys_fts USING fts4(content="", tokenize=simple, prefix="2,3", key);
"""


def display(r):
    """Shown name of a row: name, else (routes) ref."""
    return r["name"].get("name") or r["extra"].get("ref") or ""


def around(a, b):
    """West and east of bboxes a and b on one number line: east + 360 for a box over the 180th meridian (west > east),
    and b moved by a whole turn where that brings it nearer to a."""
    (aw, ae), (bw, be) = ((x[0], x[2] + 360 * (x[0] > x[2])) for x in (a, b))
    turn = min((0, 360, -360), key=lambda t: max(ae, be + t) - min(aw, bw + t))
    return aw, ae, bw + turn, be + turn


def join(a, b):
    aw, ae, bw, be = around(a, b)
    w, e = min(aw, bw), max(ae, be)
    w, e = (-180, 180) if e - w >= 360 else (w + 360 * (w < -180), e - 360 * (e > 180))
    return [w, min(a[1], b[1]), e, max(a[3], b[3])]


def gap_km(a, b):
    """Distance between two bboxes [w, s, e, n] in km (0 when they touch or overlap); flat-earth, fine at 5 km."""
    aw, ae, bw, be = around(a, b)
    dx = max(0.0, bw - ae, aw - be) * 111.32 * math.cos(math.radians((a[1] + a[3] + b[1] + b[3]) / 4))
    return math.hypot(dx, max(0.0, b[1] - a[3], a[1] - b[3]) * 110.57)


def read(work):
    """({osm: row}, {osm: superroute}, isos) over every region."""
    rows, supers, isos = {}, {}, []
    for path in sorted(glob(os.path.join(work, "*-search.jsonl"))):
        iso = os.path.basename(path)[:2]
        assert re.fullmatch(r"[A-Z]{2}-search\.jsonl", os.path.basename(path)), path
        isos.append(iso)
        with open(path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                r["iso"] = iso
                old = rows.get(r["osm"])
                if old is None:
                    rows[r["osm"]] = r
                elif r["kind"] == ROUTE_KIND:  # cut at the border: the longer copy wins, bbox of both
                    keep, other = (r, old) if r["extra"].get("len", 0) > old["extra"].get("len", 0) else (old, r)
                    keep["bbox"] = join(keep["bbox"], other["bbox"])
                    rows[r["osm"]] = keep
        with open(path.replace("-search.jsonl", "-search-supers.json"), encoding="utf-8") as f:
            for k, v in json.load(f).items():
                supers.setdefault(k, v)
    return rows, supers, isos


def resolve(sid, supers, routes, depth=0, path=()):
    """Hiking routes with ways under superroute sid: children recursively, cycle guard, depth <= MAX_DEPTH."""
    out = []
    for c in supers[sid]["children"]:
        if c in routes:
            out.append(c)
        elif c in supers and c not in path and c != sid and depth < MAX_DEPTH:
            out += resolve(c, supers, routes, depth + 1, path + (sid,))
    return list(dict.fromkeys(out))


def add_supers(rows, supers):
    """One kind-20 row per resolvable superroute; drops or demotes its children (module doc). Returns (superroute rows
    written, children seen)."""
    routes = {k: r for k, r in rows.items() if r["kind"] == ROUTE_KIND}
    parents, written = {}, 0  # child osm -> folded names and refs of its superroutes
    for sid in sorted(supers):
        s, leaves = supers[sid], resolve(sid, supers, routes)
        if sid in rows or not leaves:
            continue
        main = max(leaves, key=lambda c: (routes[c]["extra"].get("len", 0), c))
        bbox = routes[main]["bbox"]
        for c in leaves:
            bbox = join(bbox, routes[c]["bbox"])
        x = {"ref": s["ref"], "net": s["net"], "km": round(sum(routes[c]["extra"].get("len", 0) for c in leaves), 1),
             "wd": s["wd"]}
        rows[sid] = {"osm": sid, "kind": ROUTE_KIND, "name": s["name"], "alt": s["alt"], "lon": routes[main]["lon"],
                     "lat": routes[main]["lat"], "bbox": bbox, "sub": routes[main]["sub"], "iso": routes[main]["iso"],
                     "extra": {k: v for k, v in x.items() if v}}
        written += 1
        for c in leaves:
            parents.setdefault(c, set()).update(fold(v) for v in (s["name"].get("name"), s["ref"]) if v)
    for c, names in sorted(parents.items()):
        if fold(display(rows[c])) in names:
            del rows[c]
        else:
            rows[c]["child"] = True
    return written, len(parents)


def drop_poi_nodes(rows):
    """POI nodes next to an area of the same kind and folded name (within POI_M metres of its bbox): the area stays."""
    areas = {}
    for r in rows.values():
        if r["kind"] >= 30 and r["osm"][0] != "n":
            areas.setdefault((r["kind"], fold(display(r))), []).append(r["bbox"])
    drop = [k for k, r in rows.items() if r["osm"][0] == "n" and any(
        gap_km([r["lon"], r["lat"], r["lon"], r["lat"]], b) * 1000 <= POI_M for b in areas.get((r["kind"], fold(display(r))), ()))]
    for k in drop:
        del rows[k]
    return len(drop)


def merge_parks(rows):
    """Protected areas with the same folded name in one country whose bboxes lie within PARK_KM of each other (through
    a chain of parts): one row with the largest part's osm id, point, names and card data, all parts' names indexed and
    the joined bbox."""
    groups, merged = {}, 0
    for r in rows.values():
        if r["kind"] == PROTECTED_KIND:
            groups.setdefault((r["iso"], fold(display(r))), []).append(r)
    for parts in groups.values():
        parts.sort(key=lambda r: (-r["extra"].get("km2", 0), r["osm"]))
        root = list(range(len(parts)))

        def find(i):
            while root[i] != i:
                i = root[i]
            return i
        for i in range(len(parts)):
            for j in range(i + 1, len(parts)):
                if gap_km(parts[i]["bbox"], parts[j]["bbox"]) <= PARK_KM:
                    a, b = sorted((find(i), find(j)))
                    root[b] = a  # the root is the cluster's lowest index = its largest part
        for i, r in enumerate(parts):
            big = parts[find(i)]
            if big is not r:
                big["bbox"] = join(big["bbox"], r["bbox"])
                big["alt"] = big["alt"] + list(r["name"].values()) + r["alt"]
                del rows[r["osm"]]
                merged += 1
    return merged


def importance(r):
    k, x = r["kind"], r["extra"]
    if k <= 5:
        v = SETTLEMENT[k] + min(40, 6 * math.log10(1 + max(0, x.get("pop", 0))))
    elif k == PROTECTED_KIND:
        v = 230 if x.get("cat") == "II" else 100 + 20 * math.log10(max(x.get("km2", 0), 1e-3))
    elif k == ROUTE_KIND:
        v = ROUTE_NET.get(x.get("net"), 90)
    elif k in (30, 31):
        v = 120 + min(60, max(0, x.get("ele", 0)) / 50)
    else:
        v = POI[k]
    v += 20 * bool(x.get("wd")) - CHILD_PENALTY * bool(r.get("child"))
    return max(0, min(255, round(v)))


def keys(r):
    """Distinct folded names of a row: name, name:xx, indexed-only names, and a route's ref."""
    names = list(r["name"].values()) + r["alt"] + ([r["extra"]["ref"]] if r["kind"] == ROUTE_KIND and r["extra"].get("ref") else [])
    return list(dict.fromkeys(k for k in map(fold, names) if k))


def e6(v):
    return round(v * 1e6)


def create(path, ddl, iso, build):
    """New empty database for path (without its .gz) with the tables of ddl and the meta rows."""
    raw = path[:-len(".gz")]
    if os.path.exists(raw):
        os.remove(raw)
    con = sqlite3.connect(raw)
    con.executescript(ddl)
    meta = {"schema": str(SCHEMA), "build": build, "country": iso}
    if re.match(r"\d{8}-", build):
        meta["created"] = f"{build[:4]}-{build[4:6]}-{build[6:8]}"  # the build date: same input, same file
    con.executemany("INSERT INTO meta VALUES (?, ?)", sorted(meta.items()))
    return con  # one transaction until finish(), so the number of steps does not change the file


def write(path, iso, build, rows):
    """One search file (schema §3.3), then its checks. rows: sorted, each with a display name and keys."""
    con = create(path, DDL, iso, build)
    places, key_rows = [], []
    for rowid, r in enumerate(rows, 1):
        name, b = display(r), r["bbox"] or [None] * 4
        x = {k: r["extra"][k] for k in EXTRA if k in r["extra"]}
        places.append((rowid, r["osm"], r["kind"], r["sub"], e6(r["lat"]), e6(r["lon"]),
                       *(None if v is None else e6(v) for v in b), importance(r), name,
                       *(None if r["name"].get("name:" + lang) in (None, name) else r["name"]["name:" + lang] for lang in LANGS),
                       json.dumps(x, ensure_ascii=False, separators=(",", ":")) if x else None))
        key_rows += [(rowid, k) for k in r["keys"]]
    con.executemany(f"INSERT INTO places(rowid, osm, kind, sub, lat, lon, w, s, e, n, importance, name, "
                    f"{', '.join('name_' + lang for lang in LANGS)}, extra) VALUES ({', '.join('?' * 19)})", places)
    con.executemany("INSERT INTO keys(rowid, place, key) VALUES (?, ?, ?)", [(i, p, k) for i, (p, k) in enumerate(key_rows, 1)])
    con.executemany("INSERT INTO keys_fts(docid, key) VALUES (?, ?)", [(i, k) for i, (_, k) in enumerate(key_rows, 1)])
    return finish(con, path, iso, len(places), [k for _, k in key_rows])


def finish(con, path, iso, n_places, keys):
    """Optimizes, checks and gzips a filled file. keys: the key of each keys row (docid order). Returns (places, keys, raw
    bytes, gz bytes)."""
    raw = path[:-len(".gz")]
    with con:
        con.execute("INSERT INTO keys_fts(keys_fts) VALUES('optimize')")
    con.execute("VACUUM")
    # Checks: integrity, counts, sampled keys are found through the index, schema version.
    # SQLite >= 3.44 also runs the FTS check in integrity_check; a contentless FTS4 table has no content to check
    # against, so messages about keys_fts are printed but not fatal; the index is checked by the lookups below.
    problems = [m for m, in con.execute("PRAGMA integrity_check") if m != "ok"]
    if problems:
        print(f"{raw}: integrity_check {problems[:5]}", file=sys.stderr)
    assert all("keys_fts" in m for m in problems), problems
    assert con.execute("SELECT count(*) FROM places").fetchone()[0] == n_places > 0, (iso, n_places)
    assert con.execute("SELECT count(*) FROM keys").fetchone()[0] == len(keys) >= n_places, iso
    for docid in range(1, len(keys) + 1, max(1, len(keys) // 1000)):
        k = keys[docid - 1]
        assert docid in {d for d, in con.execute("SELECT docid FROM keys_fts WHERE keys_fts MATCH ?", (f'"{k}"',))}, (iso, k)
    assert con.execute("PRAGMA user_version").fetchone()[0] == SCHEMA
    con.close()
    with open(raw, "rb") as fi, open(path, "wb") as fo, gzip.GzipFile(filename="", mode="wb", compresslevel=9, fileobj=fo, mtime=0) as g:
        shutil.copyfileobj(fi, g, 1 << 20)
    raw_bytes, gz_bytes = os.path.getsize(raw), os.path.getsize(path)
    os.remove(raw)
    assert raw_bytes <= MAX_RAW and gz_bytes <= MAX_GZ, (path, raw_bytes, gz_bytes)
    return n_places, len(keys), raw_bytes, gz_bytes


def main(out, work, build):
    assert re.fullmatch(r"[0-9A-Za-z._-]+", build), build
    # The runner's SQLite must have FTS4 (research §1 Check)
    sqlite3.connect(":memory:").execute('CREATE VIRTUAL TABLE t USING fts4(content="", tokenize=simple, prefix="2,3", key)')
    rows, supers, isos = read(work)
    assert isos, f"no <ISO>-search.jsonl in {work}"
    n_supers, children = add_supers(rows, supers)
    pois = drop_poi_nodes(rows)
    parks = merge_parks(rows)
    by_iso = {iso: [] for iso in isos}
    unnamed = 0
    for r in rows.values():
        r["keys"] = keys(r)
        if display(r) and r["keys"]:
            by_iso[r["iso"]].append(r)
        else:
            unnamed += 1  # routes without name and ref (kept until here as superroute children)
    print(f"search: {len(rows)} rows from {len(isos)} regions; {n_supers} of {len(supers)} superroutes written ({children} child "
          f"routes); {pois} POI nodes beside their area dropped; {parks} protected-area parts joined; {unnamed} routes without "
          f"name or ref left out; SQLite {sqlite3.sqlite_version}", file=sys.stderr)
    os.makedirs(out, exist_ok=True)
    total = 0
    for iso in isos:
        rs = sorted(by_iso[iso], key=lambda r: (r["kind"], r["osm"]))
        kinds = {}
        for r in rs:
            kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
        n, k, raw_bytes, gz_bytes = write(os.path.join(out, f"search-{iso}-{build}.sqlite.gz"), iso, build, rs)
        total += gz_bytes
        print(f"search-{iso}-{build}.sqlite.gz: {n:,} places, {k:,} keys, {raw_bytes:,} B, gz {gz_bytes:,} B; by kind "
              f"{dict(sorted(kinds.items()))}", file=sys.stderr)
    print(f"search: {total:,} B gz in {len(isos)} files", file=sys.stderr)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(*sys.argv[1:])
