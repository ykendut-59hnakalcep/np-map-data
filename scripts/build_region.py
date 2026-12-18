"""Build protected-area features, hiking and cycling routes, bike lanes and statistics for one country from an OSM extract.

Rules: vault decisions "2026-12-08 Protected areas and statistics definitions" (Q1-Q9),
"2026-12-09 Hiking routes in the weekly data build" (Q10, G21), "2026-12-11 Cycling routes in the data build"
and "Map layers" section 6 (property contract).

Outputs (in --out):
  <iso>-features.geojsonseq   one feature per protected area (OSM object), input for tippecanoe; cover_box (regions.py)
                              is the z10 tile rectangle a park pack downloads
  <iso>-route-ways.geojsonseq one line feature per member way of a route=hiking|foot relation:
                              {way, routes: {osm_id: 1 along the way / -1 against / 0 unknown}};
                              scripts/route_segments.py turns all regions' ways into the tippecanoe input
  <iso>-route-rels.json       {osm_id: properties} of those relations
  <iso>-cycling-ways.geojsonseq, <iso>-cycling-rels.json
                              the same for route=bicycle|mtb relations (not state=proposed); input of
                              route_segments.py ... cycling
  <iso>-bike-lanes.geojsonseq one line feature per road way and side with a bike lane or track: {side, kind, osm_id}
                              (bike_lanes); merged over borders by merge_features.py
  <iso>-stats.json            country + subdivision statistics (continent added by merge step)
  <iso>-regions.json          [{code, name, parent, bbox, cover}] of the same country and subdivisions (regions.py);
                              publish.py adds the bytes per PMTiles file and writes regions-<build>.json
"""
import argparse, json, math, re, sys
from pathlib import Path

import numpy as np
import osmium
import shapely
import shapely.geometry
import shapely.prepared
from shapely import wkb
from shapely.ops import unary_union
from pyproj import Transformer

from regions import bbox, cover, cover_box, cover_tiles

CATEGORIES = ["Ia", "Ib", "II", "III", "IV", "V", "VI", "non_iucn"]  # strictest first (Q2)
CLASS_MAP = {"1": "Ia", "1a": "Ia", "1b": "Ib", "2": "II", "3": "III", "4": "IV", "5": "V", "6": "VI",
             "7": "non_iucn", "97": "non_iucn", "98": "non_iucn", "99": "non_iucn"}
NAME_LANGS = ["en", "hu", "de", "sk", "cs", "pl"]
# Equal-area projection for all areas (World Cylindrical Equal Area, EPSG:6933).
TO_EA = Transformer.from_crs("EPSG:4326", "EPSG:6933", always_xy=True)
ROUTE_TYPES = {"hiking", "foot"}             # Q10
NETWORKS = {"iwn", "nwn", "rwn", "lwn"}      # Q10; other values are dropped
CYCLE_TYPES = {"bicycle", "mtb"}             # Bicycle view; written as property "route" (the rest is hiking)
CYCLE_NETWORKS = {"icn", "ncn", "rcn", "lcn"}
# Bike lanes along roads (vault decision "2026-12-14 Bike lanes file in the data build"). "separate" is left out: those
# tracks are mapped as their own highway=cycleway way, which the app draws from the base map.
CYCLEWAY_KEYS = ("cycleway", "cycleway:both", "cycleway:left", "cycleway:right")
LANE_KINDS = {"lane": "lane", "track": "track", "shared_lane": "shared_lane", "share_busway": "share_busway",
              "opposite_lane": "lane", "opposite_track": "track", "opposite_share_busway": "share_busway"}
ROADS = {c + s for c in ("motorway", "trunk", "primary", "secondary", "tertiary") for s in ("", "_link")} \
    | {"unclassified", "residential", "living_street", "service", "busway", "road"}
# G21. The order is also the left-to-right slot order where routes share a way (route_segments.py).
OSMC_COLORS = ("red", "blue", "green", "yellow", "black", "white", "orange", "purple", "brown", "gray")
JEL_COLORS = {"k": "blue", "p": "red", "s": "yellow", "z": "green"}  # HU jel=*: first letter = kék, piros, sárga, zöld


def known_color(value):
    """Colour name normalised to OSMC_COLORS, else None."""
    c = (value or "").strip().lower()
    c = {"grey": "gray"}.get(c, c)
    return c if c in OSMC_COLORS else None


