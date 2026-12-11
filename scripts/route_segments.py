"""Turn the route member ways of all regions into the drawn route lines (tippecanoe input), so routes that share a
way can be drawn side by side (the app offsets each line by its slot).

Usage: route_segments.py OUT WORK_DIR [PREFIX]
PREFIX: "route" (default, hiking/foot) or "cycling" (bicycle/mtb).
Reads WORK_DIR/*-<PREFIX>-ways.geojsonseq and *-<PREFIX>-rels.json (build_region.py). Extracts overlap at borders: a
way found in several regions is kept once with the union of its routes (a known direction wins over an unknown one).

A segment is a chain of ways with the same routes (shapely.line_merge). It runs in the direction of its reference
route (lowest relation id among its routes), so a colour keeps its side along that route. Each segment gives one
feature per distinct drawn colour (drawn()); routes the app draws in the same colour share that line:
  osmc_color   hiking only: colour of those routes (absent: no known colour, the app colours by network)
  route        cycling only: bicycle or mtb
  network      most important network among them (iwn > nwn > rwn > lwn, cycling icn > ncn > rcn > lcn; absent: none)
  ref          their distinct refs, joined with "; " (absent: none)
  name         cycling only: their distinct names, joined with "; " (absent: none)
  osm_ids      their relation ids, "r1,r2" (numeric order)
  slot, slots  position (0 = leftmost, looking along the line) and number of colours on the segment; absent if 1
Slots are ordered as DRAWN_ORDER. Colours whose best network is lwn/lcn or none exist only from z10; a segment that
also has rwn+/rcn+ colours gets a z8-z9 copy of those with their own slots, so they are not offset next to a line that
is not drawn yet.
Limitation: ways whose route direction is unknown (0) are merged apart from the known ones and turned west to east, so a chain can split and colours can swap sides there.
"""
import json, math, os, sys
from glob import glob

import shapely
import shapely.geometry
from pyproj import Geod

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_region import OSMC_COLORS  # noqa: E402

RANK = {"iwn": 4, "nwn": 3, "rwn": 2, "lwn": 1, "icn": 4, "ncn": 3, "rcn": 2, "lcn": 1}
LOCAL_MINZOOM = 10
# Left-to-right slot order of the drawn colours: waymark colours, then no-colour hiking lines by network; cycling by
# network, mtb last.
DRAWN_ORDER = {c: i for i, c in enumerate(OSMC_COLORS + ("iwn", "nwn", "rwn", "lwn", "icn", "ncn", "rcn", "lcn", "mtb"))}


def rid(osm_id):
    return int(osm_id[1:])


def read(work, prefix="route"):
    """{way id: (LineString, {osm_id: direction})}, {osm_id: props} over all regions."""
    ways, rels = {}, {}
    for p in sorted(glob(os.path.join(work, f"*-{prefix}-rels.json"))):
        with open(p, encoding="utf-8") as f:
            for k, v in json.load(f).items():
                rels.setdefault(k, v)
    for p in sorted(glob(os.path.join(work, f"*-{prefix}-ways.geojsonseq"))):
        with open(p, encoding="utf-8") as f:
            for line in f:
                feat = json.loads(line)
                w, routes = feat["properties"]["way"], feat["properties"]["routes"]
                if w in ways:
                    known = ways[w][1]
                    for r, d in routes.items():
                        known[r] = known.get(r) or d  # the other extract may lack the neighbouring member ways
                else:
                    ways[w] = (shapely.geometry.shape(feat["geometry"]), dict(routes))
    return ways, rels


def drawn(p, cycling=False):
    """The colour the app draws a route in, as a DRAWN_ORDER key; routes with the same key share one line.
    Must match np-map RouteLayer.kt routeColor() (hiking: osmc_color, else network, none = lwn) and CyclingLayer.kt
    cyclingColor() (cycling: mtb always one colour, else network, none = lcn; osmc_color ignored)."""
    if cycling:
        return "mtb" if p.get("route") == "mtb" else p.get("network") or "lcn"
    return p.get("osmc_color") or p.get("network") or "lwn"


