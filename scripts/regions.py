"""Regions file helpers (vault "Offline packs", section "Regions file", schema_version 1).

cover(geom, ring=1)    z10 tiles touching a WGS84 polygon plus a ring of tiles around them (the border buffer),
                       as row runs [[y, x_first, x_last], ...] (inclusive)
cover_tiles(runs)      the runs back to (x, y) tiles
bounds(geom)           (west, south, east, north) of a WGS84 geometry; west > east when it crosses the 180th meridian (as
                       GeoJSON, RFC 7946)
bbox(geom)             [west, south, east, north] of bounds(), rounded outward to 4 decimals
cover_box(geom, ring=1) "x_first,y_first,x_last,y_last": z10 tiles of the bounds plus [ring] tiles around (the
                       protected-area property cover_box: a rectangular tile cover for park packs);
                       x_first > x_last when it crosses the 180th meridian
index(path)            tiles of a PMTiles file grouped by their z10 ancestor (z < 10: by the tile itself)
cover_bytes(idx, runs) tile bytes of that file inside the cover: every tile at z10 and deeper below a cover tile and
                       every ancestor (z0-z9) of a cover tile; identical tiles stored once (same offset) count once
"""
import math

import shapely

from tile_stats import tiles, zxy

COVER_ZOOM = 10
N = 1 << COVER_ZOOM


def tile_x(lon):
    return min(N - 1, max(0, math.floor((lon + 180) / 360 * N)))


def tile_y(lat):
    lat = min(85.0511, max(-85.0511, lat))  # Web Mercator limit
    return min(N - 1, max(0, math.floor((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * N)))


def lon_of(x):
    return x / N * 360 - 180


def lat_of(y):
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / N))))


def bounds(geom):
    w, s, e, n = geom.bounds
    if e - w > 180:  # OSM cuts such objects at the meridian: parts on both edges of the map
        parts = shapely.bounds(shapely.get_parts(geom))
        shift = 360 * (parts[:, 2] <= 0)
        west, east = (parts[:, 0] + shift).min(), (parts[:, 2] + shift).max()
        if east - west < e - w:
            w, e = float(west), float(east) - 360
    return w, s, e, n


def cover(geom, ring=1):
    """Row runs [[y, x_first, x_last], ...] of the z10 tiles that touch geom (WGS84), plus [ring] tiles all around
    (the border buffer: at least one whole tile, about 22-27 km in Europe), y then x ascending."""
    geom = shapely.make_valid(geom)
    shapely.prepare(geom)
    west, south, east, north = geom.bounds
    xs = range(tile_x(west), tile_x(east) + 1)
    touched = set()
    for y in range(tile_y(north), tile_y(south) + 1):
        hits = shapely.intersects(geom, [shapely.box(lon_of(x), lat_of(y + 1), lon_of(x + 1), lat_of(y)) for x in xs])
        touched.update((x, y) for x, hit in zip(xs, hits) if hit)
    ringed = {((x + dx) % N, y + dy) for x, y in touched for dx in range(-ring, ring + 1) for dy in range(-ring, ring + 1)
             if 0 <= y + dy < N}
    runs = []
    for x, y in sorted(ringed, key=lambda t: (t[1], t[0])):
        if runs and runs[-1][0] == y and runs[-1][2] == x - 1:
            runs[-1][2] = x
        else:
            runs.append([y, x, x])
    return runs


def cover_tiles(runs):
    return [(x, y) for y, x0, x1 in runs for x in range(x0, x1 + 1)]


def bbox(geom):
    w, s, e, n = bounds(geom)
    return [math.floor(w * 1e4) / 1e4, math.floor(s * 1e4) / 1e4, math.ceil(e * 1e4) / 1e4, math.ceil(n * 1e4) / 1e4]


def cover_box(geom, ring=1):
    """z10 tile rectangle of geom's bounds plus [ring] tiles all around, as "x_first,y_first,x_last,y_last" (inclusive,
    XYZ, y down). One short string, so nearby small areas with the same box share one value in a tile (degrees with 4
    decimals cost +13.9 % tile bytes, this +2.8 %; measured on data-20261215-20, vault decision "2026-12-18 Park packs
    read a cover box from the tiles")."""
    w, s, e, n = bounds(geom)
    x0, x1 = tile_x(w) - ring, tile_x(e) + ring + (N if w > e else 0)
    if x1 - x0 >= N - 1:  # all around the world
        x0, x1 = 0, N - 1
    return f"{x0 % N},{max(0, tile_y(n) - ring)},{x1 % N},{min(N - 1, tile_y(s) + ring)}"


def index(path):
    """{(z, x, y): {(offset, length)}}: tiles at z < 10 under their own key, deeper tiles under their z10 ancestor."""
    out = {}
    for tid, off, n in tiles(path):
        z, x, y = zxy(tid)
        if z > COVER_ZOOM:
            x, y, z = x >> (z - COVER_ZOOM), y >> (z - COVER_ZOOM), COVER_ZOOM
        out.setdefault((z, x, y), set()).add((off, n))
    return out


def cover_bytes(idx, runs):
    keys = {(z, x >> (COVER_ZOOM - z), y >> (COVER_ZOOM - z)) for x, y in cover_tiles(runs) for z in range(COVER_ZOOM + 1)}
    return sum(n for _, n in set().union(*(idx.get(k, ()) for k in keys)))