def osmc_color(symbol):
    """Waycolor (first part) of osmc:symbol, normalised to OSMC_COLORS, else None. Waycolor black or white with a
    coloured foreground (e.g. black:blue:blue_rectangle, common in DE) gives the foreground colour, the colour hikers see."""
    parts = (symbol or "").split(":")
    c = known_color(parts[0])
    fg = known_color(parts[2].split("_", 1)[0]) if len(parts) > 2 else None
    return fg if c in ("black", "white") and fg not in (None, "black", "white") else c


def route_color(t):
    """Marked colour of a route: osmc:symbol, else the colour tag (first value), else the HU jel tag; else None."""
    jel = (t.get("jel") or "").strip().lower()
    return (osmc_color(t.get("osmc:symbol")) or known_color((t.get("colour") or "").split(";", 1)[0])
            or JEL_COLORS.get(jel[:1]))


def distance_km(value):
    """OSM distance tag (default unit km; 'm' and 'mi' accepted, decimal comma allowed) -> km, else None."""
    m = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*(km|m|mi)?\s*", value or "")
    if not m:
        return None
    v = float(m.group(1).replace(",", "."))
    return round(v / 1000 if m.group(2) == "m" else v * 1.609344 if m.group(2) == "mi" else v, 2)


def bike_lanes(t):
    """{"left"/"right" (seen along the way's node order): kind} of a road's bike lanes; {} if it has none.

    The tag of a side wins over cycleway:both, that over plain cycleway. Plain cycleway means both sides of a two-way
    road, also of a one-way road that is two-way for bikes (oneway:bicycle=no); on another one-way road the side of the
    traffic, and opposite_* the other side.
    shortcut: right-hand traffic only (all regions today); swap the one-way side when a left-hand country is added."""
    if t.get("highway") not in ROADS:
        return {}
    plain = t.get("cycleway") or ""
    oneway = t.get("oneway")
    opposite = plain.startswith("opposite")
    one_side = oneway in ("yes", "true", "1", "-1") or (t.get("junction") in ("roundabout", "circular") and oneway != "no")
    if one_side and (opposite or t.get("oneway:bicycle") != "no"):
        right = (oneway == "-1") == opposite
        sides = {"right" if right else "left": plain}
    else:
        sides = {"left": plain, "right": plain}
    found = {s: t.get("cycleway:" + s) or t.get("cycleway:both") or sides.get(s) for s in ("left", "right")}
    return {s: LANE_KINDS[v] for s, v in found.items() if v in LANE_KINDS}


def names(t, props):
    if t.get("name"):
        props["name"] = t.get("name")
    for lang in NAME_LANGS:
        v = t.get("name:" + lang)
        if v:
            props["name:" + lang] = v
    return props


def route_props(rid, t):
    props = names(t, {"osm_id": f"r{rid}"})
    cycling = t.get("route") in CYCLE_TYPES
    if cycling:
        props["route"] = t.get("route")
    if t.get("ref"):
        props["ref"] = t.get("ref")
    if t.get("network") in (CYCLE_NETWORKS if cycling else NETWORKS):
        props["network"] = t.get("network")
    c = route_color(t)
    if c:
        props["osmc_color"] = c
    d = distance_km(t.get("distance"))
    if d is not None:
        props["distance"] = d
    return props


def wanted(o):
    """Objects the pipeline reads: protected areas, admin boundaries (country + ISO 3166-2 units), hiking/foot routes,
    bicycle/mtb routes that are signposted (state=proposed ones are not on the ground yet)."""
    t = o.tags
    if t.get("boundary") in ("protected_area", "national_park") or t.get("leisure") == "nature_reserve":
        return category(t) is not None
    if o.type_str() != "r":
        return False
    if t.get("boundary") == "administrative":
        return t.get("admin_level") == "2" or "ISO3166-2" in t
    return t.get("type") == "route" and (t.get("route") in ROUTE_TYPES
                                         or t.get("route") in CYCLE_TYPES and t.get("state") != "proposed")


