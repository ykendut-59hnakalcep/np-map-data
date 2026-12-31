"""Which boundary relations are in an extract? border_relations.py PBF: relations with an ISO 3166 code or admin_level 2 to 5."""
import sys
from collections import Counter

import osmium

rels, ways = [], {}
for o in osmium.FileProcessor(sys.argv[1], osmium.osm.RELATION):
    t = o.tags
    if "boundary" in t and (any(x.k.startswith("ISO3166") for x in t) or t.get("admin_level") in ("2", "3", "4", "5")):
        rels.append((o.id, {x.k: x.v for x in t if not x.k.startswith("name:") and not x.k.startswith("old_name") and not x.k.startswith("alt_name")},
                     Counter((m.type, m.role) for m in o.members), [m.ref for m in o.members if m.type == "w"]))
wanted = {w for *_, ws in rels for w in ws}
for o in osmium.FileProcessor(sys.argv[1], osmium.osm.WAY):
    if o.id in wanted:
        ways[o.id] = (o.nodes[0].ref, o.nodes[-1].ref)
for rid, tags, members, ws in rels:
    ends = Counter(n for w in ws if w in ways for n in ways[w])
    print(f"r{rid} {tags}\n    members {dict(members)}; {sum(w not in ways for w in ws)} ways not in the extract; {sum(n % 2 for n in ends.values())} open ends")
