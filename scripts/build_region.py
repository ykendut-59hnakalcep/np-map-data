"""Build protected-area features, hiking routes and statistics for one country from an OSM extract.

Rules: vault decisions "2026-12-08 Protected areas and statistics definitions" (Q1-Q9),
"2026-12-09 Hiking routes in the weekly data build" (Q10, G21) and "Map layers" section 6 (property contract).

Outputs (in --out):
  <iso>-features.geojsonseq   one feature per protected area (OSM object), input for tippecanoe
  <iso>-routes.geojsonseq     one line feature per route=hiking|foot relation, input for tippecanoe
  <iso>-stats.json            country + subdivision statistics (continent added by merge step)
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
from pyproj import Geod, Transformer

CATEGORIES = ["Ia", "Ib", "II", "III", "IV", "V", "VI", "non_iucn"]  # strictest first (Q2)
CLASS_MAP = {"1": "Ia", "1a": "Ia", "1b": "Ib", "2": "II", "3": "III", "4": "IV", "5": "V", "6": "VI",
             "7": "non_iucn", "97": "non_iucn", "98": "non_iucn", "99": "non_iucn"}
NAME_LANGS = ["en", "hu", "de", "sk", "cs", "pl"]
# Equal-area projection for all areas (World Cylindrical Equal Area, EPSG:6933).
TO_EA = Transformer.from_crs("EPSG:4326", "EPSG:6933", always_xy=True)
ROUTE_TYPES = {"hiking", "foot"}             # Q10
NETWORKS = {"iwn", "nwn", "rwn", "lwn"}      # Q10; other values are dropped
OSMC_COLORS = {"red", "blue", "green", "yellow", "black", "white", "orange", "purple", "brown", "gray"}  # G21
LOCAL_MINZOOM = 10                           # lwn and routes without a known network start at z10


def osmc_color(symbol):
    """Waycolor (first part) of osmc:symbol, normalised to OSMC_COLORS, else None."""
    c = (symbol or "").split(":", 1)[0].strip().lower()
    c = {"grey": "gray"}.get(c, c)
    return c if c in OSMC_COLORS else None


def distance_km(value):
    """OSM distance tag (default unit km; 'm' and 'mi' accepted, decimal comma allowed) -> km, else None."""
    m = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*(km|m|mi)?\s*", value or "")
    if not m:
        return None
    v = float(m.group(1).replace(",", "."))
    return round(v / 1000 if m.group(2) == "m" else v * 1.609344 if m.group(2) == "mi" else v, 2)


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
    if t.get("ref"):
        props["ref"] = t.get("ref")
    if t.get("network") in NETWORKS:
        props["network"] = t.get("network")
    c = osmc_color(t.get("osmc:symbol"))
    if c:
        props["osmc_color"] = c
    d = distance_km(t.get("distance"))
    if d is not None:
        props["distance"] = d
    return props


def wanted(o):
    """Objects the pipeline reads: protected areas, admin boundaries (country + ISO 3166-2 units), hiking/foot routes."""
    t = o.tags
    if t.get("boundary") in ("protected_area", "national_park") or t.get("leisure") == "nature_reserve":
        return category(t) is not None
    if o.type_str() != "r":
        return False
    if t.get("boundary") == "administrative":
        return t.get("admin_level") == "2" or "ISO3166-2" in t
    return t.get("type") == "route" and t.get("route") in ROUTE_TYPES


def prefilter(pbf, out_pbf):
    """Copies the wanted objects plus the ways/nodes they reference into out_pbf (keeps the node index small for
    large countries) and returns the route relations {id: (props, [way ids in member order])}."""
    routes = {}
    with osmium.BackReferenceWriter(str(out_pbf), ref_src=str(pbf), overwrite=True) as w:
        for o in osmium.FileProcessor(str(pbf), osmium.osm.WAY | osmium.osm.RELATION) \
                .with_filter(osmium.filter.KeyFilter("boundary", "leisure", "route")):
            if wanted(o):
                w.add(o)
                if o.tags.get("type") == "route":
                    routes[o.id] = (route_props(o.id, o.tags), [m.ref for m in o.members if m.type == "w"])
    return routes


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
    def __init__(self, iso, route_ways=frozenset()):
        super().__init__()
        self.iso = iso
        self.wkb = osmium.geom.WKBFactory()
        self.areas = []        # (osm_id, category, props, geom)
        self.country = None
        self.admin = []        # (admin_level, iso3166_2, name, geom)
        self.route_ways = route_ways
        self.ways = {}         # way id -> LineString, only member ways of routes

    def way(self, w):
        if w.id in self.route_ways:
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pbf", required=True)
    ap.add_argument("--iso", required=True)
    ap.add_argument("--subdivision-admin-level", type=int)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)

    filtered = out / f"{args.iso}-filtered.osm.pbf"
    routes = prefilter(args.pbf, filtered)
    h = Collector(args.iso, frozenset(w for _, ways in routes.values() for w in ways))
    h.apply_file(str(filtered), locations=True, idx="flex_mem")
    filtered.unlink()
    if h.country is None:
        sys.exit(f"no admin_level=2 boundary with ISO3166-1={args.iso}")
    print(f"{args.iso}: {len(h.areas)} protected areas, {len(h.admin)} admin units with ISO3166-2, "
          f"{len(routes)} route relations", file=sys.stderr)

    # Features for tippecanoe (WGS84, one per OSM object, Map layers section 6)
    with open(out / f"{args.iso}-features.geojsonseq", "w", encoding="utf-8") as f:
        for _, _, props, g in h.areas:
            f.write(json.dumps({"type": "Feature", "properties": props, "geometry": shapely.geometry.mapping(g)}, ensure_ascii=False) + "\n")

    # Routes: one feature per relation (ways shared by several routes are repeated; offsets are drawn by the app).
    # Super-routes (relations of relations) have no ways of their own and are skipped; their child routes are kept.
    geod, by_net, km_total, written = Geod(ellps="WGS84"), {}, 0.0, 0
    with open(out / f"{args.iso}-routes.geojsonseq", "w", encoding="utf-8") as f:
        for rid, (props, way_ids) in sorted(routes.items()):
            parts = [h.ways[w] for w in dict.fromkeys(way_ids) if w in h.ways]
            if not parts:
                continue
            g = shapely.line_merge(shapely.MultiLineString(parts))
            feat = {"type": "Feature", "properties": props, "geometry": shapely.geometry.mapping(g)}
            if props.get("network") not in ("iwn", "nwn", "rwn"):
                feat["tippecanoe"] = {"minzoom": LOCAL_MINZOOM}
            f.write(json.dumps(feat, ensure_ascii=False) + "\n")
            written += 1
            net = props.get("network", "none")
            by_net[net] = by_net.get(net, 0) + 1
            km_total += geod.geometry_length(g) / 1000
    print(f"{args.iso}: {written} route features ({len(routes) - written} without ways), by network {by_net}, "
          f"{km_total:,.0f} km of line (shared ways counted per route)", file=sys.stderr)
    assert written > 0 or not routes, "route relations found but no route geometry built"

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
    print(json.dumps({k: stats[k] for k in ("protected_area_km2", "land_area_km2", "protected_ratio", "area_count")}), file=sys.stderr)
    if sys.platform != "win32":  # peak memory for the runner limits (G5); ru_maxrss is KiB on Linux
        import resource
        print(f"{args.iso}: peak memory {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:,.0f} MiB", file=sys.stderr)


if __name__ == "__main__":
    main()
