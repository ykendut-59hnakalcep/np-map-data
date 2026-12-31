"""Build protected-area features, hiking and cycling routes, bike lanes and statistics for one country from an OSM extract.

Rules: vault decisions "2026-12-08 Protected areas and statistics definitions" (Q1-Q9),
"2026-12-09 Hiking routes in the weekly data build" (Q10, G21), "2026-12-11 Cycling routes in the data build"
and "Map layers" section 6 (property contract).

Outputs (in --out):
  <iso>-features.geojsonseq   one feature per protected area (OSM object), input for tippecanoe; cover_box (regions.py)
                              is the z10 tile rectangle a park pack downloads; area_km2, website and wikipedia are for the
                              park card (vault decision "2026-12-29 Park size and links in the tiles"); countries = <iso> when
                              the country's area_count counts the area (merge_features.py joins the codes of all regions)
  <iso>-route-ways.geojsonseq one line feature per member way of a route=hiking|foot relation:
                              {way, routes: {osm_id: 1 along the way / -1 against / 0 unknown}};
                              scripts/route_segments.py turns all regions' ways into the tippecanoe input
  <iso>-route-rels.json       {osm_id: properties} of those relations
  <iso>-cycling-ways.geojsonseq, <iso>-cycling-rels.json
                              the same for route=bicycle|mtb relations (not state=proposed); input of
                              route_segments.py ... cycling
  <iso>-bike-lanes.geojsonseq one line feature per road way and side with a bike lane or track: {side, kind, osm_id}
                              (bike_lanes); merged over borders by merge_features.py
  <iso>-stats.json            country + subdivision statistics (continent added by merge step); areas in km2 are land
                              only: the sea inside the boundaries is cut off along natural=coastline (sea_polygons)
  <iso>-regions.json          [{code, name, parent, bbox, cover}] of the same country and subdivisions (regions.py);
                              publish.py adds the bytes per PMTiles file and writes regions-<build>.json
  <iso>-search.jsonl          offline search input (vault "70 - Design/71 - Search" §3.1), one row per object whose point
                              lies in the country: {osm, kind, name: {name, name:xx}, alt: [indexed-only names], lon, lat,
                              bbox: [w, s, e, n] or null, sub: ISO 3166-2 or null, extra: {pop, ele, wd, cat, cover, km2,
                              area_km2, website, wikipedia, ref, net, km, len}}. Every hiking route with ways has a row (unnamed too: superroute
                              children); scripts/search_index.py merges the regions and writes the SQLite files
  <iso>-search-supers.json    {osm_id: {name, alt, ref, net, wd, children: [osm_id]}} of hiking superroutes, route_master
                              relations and hiking routes made of relations only (resolved by search_index.py)
"""
import argparse, json, math, re, sys
from collections import Counter
from pathlib import Path

import numpy as np
import osmium
import shapely
import shapely.geometry
import shapely.errors
import shapely.prepared
from shapely import wkb
from shapely.ops import unary_union
from pyproj import Geod, Transformer

from regions import bbox, bounds, cover, cover_box, cover_tiles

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
# Offline search (vault "70 - Design/71 - Search" §3.4, kind codes are the contract with the app): (key, value, kind,
# shapes: "n" node, "a" area). First match wins, so the specific tags come before tourism=attraction. Settlements, peaks,
# springs, caves, waterfalls and stations are read as nodes only; lakes as areas only. No accommodation (S1).
SEARCH_TAGS = [("place", v, k, "n") for v, k in (("city", 1), ("town", 2), ("village", 3), ("hamlet", 4), ("suburb", 5))] + [
    ("natural", "peak", 30, "n"), ("natural", "volcano", 31, "n"), ("natural", "saddle", 32, "n"),
    ("tourism", "alpine_hut", 40, "na"), ("tourism", "wilderness_hut", 41, "na"), ("amenity", "shelter", 42, "na"),
    ("tourism", "viewpoint", 43, "na"), ("man_made", "tower", 44, "na"), ("tourism", "camp_site", 45, "na"),
    ("tourism", "caravan_site", 46, "na"), ("tourism", "picnic_site", 47, "na"), ("tourism", "information", 48, "na"),
    ("natural", "spring", 50, "n"), ("natural", "cave_entrance", 51, "n"), ("waterway", "waterfall", 52, "n"),
    ("natural", "water", 53, "a"), ("natural", "water", 54, "a"),
    ("historic", "castle", 64, "na"), ("historic", "ruins", 65, "na"), ("historic", "archaeological_site", 66, "na"),
    ("historic", "monument", 67, "na"), ("historic", "fort", 68, "na"), ("historic", "city_gate", 69, "na"),
    ("historic", "manor", 70, "na"), ("tourism", "museum", 61, "na"), ("tourism", "zoo", 62, "na"),
    ("tourism", "theme_park", 63, "na"), ("railway", "station", 80, "n"), ("railway", "halt", 81, "n"),
    ("aerialway", "station", 82, "na"), ("tourism", "attraction", 60, "na")]
SEARCH_WHEN = {42: lambda t: t.get("shelter_type") != "public_transport", 44: lambda t: t.get("tower:type") == "observation",
               48: lambda t: t.get("information") == "office", 53: lambda t: t.get("water") == "lake",
               54: lambda t: t.get("water") == "reservoir"}
SEARCH_KEYS = ("place", "natural", "tourism", "historic", "amenity", "man_made", "railway", "aerialway", "waterway",
               "route_master")  # route_master: type=route_master relations reach the superroute step