def slots(route_ids, rels, cycling=False):
    """Ordered slots of a way: ((colour, route type, network, refs, names, osm_ids), ...), one per drawn colour
    (drawn()). colour: osmc_color (hiking only, "" = none); route type and names: cycling only."""
    by_col = {}
    for r in sorted(route_ids, key=rid):
        by_col.setdefault(drawn(rels[r], cycling), []).append(rels[r])
    out = []
    for key in sorted(by_col, key=DRAWN_ORDER.__getitem__):  # KeyError = a colour or network the app does not know
        ps = by_col[key]
        net = max((p.get("network", "") for p in ps), key=lambda n: RANK.get(n, 0))
        refs = "; ".join(sorted({p["ref"] for p in ps if p.get("ref")}))
        names = "; ".join(sorted({p["name"] for p in ps if p.get("name")})) if cycling else ""
        out.append(("" if cycling else ps[0].get("osmc_color", ""), ps[0].get("route", ""), net, refs, names,
                    ",".join(p["osm_id"] for p in ps)))
    return tuple(out)


def west_to_east(line):
    """Fallback direction where the reference route's order is unknown: west to east, rings counter-clockwise."""
    (x0, y0), (x1, y1) = line.coords[0], line.coords[-1]
    flip = not shapely.is_ccw(line) if line.is_closed else (x0, y0) > (x1, y1)
    return shapely.reverse(line) if flip else line


def features(key):
    """(slots, tippecanoe zoom) sets of one segment: local colours (best network lwn/lcn or none) only from z10."""
    local = [RANK.get(net, 0) < RANK["rwn"] for _, _, net, *_ in key]
    if any(local) and not all(local):
        return [(tuple(s for s, lo in zip(key, local) if not lo), {"maxzoom": LOCAL_MINZOOM - 1}),
                (key, {"minzoom": LOCAL_MINZOOM})]
    return [(key, {"minzoom": LOCAL_MINZOOM} if all(local) else None)]


def main(out, work, prefix="route"):
    ways, rels = read(work, prefix)
    groups = {}  # slot key -> (ways oriented along the reference route, ways with unknown direction)
    for w in sorted(ways):  # insertion order from sorted ids: same input gives the same output
        g, routes = ways[w]
        # shortcut: sides are stable along one reference route; where the lowest-id route changes between two segments
        # and the new one runs the other way, colours swap sides there. Upgrade: propagate one direction along chains.
        d = routes[min(routes, key=rid)]  # same routes in a group, so the same reference route
        known, unknown = groups.setdefault(slots(routes, rels, prefix == "cycling"), ([], []))
        (unknown if d == 0 else known).append(shapely.reverse(g) if d < 0 else g)
    geod, written, segments, km, by_slots, drawn = Geod(ellps="WGS84"), 0, 0, 0.0, {}, set()
    with open(out, "w", encoding="utf-8") as f:
        for key, (known, unknown) in groups.items():
            parts = list(shapely.get_parts(shapely.line_merge(shapely.MultiLineString(known), directed=True))) if known else []
            if unknown:
                parts += [west_to_east(p) for p in shapely.get_parts(shapely.line_merge(shapely.MultiLineString(unknown)))]
            # Check: merging keeps every way's length
            assert math.isclose(sum(p.length for p in parts), sum(g.length for g in known + unknown), rel_tol=1e-9, abs_tol=1e-12), key
            for part in parts:
                geom = shapely.geometry.mapping(part)
                segments += 1
                km += geod.geometry_length(part) / 1000
                by_slots[len(key)] = by_slots.get(len(key), 0) + 1
                for slot_set, zoom in features(key):
                    for i, (c, kind, net, refs, names, ids) in enumerate(slot_set):
                        props = {k: v for k, v in (("osmc_color", c), ("route", kind), ("network", net), ("ref", refs),
                                                   ("name", names)) if v}
                        props["osm_ids"] = ids
                        if len(slot_set) > 1:
                            props["slot"], props["slots"] = i, len(slot_set)
                        feat = {"type": "Feature", "properties": props, "geometry": geom}
                        if zoom:
                            feat["tippecanoe"] = zoom
                        f.write(json.dumps(feat, ensure_ascii=False) + "\n")
                        written += 1
                        drawn.update(ids.split(","))
    # Checks: every route with ways is drawn, and nothing else
    assert drawn == set(rels), f"routes not drawn: {sorted(set(rels) - drawn)[:10]}, unknown: {sorted(drawn - set(rels))[:10]}"
    assert written > 0 or not rels, "routes found but no line written"
    print(f"{out}: {written} features from {len(rels)} routes, {len(ways)} ways, {segments} segments "
          f"({km:,.0f} km of line, shared ways once); segments by number of colours {dict(sorted(by_slots.items()))}",
          file=sys.stderr)


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4) or sys.argv[3:] not in ([], ["route"], ["cycling"]):
        sys.exit(__doc__)
    main(*sys.argv[1:])
