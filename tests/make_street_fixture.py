"""Write a tiny synthetic OSM XML file (not real data) to test scripts/street_index.py. Usage: make_street_fixture.py OUT.osm

Countries HU (19-21 x 47-48) and XX (21-22) side by side. The city Nagyváros has two boundaries of its name (a county and,
inside it, the city), two suburbs and the village Kisfalu; the village Távol has no boundary. 0.01 degrees = 0.76 km
west-east, 1.11 km south-north.
"""
import sys

nodes, ways, rels = [], [], []


def tags(t):
    return "".join(f'<tag k="{k}" v="{v}"/>' for k, v in t.items())


def node(lon, lat, **t):
    nodes.append(f'<node id="{len(nodes) + 1}" version="1" lat="{lat}" lon="{lon}">{tags(t)}</node>')
    return len(nodes)


def way(points, t):
    refs = [p if isinstance(p, int) else node(*p) for p in points]
    ways.append(f'<way id="{len(ways) + 1}" version="1">' + "".join(f'<nd ref="{n}"/>' for n in refs) + tags(t) + "</way>")
    return len(ways)


def boundary(x0, y0, x1, y1, **t):
    first = node(x0, y0)
    w = way([first, (x1, y0), (x1, y1), (x0, y1), first], {})
    t = {k.replace("ISO3166_1", "ISO3166-1").replace("ISO3166_2", "ISO3166-2"): v for k, v in t.items()}
    rels.append(f'<relation id="{len(rels) + 1}" version="1"><member type="way" ref="{w}" role="outer"/>'
                + tags({"type": "boundary", "boundary": "administrative", **t}) + "</relation>")


def street(name, highway, *points, **t):
    return way(points, {"highway": highway, "name": name, **{k.replace("name_", "name:"): v for k, v in t.items()}})


boundary(19, 47, 21, 48, admin_level="2", ISO3166_1="HU", name="Testland")
boundary(21, 47, 22, 48, admin_level="2", ISO3166_1="XX", name="Other land")
boundary(19, 47.2, 20, 48, admin_level="6", ISO3166_2="HU-AA", name="Nagyváros")
boundary(20, 47, 21, 48, admin_level="6", ISO3166_2="HU-BB", name="East")
boundary(19.3, 47.3, 19.7, 47.7, admin_level="8", name="Nagyváros")
node(19.5, 47.5, place="city", name="Nagyváros", population="200 000")
node(19.65, 47.5, place="suburb", name="Kelet")
node(19.35, 47.5, place="suburb", name="Nyugat")
node(19.5, 47.68, place="village", name="Kisfalu", population="-1")  # a broken tag must not stop the build
node(20.5, 47.5, place="village", name="Távol")
# One street of three ways: two connected ones and a footway 230 m further on; the names of all count
mid = node(19.505, 47.5)
street("Fő utca", "residential", (19.5, 47.5), mid)                                                      # w6
street("Fő utca", "secondary", mid, (19.51, 47.5), name_de="Hauptstraße", alt_name="Régi út;Vásár tér")   # w7
street("Fő  Utca", "footway", (19.513, 47.5), (19.514, 47.5))                                           # w8, same folded name
street("Fő utca", "residential", (19.5, 47.681), (19.501, 47.681))                                      # w9 Kisfalu, in Nagyváros
street("Fő utca", "tertiary", (20.5, 47.501), (20.52, 47.501))                                          # w10 Távol, nearest node
street("Rákóczi út", "residential", (19.64, 47.5), (19.641, 47.5))                                      # w11 twins in two suburbs
street("Rákóczi út", "residential", (19.36, 47.5), (19.361, 47.5))                                      # w12
street("Magányos út", "track", (19.1, 47.05), (19.12, 47.05))                                           # w13 no road near: left out
street("Pusztai út", "unclassified", (19.1, 47.1), (19.12, 47.1))                                       # w14 no settlement near
street("Donáti lépcső", "steps", (19.502, 47.501), (19.503, 47.501))                                    # w15 a walk among roads
street("Raktár", "service", (19.504, 47.501), (19.505, 47.501))                                         # w16 only as a continuation
street("M1", "motorway", (19.4, 47.5), (19.5, 47.51))                                                   # w17 never
street("...", "residential", (19.4, 47.51), (19.41, 47.51))                                             # w18 nothing to search for
street("Határ út", "residential", (20.98, 47.5), (21.01, 47.5))                                         # w19 middle in HU
street("Túl utca", "residential", (21.5, 47.5), (21.51, 47.5))                                          # w20 XX
street("Megyei út", "residential", (19.1, 47.25), (19.12, 47.25))                                          # w21 only in the county
way([(19.5, 47.52), (19.51, 47.52)], {"highway": "residential"})
with open(sys.argv[1], "w", encoding="utf-8") as f:
    f.write('<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">' + "".join(nodes + ways + rels) + "</osm>")