ROUTE_KIND = 20
PROTECTED_KIND = 10
GEOD = Geod(ellps="WGS84")
# Park card links: untrusted OSM text that the app opens in a browser. No user info ("https://known.org@other.org"),
# backslash, space, quote or angle bracket. OSM cuts values at 255 characters, so a value that long is a broken link.
WEBSITE_KEYS = ("website", "contact:website", "url")
WEBSITE = re.compile(r'https?://[\w-]+(?:\.[\w-]+)+(?::\d{1,5})?(?:[/?#][^\s\\"<>]*)?')
WIKIPEDIA = re.compile(r"([a-z]{2,3}(?:-[a-z]{2,10})*:[^\s:#<>\[\]{}|][^#<>\[\]{}|]*)(?:#.*)?")
MAX_LINK = 250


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


def website(t):
    """First valid http(s) address of website, contact:website, url (the first one of a ;-separated list), else None."""
    for key in WEBSITE_KEYS:
        v = re.split(r"\s*;\s*(?=https?://)", (t.get(key) or "").strip())[0]
        if len(v) <= MAX_LINK and v.isprintable() and WEBSITE.fullmatch(v):  # isprintable: no control or invisible characters
            return v
    return None


def wikipedia(t):
    """The wikipedia tag as "<lang>:<article>" without a #section, else None (full URLs, no language code)."""
    v = (t.get("wikipedia") or "").strip()
    m = WIKIPEDIA.fullmatch(v) if len(v) <= MAX_LINK and v.isprintable() else None
    return m.group(1).strip() if m else None


def two_digits(v):
    """v rounded to 2 significant digits (1342.8 -> 1300, 0.01234 -> 0.012)."""
    return float(f"{v:.2g}")


def search_names(t):
    """(shown, indexed): shown = name and name:xx as names(); indexed-only = alt_name (split at ;), official_name,
    short_name, loc_name (vault 71 - Search §3.1 Names)."""
    alt = (t.get("alt_name") or "").split(";") + [t.get(k) or "" for k in ("official_name", "short_name", "loc_name")]
    return names(t, {}), [v.strip() for v in alt if v.strip()]


def search_kind(t, shape):
    """Search kind code of a named object (SEARCH_TAGS), else None. shape: "n" node, "a" area."""
    if not t.get("name"):
        return None
    for key, value, kind, shapes in SEARCH_TAGS:
        if shape in shapes and t.get(key) == value and SEARCH_WHEN.get(kind, lambda _: True)(t):
            return kind
    return None


def number(value):
    """Leading number of a tag value ("1014", "1014 m", "1 234", "12,5"), else None."""
    m = re.match(r"\s*(-?\d+(?:[.,]\d+)?)", (value or "").replace(" ", ""))
    return float(m.group(1).replace(",", ".")) if m else None


def search_row(osm_id, kind, t, lon, lat, bbox=None, extra=None):
    """One <iso>-search.jsonl row; extra gets the importance inputs of the tags (population, ele, wikidata)."""
    shown, alt = search_names(t)
    x = dict(extra or {})
    pop = number(re.sub(r"[,.']", "", t.get("population") or "")) if kind <= 5 else None  # thousands separators
    if pop:
        x["pop"] = int(pop)
    ele = number(t.get("ele")) if 30 <= kind <= 48 else None
    if ele is not None:
        x["ele"] = round(ele)
    if t.get("wikidata"):
        x["wd"] = 1
    return {"osm": osm_id, "kind": kind, "name": shown, "alt": alt, "lon": round(lon, 7), "lat": round(lat, 7),
            "bbox": [round(v, 7) for v in bbox] if bbox else None, "extra": x}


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


def is_route(t):
    """Hiking/foot route, or a bicycle/mtb route that is signposted (state=proposed ones are not on the ground yet)."""
    return t.get("type") == "route" and (t.get("route") in ROUTE_TYPES
                                         or t.get("route") in CYCLE_TYPES and t.get("state") != "proposed")


# boundary=… of countries and units; "disputed": true in the config adds units with boundary=disputed. Only units: the country
# relation of PS holds just parts of the West Bank (2,570 km2 with Gaza), its units all of it, so their union is the country
BORDERS = ("administrative",)


def wanted(o, borders=BORDERS):
    """Ways and relations the pipeline reads: protected areas, admin boundaries (country + ISO 3166-2 units), routes
    (is_route), the coastline, named search areas (search_kind; search nodes are read in prefilter() itself)."""
    t = o.tags
    if (t.get("boundary") in ("protected_area", "national_park") or t.get("leisure") == "nature_reserve") \
            and category(t) is not None or search_kind(t, "a") is not None or t.get("natural") == "coastline":
        return True
    if o.type_str() != "r":
        return False
    if t.get("boundary") == "disputed" and "disputed" in borders:
        return "ISO3166-2" in t
    if t.get("boundary") == "administrative":
        return t.get("admin_level") == "2" or "ISO3166-2" in t or "ISO3166-1" in t   # territories (GL, NC …) are not always level 2
    return is_route(t)


def super_children(t, members):
    """Child relation ids of a hiking superroute (type=superroute, type=route_master with route_master=hiking/foot, or
    a hiking/foot route whose members are relations only), else None. members: [(type, ref)]."""
    kind = t.get("type")
    rels = [ref for typ, ref in members if typ == "r"]
    if not rels or not (kind == "superroute" and t.get("route", "hiking") in ROUTE_TYPES
                        or kind == "route_master" and t.get("route_master") in ROUTE_TYPES
                        or kind == "route" and t.get("route") in ROUTE_TYPES and all(typ == "r" for typ, _ in members)):
        return None
    return rels


