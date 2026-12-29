"""Write a tiny synthetic OSM XML file (not real data) to test build_region.py without network."""
import sys
nodes, ways, rels = [], [], []
nid = [0]
def node(lon, lat, tags=None):
    nid[0] += 1
    t = "".join(f'<tag k="{k}" v="{v}"/>' for k, v in (tags or {}).items())
    nodes.append(f'<node id="{nid[0]}" version="1" lat="{lat}" lon="{lon}">{t}</node>'); return nid[0]
def ring(x0, y0, x1, y1):
    ids = [node(x0, y0), node(x1, y0), node(x1, y1), node(x0, y1)]
    return ids + [ids[0]]
wid = [0]
def way(nds, tags=None):
    wid[0] += 1
    t = "".join(f'<tag k="{k}" v="{v}"/>' for k, v in (tags or {}).items())
    ways.append(f'<way id="{wid[0]}" version="1">' + "".join(f'<nd ref="{n}"/>' for n in nds) + t + '</way>'); return wid[0]
rid = [0]
def rel(outer_way, tags):
    rid[0] += 1
    t = "".join(f'<tag k="{k}" v="{v}"/>' for k, v in tags.items())
    rels.append(f'<relation id="{rid[0]}" version="1"><member type="way" ref="{outer_way}" role="outer"/><tag k="type" v="boundary"/>{t}</relation>')
# country 19..21 x 47..48, two halves
rel(way(ring(19, 47, 21, 48)), {"boundary": "administrative", "admin_level": "2", "ISO3166-1": "HU", "name": "Testland"})
rel(way(ring(19, 47, 20, 48)), {"boundary": "administrative", "admin_level": "6", "ISO3166-2": "HU-AA", "name": "West"})
rel(way(ring(20, 47, 21, 48)), {"boundary": "administrative", "admin_level": "6", "ISO3166-2": "HU-BB", "name": "East"})
way(ring(19.2, 47.2, 19.6, 47.6), {"boundary": "national_park", "protect_class": "2", "name": "Park A", "name:hu": "A park",
                                   "official_name": "Park A Nemzeti Park", "website": "www.park-a.example",
                                   "contact:website": "https://park-a.example/a?x=1", "wikipedia": "hu:Park A (Tájegység)#Section"})
rel(way(ring(19.4, 47.4, 20.4, 47.8)), {"boundary": "protected_area", "protect_class": "5", "name": "Landscape B",
                                          "website": "javascript:alert(1)", "wikipedia": "https://hu.wikipedia.org/wiki/B"})
way(ring(20.5, 47.1, 20.7, 47.3), {"boundary": "protected_area", "protect_class": "22", "name": "Cultural C (excluded)"})
way(ring(20.6, 47.6, 20.8, 47.8), {"leisure": "nature_reserve", "name": "Reserve D"})
# Routes (checked by tests/check_fixture.py): untagged member ways, shared way and node, repeated member
def route(members, tags):
    rid[0] += 1
    m = "".join(f'<member type="{t}" ref="{r}" role=""/>' for t, r in members)
    t = "".join(f'<tag k="{k}" v="{v}"/>' for k, v in {"type": "route", **tags}.items())
    rels.append(f'<relation id="{rid[0]}" version="1">{m}{t}</relation>'); return rid[0]
mid = node(19.5, 47.5)
wa = way([node(19.1, 47.5), node(19.3, 47.5), mid])
wb = way([mid, node(19.9, 47.5)])
r_e = route([("w", wa), ("w", wb), ("w", wa)], {"route": "hiking", "network": "rwn", "osmc:symbol": "blue:white:blue_bar",
                                               "name": "Trail E", "name:hu": "E túra", "ref": "K", "distance": "12,5 km"})
route([("w", wb)], {"route": "foot", "network": "lwn", "osmc:symbol": "Grey:white:grey_dot", "distance": "800 m"})
route([("w", wa)], {"route": "bicycle", "network": "lcn", "name": "Cycle A"})                                           # r7, cycling file
route([("r", r_e)], {"route": "hiking", "network": "iwn", "osmc:symbol": "red:white:red_bar", "name": "Super (no ways)",
                     "ref": "OKT"})  # r8: superroute of r5 for the search (kind 20 row, ref in tier 0)