def prefilter(pbf, out_pbf):
    """Copies the wanted objects plus the ways/nodes they reference into out_pbf (keeps the node index small for
    large countries) and returns the route relations by output file prefix:
    {"route": hiking/foot, "cycling": bicycle/mtb}, each {id: (props, [way ids in member order])}, and the bike lanes
    {way id: bike_lanes()}."""
    routes, lanes = {"route": {}, "cycling": {}}, {}
    with osmium.BackReferenceWriter(str(out_pbf), ref_src=str(pbf), overwrite=True) as w:
        for o in osmium.FileProcessor(str(pbf), osmium.osm.WAY | osmium.osm.RELATION) \
                .with_filter(osmium.filter.KeyFilter("boundary", "leisure", "route", *CYCLEWAY_KEYS)):
            sides = bike_lanes(o.tags) if o.type_str() == "w" else {}
            if sides:
                lanes[o.id] = sides
            if sides or wanted(o):
                w.add(o)
                if o.type_str() == "r" and o.tags.get("type") == "route":  # some lane roads carry type=route too
                    kind = "cycling" if o.tags.get("route") in CYCLE_TYPES else "route"
                    routes[kind][o.id] = (route_props(o.id, o.tags), [m.ref for m in o.members if m.type == "w"])
    return routes, lanes


def way_directions(way_ids, lines):
    """Per member way (member order): 1 if the route runs along the way's node order, -1 against it, 0 if no
    neighbouring member way touches it (gap, single way, ring). lines: {way id: LineString}."""
    ends = [(lines[w].coords[0], lines[w].coords[-1]) for w in way_ids]
    dirs = []
    for i, (a, b) in enumerate(ends):
        prev_end = (ends[i - 1][1],) if i and dirs[-1] == 1 else (ends[i - 1][0],) if i and dirs[-1] == -1 \
            else ends[i - 1] if i else ()
        nxt = ends[i + 1] if i + 1 < len(ends) else ()
        dirs.append(1 if a in prev_end else -1 if b in prev_end else 1 if b in nxt else -1 if a in nxt else 0)
    return dirs


def category(tags):
    """Q1 mapping. Returns a category or None (excluded)."""
    pc = tags.get("protect_class")
    if pc is not None:
        return CLASS_MAP.get(pc.strip().lower())  # 11-29 and unknown values -> None
    if tags.get("boundary") == "national_park" or tags.get("leisure") == "nature_reserve":
        return "non_iucn"
    return None


def ea(geom):
    return shapely.transform(geom, lambda xy: np.column_stack(TO_EA.transform(xy[:, 0], xy[:, 1])))


def km2(geom_ea):
    return geom_ea.area / 1e6


class Collector(osmium.SimpleHandler):
    def __init__(self, iso, line_ways=frozenset()):
        super().__init__()
        self.iso = iso
        self.wkb = osmium.geom.WKBFactory()
        self.areas = []        # (osm_id, category, props, geom)
        self.country = None
        self.admin = []        # (admin_level, iso3166_2, name, geom)
        self.line_ways = line_ways
        self.ways = {}         # way id -> LineString, only member ways of routes and roads with bike lanes

    def way(self, w):
        if w.id in self.line_ways:
            coords = [(n.lon, n.lat) for n in w.nodes if n.location.valid()]
            if len(coords) >= 2:
                self.ways[w.id] = shapely.LineString(coords)

    def area(self, a):
        t = a.tags
        try:
            g = None
            boundary = t.get("boundary")
            if boundary in ("protected_area", "national_park") or t.get("leisure") == "nature_reserve":
                cat = category(t)
                if cat:
                    g = g or wkb.loads(self.wkb.create_multipolygon(a), hex=True)
                    osm_id = ("w" if a.from_way() else "r") + str(a.orig_id())
                    props = names(t, {"category": cat, "osm_id": osm_id})
                    self.areas.append((osm_id, cat, props, g))
            if boundary == "administrative" and not a.from_way():
                level = t.get("admin_level")
                if level == "2" and (t.get("ISO3166-1") == self.iso or t.get("ISO3166-1:alpha2") == self.iso):
                    self.country = wkb.loads(self.wkb.create_multipolygon(a), hex=True)
                    self.country_name = t.get("name", self.iso)
                code = t.get("ISO3166-2", "")
                if level and level.isdigit() and int(level) > 2 and re.fullmatch(self.iso + r"-[A-Z0-9]{1,3}", code):
                    g = g or wkb.loads(self.wkb.create_multipolygon(a), hex=True)
                    self.admin.append((int(level), code, t.get("name", code), g))
        except Exception as e:  # broken multipolygons are skipped and counted
            print(f"skip area {a.orig_id()}: {e}", file=sys.stderr)