def prefilter(pbf, out_pbf, borders=BORDERS):
    """Copies the wanted objects plus the ways/nodes they reference into out_pbf (keeps the node index small for
    large countries) and returns the route relations by output file prefix:
    {"route": hiking/foot, "cycling": bicycle/mtb}, each {id: (props, [way ids in member order])}, the bike lanes
    {way id: bike_lanes()} and the search objects found while reading: {"nodes": [search_row()] (nodes carry their own
    coordinates, so they are not copied), "routes": {hiking route id: (shown, alt, wikidata)}, "supers": {"r<id>":
    {name, alt, ref, net, wd, children}}} (superroutes are not wanted features: nothing new in out_pbf), "admin":
    {relation id: (admin_level, ISO code, name, [way ids])} of the boundaries read (lost_boundaries())."""
    routes, lanes, found = {"route": {}, "cycling": {}}, {}, {"nodes": [], "routes": {}, "supers": {}, "admin": {}}
    with osmium.BackReferenceWriter(str(out_pbf), ref_src=str(pbf), overwrite=True) as w:
        for o in osmium.FileProcessor(str(pbf), osmium.osm.NODE | osmium.osm.WAY | osmium.osm.RELATION) \
                .with_filter(osmium.filter.KeyFilter("boundary", "leisure", "route", *CYCLEWAY_KEYS, *SEARCH_KEYS)):
            t, typ = o.tags, o.type_str()
            members = [(m.type, m.ref) for m in o.members] if typ == "r" else []
            if typ == "n":
                kind = search_kind(t, "n")
                if kind is not None and o.location.valid():
                    found["nodes"].append(search_row(f"n{o.id}", kind, t, o.location.lon, o.location.lat))
                continue
            if typ == "r" and t.get("type") in ("route", "superroute", "route_master"):
                children = super_children(t, members)
                if children and (t.get("name") or t.get("ref")):
                    shown, alt = search_names(t)
                    found["supers"][f"r{o.id}"] = {"name": shown, "alt": alt, "ref": t.get("ref"),
                                                   "net": t.get("network") if t.get("network") in NETWORKS else None,
                                                   "wd": 1 if t.get("wikidata") else 0, "children": [f"r{c}" for c in children]}
            sides = bike_lanes(t) if typ == "w" else {}
            if sides:
                lanes[o.id] = sides
            if sides or wanted(o, borders):
                w.add(o)
                if typ == "r" and t.get("boundary") in borders:
                    code = (t.get("ISO3166-1") or t.get("ISO3166-1:alpha2") if t.get("admin_level") == "2" else t.get("ISO3166-2")) or ""
                    found["admin"][o.id] = (t.get("admin_level"), code, t.get("name", code), [ref for mt, ref in members if mt == "w"])
                if typ == "r" and is_route(t):  # not lane roads with type=route (ways) nor search areas
                    kind = "cycling" if t.get("route") in CYCLE_TYPES else "route"
                    routes[kind][o.id] = (route_props(o.id, t), [ref for mt, ref in members if mt == "w"])
                    if kind == "route":
                        found["routes"][o.id] = (*search_names(t), 1 if t.get("wikidata") else 0)
    return routes, lanes, found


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
    def __init__(self, iso, line_ways=frozenset(), admin_ways=frozenset(), admin_lines=False, borders=BORDERS):
        super().__init__()
        self.iso = iso
        self.wkb = osmium.geom.WKBFactory()
        self.areas = []        # (osm_id, category, props, geom)
        self.country = None
        self.admin = []        # (admin_level, iso3166_2, name, geom)
        self.line_ways = line_ways
        self.admin_ways = admin_ways
        self.borders = borders
        self.admin_ends = {}   # member way id of an admin boundary -> its two end points (lon, lat)
        self.keep_admin_lines = admin_lines
        self.admin_lines = {}  # the same ways -> LineString, only when their gaps are to be closed (close_borders())
        self.admin_read = set()   # relation ids of the admin boundaries osmium built an area from
        self.ways = {}         # way id -> LineString, only member ways of routes and roads with bike lanes
        self.search = []       # search_row() of named search areas (castle, lake, museum …): point + bbox
        self.coast = []        # natural=coastline ways (LineString)
        self.area_names = {}   # protected area osm_id -> search_names() (the search rows are built in main())

    def way(self, w):
        coast = w.tags.get("natural") == "coastline"
        if w.id in self.admin_ways and len(w.nodes) and w.nodes[0].location.valid() and w.nodes[-1].location.valid():
            self.admin_ends[w.id] = [(n.lon, n.lat) for n in (w.nodes[0], w.nodes[-1])]
            if self.keep_admin_lines and len(w.nodes) > 1:
                self.admin_lines[w.id] = shapely.LineString([(n.lon, n.lat) for n in w.nodes if n.location.valid()])
        if coast or w.id in self.line_ways:
            coords = [(n.lon, n.lat) for n in w.nodes if n.location.valid()]
            if len(coords) >= 2:
                line = shapely.LineString(coords)
                if w.id in self.line_ways:
                    self.ways[w.id] = line
                if coast:
                    self.coast.append(line)

    def area(self, a):
        t = a.tags
        try:
            g, protected = None, False
            boundary = t.get("boundary")
            if boundary in ("protected_area", "national_park") or t.get("leisure") == "nature_reserve":
                cat = category(t)
                if cat:
                    g = g or wkb.loads(self.wkb.create_multipolygon(a), hex=True)
                    osm_id = ("w" if a.from_way() else "r") + str(a.orig_id())
                    props = names(t, {"category": cat, "osm_id": osm_id})
                    props.update({k: v for k, v in (("website", website(t)), ("wikipedia", wikipedia(t))) if v})
                    self.areas.append((osm_id, cat, props, g))
                    self.area_names[osm_id] = (search_names(t), 1 if t.get("wikidata") else 0)
                    protected = True
            if boundary in self.borders and not a.from_way():
                level = t.get("admin_level")
                if boundary == "administrative" and (level == "2" or self.country is None) and self.iso in (t.get("ISO3166-1"), t.get("ISO3166-1:alpha2")):
                    self.country = wkb.loads(self.wkb.create_multipolygon(a), hex=True)
                    self.country_name = t.get("name", self.iso)
                    self.admin_read.add(a.orig_id())
                code = t.get("ISO3166-2", "")
                if level and level.isdigit() and int(level) > 2 and re.fullmatch(self.iso + r"-[A-Z0-9]{1,3}", code):
                    g = g or wkb.loads(self.wkb.create_multipolygon(a), hex=True)
                    self.admin.append((int(level), code, t.get("name", code), g))
                    self.admin_read.add(a.orig_id())
            kind = search_kind(t, "a") if not protected else None  # a protected area is found as one (kind 10)
            if kind is not None:  # last: a broken geometry here skips only the search row
                g = g or wkb.loads(self.wkb.create_multipolygon(a), hex=True)
                p = None if g.is_empty else g.representative_point()
                if p is not None:
                    self.search.append(search_row(("w" if a.from_way() else "r") + str(a.orig_id()), kind, t, p.x, p.y, bounds(g)))
        except Exception as e:  # broken multipolygons are skipped and counted
            print(f"skip area {a.orig_id()}: {e}", file=sys.stderr)


