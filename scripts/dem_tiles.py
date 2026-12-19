"""Print the 1-degree elevation tile names (N47E019 = lat 47..48, lon 19..20) that cover the bounding box in a
PBF header, one per line. scripts/build_rd5.sh converts these Copernicus GLO-30 tiles to .hgt for BRouter.

usage: python scripts/dem_tiles.py <extract.osm.pbf>
"""
import math
import sys

import osmium


def tile_names(west, south, east, north):
    """BRouter's .hgt names (ElevationRasterTileConverter.formatLat/formatLon) of every 1-degree tile the box touches."""
    names = []
    for lat in range(math.floor(south), math.floor(north) + 1):
        for lon in range(math.floor(west), math.floor(east) + 1):
            names.append(f"{'N' if lat >= 0 else 'S'}{abs(lat):02d}{'E' if lon >= 0 else 'W'}{abs(lon):03d}")
    return names


assert tile_names(18.2, 47.1, 19.5, 47.9) == ["N47E018", "N47E019"]
assert tile_names(-0.5, -0.5, 0.5, 0.5) == ["S01W001", "S01E000", "N00W001", "N00E000"]

if __name__ == "__main__":
    reader = osmium.io.Reader(sys.argv[1], osmium.osm.osm_entity_bits.NOTHING)
    box = reader.header().box()
    reader.close()
    if not box.valid():
        sys.exit(f"{sys.argv[1]}: no bounding box in the PBF header")
    bl, tr = box.bottom_left, box.top_right
    print(f"bbox {bl.lon} {bl.lat} {tr.lon} {tr.lat}", file=sys.stderr)
    print("\n".join(tile_names(bl.lon, bl.lat, tr.lon, tr.lat)))
