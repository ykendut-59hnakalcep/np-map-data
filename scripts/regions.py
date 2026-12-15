"""Regions file helpers (vault "Offline packs", section "Regions file", schema_version 1).

cover(geom)            z10 tiles touching a WGS84 polygon, as row runs [[y, x_first, x_last], ...] (inclusive)
cover_tiles(runs)      the runs back to (x, y) tiles
bbox(geom)             [west, south, east, north], rounded outward to 4 decimals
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


def cover(geom):
    """Row runs [[y, x_first, x_last], ...] of the z10 tiles that touch geom (WGS84), y then x ascending. The tile
    size (about 25 km) is the border buffer."""
    geom = shapely.make_valid(geom)
    shapely.prepare(geom)
    west, south, east, north = geom.bounds
    xs = range(tile_x(west), tile_x(east) + 1)
    runs = []
    for y in range(tile_y(north), tile_y(south) + 1):
        hits = shapely.intersects(geom, [shapely.box(lon_of(x), lat_of(y + 1), lon_of(x + 1), lat_of(y)) for x in xs])
        for x, hit in zip(xs, hits):
            if not hit:
                continue
            if runs and runs[-1][0] == y and runs[-1][2] == x - 1:
                runs[-1][2] = x
            else:
                runs.append([y, x, x])
    return runs


def cover_tiles(runs):
    return [(x, y) for y, x0, x1 in runs for x in range(x0, x1 + 1)]


def bbox(geom):
    w, s, e, n = geom.bounds
    return [math.floor(w * 1e4) / 1e4, math.floor(s * 1e4) / 1e4, math.ceil(e * 1e4) / 1e4, math.ceil(n * 1e4) / 1e4]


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