def lost_boundaries(iso, admin, h):
    """[(ISO code, text with the reason)] of iso's own admin boundaries (prefilter() found["admin"]) that gave no area.
    osmium says nothing at all when a member way is missing, and only "invalid area" when the ring is broken."""
    out = []
    for rid, (level, code, name, ways) in sorted(admin.items()):
        if rid in h.admin_read or not (code == iso and level == "2" or code.startswith(iso + "-")):
            continue
        gone = [w for w in ways if w not in h.admin_ends]
        ends = Counter(p for w in ways if w in h.admin_ends for p in h.admin_ends[w])
        open_ = sorted(p for p, n in ends.items() if n % 2)
        why = (f"{len(gone)} of {len(ways)} member ways are not in the extract (first: {', '.join(f'w{w}' for w in gone[:5])})" if gone
               else "the border does not close at " + "; ".join(f"{lat:.5f},{lon:.5f}" for lon, lat in open_[:5]) if open_
               else "the border crosses or overlaps itself, or its tags are not usable")
        out.append((code, f"boundary not read: {code} {name} (r{rid}, admin_level {level}): {why}"))
    return out


def close_border(lines, max_km):
    """(area, [km of each gap]) of a border whose member ways are partly missing: the open ends are joined by straight lines,
    the nearest two first. None when a gap is longer than max_km or nothing closes. lines: LineStrings (lon, lat)."""
    ends = Counter(p for line in lines for p in (line.coords[0], line.coords[-1]))
    open_ = sorted(p for p, n in ends.items() if n % 2)
    gaps, bridges, used = [], [], set()
    for m, a, b in sorted((GEOD.inv(*a, *b)[2], a, b) for i, a in enumerate(open_) for b in open_[i + 1:] if abs(a[0] - b[0]) < 180):
        if a in used or b in used:
            continue
        if m > max_km * 1000:
            return None
        used |= {a, b}
        gaps.append(m / 1000)
        bridges.append(shapely.LineString([a, b]))
    area = shapely.build_area(shapely.union_all([*lines, *bridges])) if lines and len(used) == len(open_) else None
    return None if area is None or area.is_empty else (area, gaps)


# a square with one side missing (111 km), its enclave stays a hole
_l = [shapely.LineString([(0, 0), (1, 0), (1, 1)]), shapely.LineString([(1, 1), (0, 1)]), shapely.box(0.4, 0.4, 0.6, 0.6).exterior]
_g, _km = close_border([shapely.LineString(x.coords) for x in _l], 120)
assert abs(_g.area - 0.96) < 1e-9 and [round(k) for k in _km] == [111] and close_border(_l[:2], 100) is None


def close_borders(iso, admin, h, max_km):
    """Trials: reads iso's admin boundaries that gave no area (lost_boundaries()) with straight lines over the gaps."""
    for rid, (level, code, name, ways) in sorted(admin.items()):
        country = code == iso and level == "2"
        unit = level and level.isdigit() and int(level) > 2 and re.fullmatch(iso + r"-[A-Z0-9]{1,3}", code)
        if rid in h.admin_read or not (country or unit):
            continue
        closed = close_border([h.admin_lines[w] for w in dict.fromkeys(ways) if w in h.admin_lines], max_km)
        if closed is None:
            continue
        g, gaps = closed
        if country:
            h.country, h.country_name = g, name
        else:
            h.admin.append((int(level), code, name, g))
        h.admin_read.add(rid)
        print(f"::warning::{iso}: border of {code} {name} (r{rid}) closed with straight lines: {len(gaps)} gaps, {sum(gaps):,.0f} km, "
              f"the longest {max(gaps, default=0):,.0f} km", file=sys.stderr)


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