def split_by_category(items):
    """Q2: union per category, overlap goes to the strictest category. Returns {cat: geom_ea}."""
    covered, out = None, {}
    for cat in CATEGORIES:
        geoms = [g for c, g in items if c == cat]
        if not geoms:
            continue
        u = unary_union(geoms)
        if covered is not None:
            u = u.difference(covered)
        out[cat] = u
        covered = u if covered is None else unary_union([covered, u])
    return out, covered


def unit_stats(unit_ea, items_ea, records):
    """Stats for one unit (country or subdivision). items_ea: [(cat, geom_ea)] already valid."""
    clipped = []
    ids = []
    prepared = shapely.prepared.prep(unit_ea)
    for (cat, g), rec in zip(items_ea, records):
        if prepared.intersects(g):
            clipped.append((cat, g.intersection(unit_ea)))
            ids.append(rec)
    by_cat, total = split_by_category(clipped)
    land = km2(unit_ea)  # TODO(G: coastal countries): clip to OSM land polygons; landlocked = whole area
    prot = km2(total) if total is not None else 0.0
    largest = sorted(ids, key=lambda r: r["area_km2"], reverse=True)[:10]
    return {
        "land_area_km2": round(land, 3),
        "protected_area_km2": round(prot, 3),
        "protected_ratio": round(prot / land, 6) if land else 0.0,
        "area_count": len(ids),
        "by_category_km2": {c: round(km2(g), 3) for c, g in by_cat.items()},
        "largest": [{"osm_id": r["osm_id"], "name": r.get("name"), "category": r["category"], "area_km2": r["area_km2"]} for r in largest],
    }


def write_routes(out, iso, prefix, routes, lines):
    """<iso>-<prefix>-ways.geojsonseq and <iso>-<prefix>-rels.json: each member way once with the relations it belongs
    to and their direction on it (way_directions); route_segments.py builds the drawn lines after all regions are read
    (ways on a border are in two extracts). Super-routes (relations of relations) have no ways of their own and are
    skipped; their child routes are kept. routes: {id: (props, way ids)}, lines: {way id: LineString}."""
    way_routes, by_net = {}, {}
    for rid, (props, way_ids) in routes.items():
        present = [w for w in dict.fromkeys(way_ids) if w in lines]
        for w, d in zip(present, way_directions(present, lines)):
            way_routes.setdefault(w, {})[props["osm_id"]] = d
        if present:
            net = props.get("network", "none")
            by_net[net] = by_net.get(net, 0) + 1
    rels = {p["osm_id"]: p for p, way_ids in routes.values() if any(w in way_routes for w in way_ids)}
    with open(out / f"{iso}-{prefix}-ways.geojsonseq", "w", encoding="utf-8") as f:
        for w in sorted(way_routes):
            props = {"way": w, "routes": dict(sorted(way_routes[w].items()))}
            f.write(json.dumps({"type": "Feature", "properties": props, "geometry": shapely.geometry.mapping(lines[w])}) + "\n")
    with open(out / f"{iso}-{prefix}-rels.json", "w", encoding="utf-8") as f:
        json.dump(dict(sorted(rels.items())), f, ensure_ascii=False)
    print(f"{iso} {prefix}: {len(rels)} routes with ways ({len(routes) - len(rels)} without), {len(way_routes)} member ways, "
          f"by network {by_net}", file=sys.stderr)
    assert rels or not routes, f"{prefix} relations found but no route geometry built"