route([("w", wa)], {"route": "hiking", "network": "nwn", "osmc:symbol": "violet:white", "name": "Odd colour"})
# Colour fallbacks and side-by-side slots: wc and wd carry the same three routes and meet at mid2; wd runs against wc.
# The reference route r10 (lowest id) runs wd then wc, east to west, so the joined line must run east to west too.
mid2 = node(19.4, 47.6)
wc = way([node(19.1, 47.6), mid2])
wd = way([node(19.7, 47.6), mid2])
route([("w", wd), ("w", wc)], {"route": "hiking", "network": "lwn", "jel": "kt", "name": "Jel blue"})                   # r10
route([("w", wc), ("w", wd)], {"route": "hiking", "network": "rwn", "osmc:symbol": "black:white:red_bar", "colour": "green", "ref": "R"})  # r11
route([("w", wc), ("w", wd)], {"route": "hiking", "osmc:symbol": "violet:white", "colour": "Yellow;red"})               # r12
# Same colour as r5 on wa: one blue line for both
route([("w", wa)], {"route": "hiking", "network": "lwn", "osmc:symbol": "blue:white:blue_cross", "ref": "K+"})           # r13
# Single closed way drawn clockwise: direction unknown, so the segment must come out counter-clockwise
route([("w", way(list(reversed(ring(20.2, 47.3, 20.3, 47.4)))))], {"route": "hiking", "network": "rwn", "osmc:symbol": "green:white:green_bar"})  # r14
# Cycling (bicycle/mtb, own file): on wa r7, r15, r18 are bicycle without colour (one line: best network, refs and
# names joined) next to mtb r19; on wb mtb r16 (red, hiking network dropped) next to r15; proposed r17 left out
route([("w", wa), ("w", wb)], {"route": "bicycle", "network": "icn", "ref": "EV6", "name": "EuroVelo 6"})             # r15
route([("w", wb)], {"route": "mtb", "network": "rwn", "colour": "Red", "ref": "M1", "name": "MTB red"})               # r16
route([("w", wa)], {"route": "bicycle", "network": "rcn", "state": "proposed", "name": "Proposed (excluded)"})          # r17
route([("w", wa)], {"route": "bicycle", "network": "ncn", "ref": "2", "name": "Cycle B"})                              # r18
route([("w", wa)], {"route": "mtb", "network": "lcn"})                                                                 # r19
# Slots follow the colour the app draws (route_segments.drawn): cycling by network (r20 shares r18's ncn line despite its
# colour; icn, ncn, lcn and mtb stay apart), mtb one colour (r21 shares r16's line); hiking without a colour by network
# (r22 lwn and r23 none share one line next to r9 nwn)
route([("w", wa)], {"route": "bicycle", "network": "ncn", "colour": "green", "ref": "G"})                             # r20
route([("w", wb)], {"route": "mtb", "network": "rcn", "colour": "blue", "ref": "M2"})                                  # r21
route([("w", wa)], {"route": "hiking", "network": "lwn", "ref": "L"})                                                  # r22
route([("w", wa)], {"route": "hiking", "osmc:symbol": "violet:white:violet_bar"})                                      # r23
# Bike lanes along roads (build_region.bike_lanes); each way starts at its own longitude
for i, t in enumerate([
    {"highway": "residential", "cycleway": "lane", "type": "route", "route": "bicycle"},               # both sides; stray route tags (seen in AT)
    {"highway": "primary", "cycleway": "lane", "oneway": "yes"},                                       # right only
    {"highway": "residential", "cycleway": "opposite_lane", "oneway": "yes"},                          # left only
    {"highway": "secondary", "cycleway:right": "track", "cycleway:left": "no", "cycleway": "lane"},    # side tag wins
    {"highway": "tertiary", "cycleway:both": "separate"},                                              # own way: none
    {"highway": "cycleway", "cycleway": "lane"},                                                       # no road: none
]):
    way([node(19.15 + i / 10, 47.3), node(19.2 + i / 10, 47.3)], t)
# Offline search (build_region.search_kind, scripts/search_index.py; checked by tests/check_fixture.py)
node(20.2, 47.2, {"place": "village", "name": "Szentgyörgy", "population": "1 234", "wikidata": "Q1"})       # HU-BB
node(19.8, 47.8, {"natural": "peak", "name": "Matra Peak", "name:hu": "Kékes", "ele": "1014 m"})               # tier 0 by name:hu
node(20.1, 47.3, {"tourism": "alpine_hut", "name": "Hut F", "alt_name": "Mátraháza menedékház; Other Hut"})  # tier 1 by alt_name
way(ring(20.4, 47.4, 20.45, 47.45), {"historic": "castle", "name": "Castle G"})                                 # area
node(20.425, 47.425, {"historic": "castle", "name": "Castle G"})  # beside its area: search_index.py drops the node
node(19.9, 47.9, {"natural": "peak", "ele": "900"})                                                           # unnamed: left out
node(20.3, 47.7, {"place": "locality", "name": "Field H"})                                                    # not a search kind
node(20.5, 47.9, {"amenity": "shelter", "shelter_type": "public_transport", "name": "Bus stop"})              # excluded shelter
node(21.5, 47.5, {"place": "village", "name": "Outside"})                                                     # outside the country
# route_master r24 of r10 and of itself (cycle guard): one kind-20 row with r10's bbox
rid[0] += 1
rels.append(f'<relation id="{rid[0]}" version="1"><member type="r" ref="10" role=""/><member type="r" ref="{rid[0]}" role=""/>'
            '<tag k="type" v="route_master"/><tag k="route_master" v="hiking"/><tag k="name" v="Master H"/></relation>')
# Sea east of 20.9: a coastline of two ways going north (land on the left), beyond the country at both ends
coast_mid = node(20.9, 47.5)
way([node(20.9, 46.9), coast_mid], {"natural": "coastline"})
way([coast_mid, node(20.9, 48.1)], {"natural": "coastline"})
# In the extract but outside the country: drawn, not counted, so no countries property
way(ring(21.2, 47.2, 21.3, 47.3), {"leisure": "nature_reserve", "name": "Outside E"})
with open(sys.argv[1], "w", encoding="utf-8") as f:
    f.write('<?xml version="1.0" encoding="UTF-8"?><osm version="0.6">' + "".join(nodes + ways + rels) + "</osm>")
