"""One-off: protected-area objects whose protect_class is a list. class_lists.py ISO file.osm.pbf"""
import sys

import osmium

iso, path = sys.argv[1:]
n = 0
for o in osmium.FileProcessor(path, osmium.osm.RELATION | osmium.osm.WAY):
    t = o.tags
    if (t.get("boundary") in ("protected_area", "national_park") or t.get("leisure") == "nature_reserve") and ";" in t.get("protect_class", ""):
        n += 1
        print("LIST", iso, o.type_str() + str(o.id), repr(t["protect_class"]), t.get("boundary"), t.get("leisure"), t.get("name"))
print("COUNT", iso, n)
