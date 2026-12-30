"""Which areas does build_region.py leave out? left_out.py ISO PBF [ISO PBF ...] prints one table per extract; measuring only.

Sizes are whole areas (sea and neighbour countries included), EPSG:6933; "new" = not covered by areas the build keeps."""
import sys
from collections import defaultdict

import osmium, shapely
from shapely import wkb

from build_region import category, ea, km2, polygons_only

NATURE = ("protected_area", "national_park")
OTHER = ("protected", "conservation", "forest", "aboriginal_lands", "marine_protected_area", "natural_park")


def reason(t):
    """"kept", why the area is left out, or None (not a candidate)."""
    b, l = t.get("boundary"), t.get("leisure")
    if b in NATURE or l == "nature_reserve":
        if category(t):
            return "kept"
        pc = t.get("protect_class")
        return f"protect_class={pc}" if pc is not None else f"boundary={b} without protect_class"
    if b in OTHER:
        return f"boundary={b}"
    if t.get("landuse") == "conservation":
        return "landuse=conservation"
    if l == "park" and "name" in t:
        return "leisure=park"


def scan(iso, pbf):
    small, tagged = f"{iso}-left.osm.pbf", {}   # tagged: relations the build wants, minus those that give an area
    with osmium.BackReferenceWriter(small, ref_src=pbf, overwrite=True) as w:
        for o in osmium.FileProcessor(pbf, osmium.osm.WAY | osmium.osm.RELATION).with_filter(osmium.filter.KeyFilter("boundary", "leisure", "landuse")):
            if reason(o.tags):
                w.add(o)
                if o.type_str() == "r" and reason(o.tags) == "kept":
                    tagged[o.id] = f"{o.tags.get('name', '-')} (r{o.id}, type={o.tags.get('type')}, {len(o.members)} members)"
    make, found, broken = osmium.geom.WKBFactory(), defaultdict(list), []
    for a in osmium.FileProcessor(small).with_areas():
        if not a.is_area() or not (why := reason(a.tags)):
            continue
        try:
            g = polygons_only(shapely.make_valid(ea(wkb.loads(make.create_multipolygon(a), hex=True))))
        except Exception as e:
            broken.append(f"{a.tags.get('name', '-')} ({a.orig_id()}, {why}): {e}")
            continue
        t = a.tags
        if not a.from_way():
            tagged.pop(a.orig_id(), None)
        found[why].append((km2(g), g, t.get("name", "-"), ("w" if a.from_way() else "r") + str(a.orig_id()),
                           t.get("protection_title") or t.get("designation") or t.get("operator") or "-"))
    kept = shapely.union_all([g for _, g, *_ in found.pop("kept")])
    print(f"## {iso}: kept {km2(kept):,.0f} km2, broken {len(broken)}\n\n| Left out | areas | km2 | new km2 |\n|---|---|---|---|")
    news = {why: km2(shapely.union_all([g for _, g, *_ in rows]).difference(kept)) for why, rows in found.items()}
    for why in sorted(news, key=news.get, reverse=True)[:25]:
        print(f"| {why} | {len(found[why]):,} | {sum(r[0] for r in found[why]):,.0f} | {news[why]:,.0f} |")
    for why in sorted(news, key=news.get, reverse=True)[:6]:
        rows = sorted(found[why], key=lambda r: -r[0])[:40]
        print(f"\n**{why}, largest:** " + "; ".join(f"{name} ({oid}, {title}) {size:,.0f}" for size, _, name, oid, title in rows))
    print(f"\n**Wanted relations without an area, {len(tagged)}:** " + "; ".join(tagged.values()) + "\n\n**Broken:** " + "; ".join(broken), flush=True)


for iso, pbf in zip(sys.argv[1::2], sys.argv[2::2]):
    scan(iso, pbf)