def sea_polygons(country, coast):
    """Parts of the country polygon (a projection in metres) on the water side of the coastline lines: the faces of the
    country boundary noded with the coastline; a face is sea when more probe points 1 cm right of a coastline segment
    (OSM: land on the left) than left of one fall in it. Returns (sea polygons, number of faces with probes of both sides:
    broken or unclosed coastline)."""
    if not len(coast):
        return np.empty(0, dtype=object), 0
    shapely.prepare(country)
    crossing = ~shapely.contains_properly(country, coast)
    # Ways that leave the country stay whole: cut at the border, rounding can end them a hair before it, and land and sea
    # become one face (SE). The faces they make outside the country are dropped.
    near = coast[shapely.intersects(country, coast)]
    edges = shapely.union_all(np.concatenate([[shapely.boundary(country)], near]))  # noded linework
    faces = shapely.get_parts(shapely.polygonize(shapely.get_parts(edges)))
    faces = faces[shapely.contains(country, shapely.point_on_surface(faces))]
    # one probe pair per coastline segment, at the middle of its part inside the country
    xy, line = shapely.get_coordinates(coast, return_index=True)
    same = line[1:] == line[:-1]
    a, b, line = xy[:-1][same], xy[1:][same], line[:-1][same]
    d = b - a
    length = np.hypot(d[:, 0], d[:, 1])
    a, b, d, line, length = a[length > 0], b[length > 0], d[length > 0], line[length > 0], length[length > 0]
    left = np.column_stack([-d[:, 1], d[:, 0]]) / length[:, None] * 0.01  # 1 cm to the land side
    whole = ~crossing[line]
    test = np.flatnonzero(~whole)  # segments of the ways above only: one geometry per segment costs memory
    segs = shapely.linestrings(np.stack([a[test], b[test]], axis=1))
    whole[test] = shapely.contains_properly(country, segs)
    touch = ~whole[test] & shapely.intersects(country, segs)
    cut, segs = test[touch], segs[touch]  # crossing the border: few, so intersect those only
    parts, of = shapely.get_parts(shapely.intersection(segs, country), return_index=True)
    line_part = (shapely.get_type_id(parts) == 1) & (shapely.length(parts) > 0.1)
    mid = np.concatenate([(a[whole] + b[whole]) / 2,
                          shapely.get_coordinates(shapely.line_interpolate_point(parts[line_part], 0.5, normalized=True))])
    left = np.concatenate([left[whole], left[cut[of[line_part]]]])
    shapely.prepare(faces)

    def count(points):
        """Points per face. The faces are the query (prepared, so indexed): asking per point reads every vertex of a face.
        In blocks: ten million point geometries at once would not fit a runner."""
        n = np.zeros(len(faces), dtype=np.int64)
        for i in range(0, len(points), 1_000_000):
            tree = shapely.STRtree(shapely.points(points[i:i + 1_000_000]))
            n += np.bincount(tree.query(faces, predicate="contains")[0], minlength=len(faces))
        return n

    land, water = count(mid + left), count(mid - left)
    return faces[water > land], int(((water > 0) & (land > 0)).sum())


# 10 x 10 box cut by a coastline from (12, 4) to (4, 12) going north-west (both segment middles lie on the border):
# land (left) south-west, sea the north-east triangle (6, 10)-(10, 10)-(10, 6)
_s, _m = sea_polygons(shapely.box(0, 0, 10, 10), np.array([shapely.LineString([(12, 4), (8, 8), (4, 12)])]))
assert len(_s) == 1 and _m == 0 and abs(shapely.area(_s[0]) - 8) < 1e-9 and shapely.contains_xy(_s[0], 9, 9)
# the same cut with slanted borders, where the crossing points are not exact numbers
for _i in range(1, 90):
    _t = np.array([[np.cos(_i), -np.sin(_i)], [np.sin(_i), np.cos(_i)]]) * 1e5
    _s, _m = sea_polygons(shapely.transform(shapely.box(0, 0, 10, 10), lambda c: c @ _t.T),
                          np.array([shapely.LineString(np.array([(12, 4), (8, 8), (4, 12)]) @ _t.T)]))
    assert len(_s) == 1 and _m == 0 and abs(shapely.area(_s[0]) / 1e10 - 8) < 1e-6, _i
# island (counter-clockwise ring: land inside), so the rest of the box is sea
_s, _m = sea_polygons(shapely.box(0, 0, 10, 10), np.array([shapely.LineString([(3, 3), (6, 3), (6, 6), (3, 6), (3, 3)])]))
assert len(_s) == 1 and _m == 0 and abs(shapely.area(_s[0]) - 91) < 1e-9
# clockwise ring: water inside (a sea inlet closed as a ring)
_s, _m = sea_polygons(shapely.box(0, 0, 10, 10), np.array([shapely.LineString([(3, 3), (3, 6), (6, 6), (6, 3), (3, 3)])]))
assert len(_s) == 1 and abs(shapely.area(_s[0]) - 9) < 1e-9
assert len(sea_polygons(shapely.box(0, 0, 10, 10), np.empty(0, dtype=object))[0]) == 0


def loose_ends(country, coast):
    """Points inside the country where an odd number of coastline ways end: the gaps of a broken coastline."""
    ends = np.concatenate([shapely.get_coordinates(shapely.get_point(coast, i)) for i in (0, -1)])
    xy, n = np.unique(ends, axis=0, return_counts=True)
    xy = xy[n % 2 == 1]
    return xy[shapely.contains_xy(country, xy)]


# two joined ways that enter the box and stop inside it: one loose end; the same coast continued out of the box: none
_c = [shapely.LineString([(12, 4), (8, 8)]), shapely.LineString([(8, 8), (6, 8)])]
assert loose_ends(shapely.box(0, 0, 10, 10), np.array(_c)).tolist() == [[6, 8]]
assert not len(loose_ends(shapely.box(0, 0, 10, 10), np.array(_c + [shapely.LineString([(6, 8), (6, 12)])])))


