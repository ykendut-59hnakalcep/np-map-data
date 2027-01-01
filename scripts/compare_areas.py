"""One-off: what happened to some relations between two extracts? compare_areas.py OLD.pbf NEW.pbf 12436972 1307068"""
import sys
from collections import Counter

import osmium

sys.path.insert(0, "scripts")
from build_region import category

old, new, ids = sys.argv[1], sys.argv[2], {int(i) for i in sys.argv[3:]}


def is_area(t):
    return t.get("boundary") in ("protected_area", "national_park") or t.get("leisure") == "nature_reserve"


def read(path):
    rels, cats = {}, {}
    for o in osmium.FileProcessor(path, osmium.osm.RELATION | osmium.osm.WAY):
        key = o.type_str() + str(o.id)
        if is_area(o.tags):
            cats[key] = (category(o.tags), o.version, str(o.timestamp), dict(o.tags))
        if o.is_relation() and o.id in ids:
            rels[o.id] = (o.version, str(o.timestamp), dict(o.tags), [(m.type, m.ref, m.role) for m in o.members])
    need = {ref for r in rels.values() for t, ref, _ in r[3] if t == "w"}
    ways = {}
    for o in osmium.FileProcessor(path, osmium.osm.WAY):
        if o.id in need:
            ways[o.id] = (o.version, str(o.timestamp), [n.ref for n in o.nodes], dict(o.tags))
    return rels, ways, cats


A, B = read(old), read(new)
for rid in sorted(ids):
    for label, (rels, ways, _) in (("OLD", A), ("NEW", B)):
        r = rels.get(rid)
        if not r:
            print(f"{label} r{rid}: not in the extract")
            continue
        version, stamp, tags, members = r
        refs = [(ref, role) for t, ref, role in members if t == "w"]
        ends = Counter(e for ref, _ in refs if ref in ways for e in (ways[ref][2][0], ways[ref][2][-1]))
        print(f"{label} r{rid}: v{version} {stamp}, {len(members)} members {Counter((t, role) for t, _, role in members)}, "
              f"ways missing in extract {[ref for ref, _ in refs if ref not in ways]}, open ends {[n for n, c in ends.items() if c % 2]}")
        print("   tags", tags)
    if rid in A[0] and rid in B[0]:
        a, b = A[0][rid][3], B[0][rid][3]
        print("   members removed", sorted(set(a) - set(b)), "added", sorted(set(b) - set(a)))
        for w in sorted({ref for t, ref, _ in a + b if t == "w"}):
            x, y = A[1].get(w), B[1].get(w)
            if (x and x[:2]) != (y and y[:2]):
                print("   way", w, x and x[:2], len(x[2]) if x else None, "->", y and y[:2], len(y[2]) if y else None)
print("== area objects added, removed or with another category")
for k in sorted(A[2].keys() | B[2].keys()):
    x, y = A[2].get(k), B[2].get(k)
    if (x and x[0]) != (y and y[0]) or not x or not y:
        print(k, "OLD", x, "NEW", y)