def write_lanes(out, iso, lanes, lines):
    """<iso>-bike-lanes.geojsonseq: one feature per way and side, so the app offsets each to its side. lanes: {way id:
    {side: kind}}, lines: {way id: LineString}. osm_id (way and side) is only the merge key, not written to the tiles."""
    kinds = {}
    with open(out / f"{iso}-bike-lanes.geojsonseq", "w", encoding="utf-8") as f:
        for w in sorted(lanes.keys() & lines.keys()):
            geom = shapely.geometry.mapping(lines[w])
            for side, kind in lanes[w].items():
                kinds[kind] = kinds.get(kind, 0) + 1
                f.write(json.dumps({"type": "Feature", "properties": {"side": side, "kind": kind, "osm_id": f"w{w}-{side}"},
                                    "geometry": geom}) + "\n")
    print(f"{iso} bike lanes: {len(lanes)} ways, sides by kind {kinds}", file=sys.stderr)
    assert kinds or not lanes, "bike lanes found but no geometry built"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pbf", required=True)
    ap.add_argument("--iso", required=True)
    ap.add_argument("--subdivision-admin-level", type=int)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)

    filtered = out / f"{args.iso}-filtered.osm.pbf"
    routes, lanes = prefilter(args.pbf, filtered)
    h = Collector(args.iso, frozenset(w for rs in routes.values() for _, ways in rs.values() for w in ways) | lanes.keys())
    h.apply_file(str(filtered), locations=True, idx="flex_mem")
    filtered.unlink()
    if h.country is None:
        sys.exit(f"no admin_level=2 boundary with ISO3166-1={args.iso}")
    print(f"{args.iso}: {len(h.areas)} protected areas, {len(h.admin)} admin units with ISO3166-2, "
          f"{len(routes['route'])} hiking/foot and {len(routes['cycling'])} bicycle/mtb route relations", file=sys.stderr)

    # Features for tippecanoe (WGS84, one per OSM object, Map layers section 6); cover_box for park packs, not in the stats
    with open(out / f"{args.iso}-features.geojsonseq", "w", encoding="utf-8") as f:
        for _, _, props, g in h.areas:
            f.write(json.dumps({"type": "Feature", "properties": {**props, "cover_box": cover_box(g)}, "geometry": shapely.geometry.mapping(g)}, ensure_ascii=False) + "\n")

    for prefix, rs in routes.items():
        write_routes(out, args.iso, prefix, rs, h.ways)
    write_lanes(out, args.iso, lanes, h.ways)

    country_ea = shapely.make_valid(ea(h.country))
    items_ea, records = [], []
    for osm_id, cat, props, g in h.areas:
        gea = shapely.make_valid(ea(g))
        items_ea.append((cat, gea))
        records.append({**props, "area_km2": round(km2(gea), 3)})

    # Subdivisions (Q5): first-level ISO 3166-2 units
    levels = sorted({lvl for lvl, *_ in h.admin})
    level = args.subdivision_admin_level or (levels[0] if levels else None)
    subs = [(code, name, g) for lvl, code, name, g in h.admin if lvl == level]
    print(f"{args.iso}: subdivision admin_level={level}, {len(subs)} units: {sorted(c for c, _, _ in subs)}", file=sys.stderr)

    stats = {"iso": args.iso, "land_clip": False, **unit_stats(country_ea, items_ea, records), "subdivisions": []}
    for code, name, g in sorted(subs):
        s = unit_stats(shapely.make_valid(ea(g)), items_ea, records)
        stats["subdivisions"].append({"iso3166_2": code, "name": name, **s})

    # Checks (data-pipeline agent rule: small sanity check in every script)
    assert stats["area_count"] > 0, "no protected areas"
    assert 0 < stats["protected_ratio"] < 1, f"ratio out of range: {stats['protected_ratio']}"
    assert abs(sum(stats["by_category_km2"].values()) - stats["protected_area_km2"]) < 0.01 * max(stats["protected_area_km2"], 1), "category sum != total"
    for s in stats["subdivisions"]:
        assert 0 <= s["protected_ratio"] <= 1.0001, f"{s['iso3166_2']} ratio {s['protected_ratio']}"
    with open(out / f"{args.iso}-stats.json", "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=1)

    # Regions file input (vault "Offline packs"): same country and subdivisions as the stats; publish.py adds the bytes
    units = [(args.iso, h.country_name, None, h.country)] + [(code, name, args.iso, g) for code, name, g in sorted(subs)]
    regions = [{"code": code, "name": name, "parent": parent, "bbox": bbox(g), "cover": cover(g)}
               for code, name, parent, g in units]
    assert all(r["cover"] for r in regions), "empty tile cover"
    with open(out / f"{args.iso}-regions.json", "w", encoding="utf-8") as f:
        json.dump(regions, f, ensure_ascii=False)
    print(f"{args.iso}: {len(regions)} regions, country cover {len(cover_tiles(regions[0]['cover']))} z10 tiles", file=sys.stderr)
    print(json.dumps({k: stats[k] for k in ("protected_area_km2", "land_area_km2", "protected_ratio", "area_count")}), file=sys.stderr)
    if sys.platform != "win32":  # peak memory for the runner limits (G5); ru_maxrss is KiB on Linux
        import resource
        print(f"{args.iso}: peak memory {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:,.0f} MiB", file=sys.stderr)


if __name__ == "__main__":
    main()