def pick_units(admin, levels):
    """[(code, name, geom)] of the admin_levels in this order; a unit with the code of an earlier level or inside one of its
    units is left out (PT 4,6: the Azores and Madeira, then the districts of the mainland)."""
    units = []
    for level in levels:
        before, codes = [shapely.make_valid(g) for *_, g in units], {code for code, *_ in units}
        units += [(code, name, g) for lvl, code, name, g in admin if lvl == level
                  and code not in codes and not any(b.contains(shapely.make_valid(g).representative_point()) for b in before)]
    return units


_a = [(6, "A1", "", shapely.box(0, 0, 1, 1)), (4, "A", "", shapely.box(0, 0, 2, 2)), (6, "B", "", shapely.box(5, 0, 6, 1)),
      (6, "A", "", shapely.box(8, 0, 9, 1))]
assert [c for c, *_ in pick_units(_a, [4, 6])] == ["A", "B"] and [c for c, *_ in pick_units(_a, [6])] == ["A1", "B", "A"]


def polygons_only(geom):
    """A repaired area (make_valid) can also hold lines or points: without area, and GEOS cannot cut or join such a mix."""
    if geom.geom_type != "GeometryCollection":
        return geom
    return shapely.union_all([p for p in shapely.get_parts(geom) if p.area > 0])


def unit_stats(unit_ea, sea_ea, items_ea, records):
    """Stats for one unit (country or subdivision). items_ea: [(cat, geom_ea)] already valid. All km2 but those of the
    largest list are land (Q3): the unit without sea_ea. Areas at sea still count in area_count and the largest list."""
    land_ea = unit_ea.difference(sea_ea)
    shapely.prepare(land_ea)
    land_parts = shapely.get_parts(land_ea)
    parts_tree = shapely.STRtree(land_parts)
    clipped = []
    ids = []
    prepared = shapely.prepared.prep(unit_ea)
    for (cat, g), rec in zip(items_ea, records):
        if prepared.intersects(g):
            # cutting with land_ea reads the whole coastline each time: not needed for an area inside it, and the others need
            # only the mainland or islands they touch (whole polygons: a cut-out piece of them could be wrong)
            g = polygons_only(g)
            if not land_ea.contains_properly(g):
                touched = land_parts[np.sort(parts_tree.query(g, predicate="intersects"))]
                g = polygons_only(g.intersection(shapely.multipolygons(touched))) if len(touched) else shapely.Polygon()
            clipped.append((cat, g))
            ids.append(rec)
    by_cat, total = split_by_category(clipped)
    land = km2(land_ea)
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
    assert rels or len(routes) < 3, f"{prefix} relations found but no route geometry built"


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


def write_search(out, iso, found, h, hiking, km2s, subs):
    """<iso>-search.jsonl and <iso>-search-supers.json (vault "70 - Design/71 - Search" §3.1). Rows: search nodes and
    areas, named protected areas (kind 10, km2s = their area in records order) and every hiking route with ways
    (kind 20, point = middle of its longest joined part). The country test runs here, after the whole file is read:
    pyosmium delivers the country and subdivision polygons as areas, after the nodes. Points outside the country are
    dropped (each object lands in one country file); sub = the first subdivision (sorted by code) the point touches."""
    rows = found["nodes"] + h.search
    for (osm_id, cat, props, g), km2 in zip(h.areas, km2s):
        if props.get("name"):
            (shown, alt), wd = h.area_names[osm_id]
            try:
                p = g.representative_point()
            except shapely.errors.GEOSException:  # invalid polygon (stats use make_valid too)
                p = shapely.make_valid(g).representative_point()
            rows.append(search_row(osm_id, PROTECTED_KIND, {}, p.x, p.y, bounds(g),
                                   {"cat": cat, "cover": cover_box(g), "km2": km2, **({"wd": 1} if wd else {}),
                                    **{k: props[k] for k in ("area_km2", "website", "wikipedia") if k in props}}))
            rows[-1].update(name=shown, alt=alt)
    for rid, (props, way_ids) in hiking.items():
        lines = [h.ways[w] for w in dict.fromkeys(way_ids) if w in h.ways]
        if not lines:
            continue  # super-routes and routes outside the extract
        multi = shapely.MultiLineString(lines)
        mid = max(shapely.get_parts(shapely.line_merge(multi)), key=lambda p: p.length).interpolate(0.5, normalized=True)
        km = GEOD.geometry_length(multi) / 1000
        shown, alt, wd = found["routes"][rid]
        x = {"ref": props.get("ref"), "net": props.get("network"), "km": round(props.get("distance", km), 1),
             "len": round(km, 3), "wd": wd}
        rows.append(search_row(f"r{rid}", ROUTE_KIND, {}, mid.x, mid.y, bounds(multi), {k: v for k, v in x.items() if v}))
        rows[-1].update(name=shown, alt=alt)
    country = shapely.make_valid(h.country)
    shapely.prepare(country)
    pts = shapely.points([(r["lon"], r["lat"]) for r in rows]) if rows else np.empty(0, dtype=object)
    inside = shapely.intersects(country, pts)
    sub_of = {}
    units = sorted(subs)
    if units and rows:
        for i, j in sorted(zip(*shapely.STRtree([shapely.make_valid(g) for _, _, g in units]).query(pts, predicate="intersects"))):
            sub_of.setdefault(int(i), units[j][0])
    kept = sorted((dict(r, sub=sub_of.get(i)) for i, r in enumerate(rows) if inside[i]), key=lambda r: (r["kind"], r["osm"]))
    with open(out / f"{iso}-search.jsonl", "w", encoding="utf-8") as f:
        for r in kept:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(out / f"{iso}-search-supers.json", "w", encoding="utf-8") as f:
        json.dump(dict(sorted(found["supers"].items())), f, ensure_ascii=False)
    by_kind = {}
    for r in kept:
        by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
    print(f"{iso} search: {len(kept)} rows ({len(rows) - len(kept)} outside the country dropped, "
          f"{sum(1 for r in kept if r['sub'] is None)} without subdivision), {len(found['supers'])} superroutes, "
          f"by kind {dict(sorted(by_kind.items()))}", file=sys.stderr)
    # Checks: known kinds only, finite coordinates, something found when the extract has protected areas
    assert set(by_kind) <= {k for _, _, k, _ in SEARCH_TAGS} | {PROTECTED_KIND, ROUTE_KIND}, by_kind
    assert all(math.isfinite(r["lon"]) and math.isfinite(r["lat"]) for r in kept)
    assert kept or not rows, "search objects found but none inside the country"


def write_stats(out, iso, cfg, h, subs, country_ea, sea_ea, items_ea, records, counted):
    """<iso>-stats.json and <iso>-regions.json of the country and its subdivisions. cfg: its entry in the regions config."""
    stats = {"iso": iso, "land_clip": True, **unit_stats(country_ea, sea_ea, items_ea, records), "subdivisions": []}
    for code, name, g in sorted(subs):
        s = unit_stats(shapely.make_valid(ea(g)), sea_ea, items_ea, records)
        stats["subdivisions"].append({"iso3166_2": code, "name": name, **s})

    # Checks (data-pipeline agent rule: small sanity check in every script)
    none_ok = cfg.get("areas_required") is False   # microstates
    assert stats["area_count"] > 0 or none_ok, "no protected areas"
    assert counted == stats["area_count"], f"{counted} areas with countries={iso}, area_count {stats['area_count']}"
    assert 0 < stats["protected_ratio"] < 1 or none_ok and stats["protected_ratio"] in (0, 1), f"ratio out of range: {stats['protected_ratio']}"
    assert abs(sum(stats["by_category_km2"].values()) - stats["protected_area_km2"]) < 0.01 * max(stats["protected_area_km2"], 1), "category sum != total"
    for s in stats["subdivisions"]:
        assert 0 <= s["protected_ratio"] <= 1.0001, f"{s['iso3166_2']} ratio {s['protected_ratio']}"
    with open(out / f"{iso}-stats.json", "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=1)

    # Regions file input (vault "Offline packs"): same country and subdivisions as the stats; publish.py adds the bytes
    units = [(iso, h.country_name, None, h.country)] + [(code, name, iso, g) for code, name, g in sorted(subs)]
    regions = [{"code": code, "name": name, "parent": parent, "bbox": bbox(g), "cover": cover(g)}
               for code, name, parent, g in units]
    assert all(r["cover"] for r in regions), "empty tile cover"
    with open(out / f"{iso}-regions.json", "w", encoding="utf-8") as f:
        json.dump(regions, f, ensure_ascii=False)
    print(f"{iso}: {len(regions)} regions, country cover {len(cover_tiles(regions[0]['cover']))} z10 tiles", file=sys.stderr)
    print(json.dumps({k: stats[k] for k in ("protected_area_km2", "land_area_km2", "protected_ratio", "area_count")}), file=sys.stderr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pbf", required=True)
    ap.add_argument("--iso", required=True)
    ap.add_argument("--subdivision-admin-level", type=lambda v: [int(x) for x in v.split(",")],
                    help="admin_level of the units; several (4,6): pick_units()")
    ap.add_argument("--units", default=Path(__file__).parent.parent / "config" / "units.json", type=Path,
                    help="{ISO: [ISO 3166-2 codes]} that must all be read; a country without an entry is not checked")
    ap.add_argument("--warn-units", action="store_true",
                    help="trials: a missing unit or an unchecked list is only a warning, the statistics use the units found")
    ap.add_argument("--close-gaps", type=float, default=0, metavar="KM",
                    help="trials: join the open ends of a border whose ways are not all in the extract, up to this distance")
    ap.add_argument("--boundary", action="store_true", help="trials: also <iso>-boundary.wkb, the country boundary with its sea")
    ap.add_argument("--regions", default=Path(__file__).parent.parent / "config" / "regions.json", type=Path)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    cfg = next((r for r in json.loads(args.regions.read_text(encoding="utf-8"))["regions"] if r["iso"] == args.iso), {})
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)

    filtered = out / f"{args.iso}-filtered.osm.pbf"
    borders = BORDERS + (("disputed",) if cfg.get("disputed") else ())
    routes, lanes, found = prefilter(args.pbf, filtered, borders)
    h = Collector(args.iso, frozenset(w for rs in routes.values() for _, ways in rs.values() for w in ways) | lanes.keys(),
                  frozenset(w for *_, ways in found["admin"].values() for w in ways), bool(args.close_gaps), borders)
    h.apply_file(str(filtered), locations=True, idx="flex_mem")
    filtered.unlink()
    if args.close_gaps:
        close_borders(args.iso, found["admin"], h, args.close_gaps)

    # Subdivisions (Q5): first-level ISO 3166-2 units
    levels = sorted({lvl for lvl, *_ in h.admin})
    chosen = args.subdivision_admin_level or levels[:1]
    subs, level = pick_units(h.admin, chosen), ",".join(map(str, chosen)) or None
    print(f"{args.iso}: ISO 3166-2 boundaries per admin_level: { {l: sum(lvl == l for lvl, *_ in h.admin) for l in levels} }", file=sys.stderr)
    if args.subdivision_admin_level and set(chosen) - set(levels):
        print(f"::warning::{args.iso}: nothing on admin_level {sorted(set(chosen) - set(levels))}, wrong level in the config?", file=sys.stderr)
    lost = lost_boundaries(args.iso, found["admin"], h)
    for _, text in lost:
        print(f"::warning::{args.iso}: {text}", file=sys.stderr)
    expected = json.loads(args.units.read_text(encoding="utf-8")).get(args.iso)
    codes = {code for code, *_ in subs}
    missing = sorted(set(expected or ()) - codes)
    if expected is None:
        print(f"{args.iso}: no entry in {args.units.name}, missing units would not be noticed; read: {json.dumps(sorted(codes))}", file=sys.stderr)
    elif missing:
        why = [text for code, text in lost if code in missing]
        print(f"::warning::{args.iso}: {len(missing)} of {len(expected)} units missing, its statistics would be wrong: {', '.join(missing)}. "
              + ("; ".join(why) or "No boundary relation with these codes in the extract"), file=sys.stderr)
        if args.warn_units:
            missing = []
    elif new := sorted(codes - set(expected)):
        print(f"::warning::{args.iso}: units not in {args.units.name}: {', '.join(new)}", file=sys.stderr)
    if h.country is None:
        if not subs or not (expected or args.warn_units):  # without the list nobody would notice that the union lacks a unit
            sys.exit(f"no admin_level=2 boundary with ISO3166-1={args.iso}; its units can replace it when {args.units.name} lists them")
        h.country = shapely.union_all([shapely.make_valid(g) for *_, g in subs])
        h.country_name = next((name for lvl, code, name, _ in found["admin"].values() if lvl == "2" and code == args.iso), args.iso)
        print(f"::warning::{args.iso}: country boundary not usable, the union of its {len(subs)} units (admin_level {level}) is used", file=sys.stderr)
    if args.boundary:
        (out / f"{args.iso}-boundary.wkb").write_bytes(shapely.to_wkb(h.country))
    print(f"{args.iso}: {len(h.areas)} protected areas, {len(h.admin)} admin units with ISO3166-2, "
          f"{len(routes['route'])} hiking/foot and {len(routes['cycling'])} bicycle/mtb route relations", file=sys.stderr)

    for prefix, rs in routes.items():
        write_routes(out, args.iso, prefix, rs, h.ways)
    write_lanes(out, args.iso, lanes, h.ways)

    country_ea = shapely.make_valid(ea(h.country))
    coast = h.coast if cfg.get("coastline", True) else []   # false: landlocked, the tag is a mistake
    sea, mixed = sea_polygons(country_ea, np.array([ea(line) for line in coast], dtype=object))
    sea_ea = unary_union(list(sea))
    print(f"{args.iso}: {len(h.coast)} coastline ways, {len(sea)} sea polygons, {km2(sea_ea):,.0f} km2, {mixed} faces with both sides",
          file=sys.stderr)
    # with a unit missing nothing below uses the sea (the country may lack that unit too)
    if not missing and not len(sea) and cfg.get("coastal"):
        sys.exit(f"{args.iso} is coastal but no sea was found: its land area would be wrong")
    # A gap in the mainland coastline turns the whole country into sea; the largest real share of the weekly countries is
    # HR, about 36 %; sea_max in the config for countries with more (islands)
    if not missing and km2(sea_ea) > cfg.get("sea_max", 0.5) * km2(country_ea):
        ends = loose_ends(h.country, np.array(h.coast, dtype=object))
        sys.exit(f"{args.iso}: {km2(sea_ea):,.0f} of {km2(country_ea):,.0f} km2 is sea: broken coastline, its land area would be wrong; "
                 f"{len(ends)} loose coastline ends inside the country, first (lon, lat): {ends[:10].round(6).tolist()}")
    # Features for tippecanoe (WGS84, one per OSM object, Map layers section 6); cover_box for park packs, not in the stats.
    # area_km2: whole object (never clipped to a tile or country); 2 significant digits in props (tiles, search), 3 decimals
    # in records (stats)
    items_ea, records, counted = [], [], set()
    in_country = shapely.prepared.prep(country_ea)
    with open(out / f"{args.iso}-features.geojsonseq", "w", encoding="utf-8") as f:
        for osm_id, cat, props, g in h.areas:
            gea = shapely.make_valid(ea(g))
            items_ea.append((cat, gea))
            records.append({**props, "area_km2": round(km2(gea), 3)})
            if gea.area > 0:
                props["area_km2"] = two_digits(km2(gea))
            tile_props = {**props, "cover_box": cover_box(g)}
            if in_country.intersects(gea):  # the area_count rule of unit_stats, asserted below
                tile_props["countries"] = args.iso
                counted.add(osm_id)
            f.write(json.dumps({"type": "Feature", "properties": tile_props, "geometry": shapely.geometry.mapping(g)}, ensure_ascii=False) + "\n")
    print(f"{args.iso}: of {len(records)} protected areas {sum('website' in r for r in records)} with website, "
          f"{sum('wikipedia' in r for r in records)} with wikipedia", file=sys.stderr)

    print(f"{args.iso}: subdivision admin_level={level}, {len(subs)} units: {sorted(c for c, _, _ in subs)}", file=sys.stderr)

    if missing:
        (out / f"{args.iso}-missing.json").write_text(json.dumps(missing), encoding="utf-8")
        print(f"::warning::{args.iso}: no statistics and regions written, publish.py keeps those of the previous release", file=sys.stderr)
    else:
        write_stats(out, args.iso, cfg, h, subs, country_ea, sea_ea, items_ea, records, len(counted))

    write_search(out, args.iso, found, h, routes["route"], [r["area_km2"] for r in records], subs)
    if sys.platform != "win32":  # peak memory for the runner limits (G5); ru_maxrss is KiB on Linux
        import resource
        print(f"{args.iso}: peak memory {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:,.0f} MiB", file=sys.stderr)


if __name__ == "__main__":
    main()
