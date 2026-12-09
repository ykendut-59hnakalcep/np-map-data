"""Merge per-region GeoJSONSeq files into one, exactly one feature per osm_id.

Geofabrik extracts overlap at country borders: ways and multipolygons that cross a border are complete (identical)
in both extracts, so for areas any copy is right (the longest line = most vertices is kept). Route relations only
hold the ways inside each extract, so line copies are united and merged into one geometry.

Usage: merge_features.py OUT IN [IN ...]
"""
import json, sys
from collections import Counter

import shapely
import shapely.geometry


def merge(copies):
    """copies: JSON lines of one osm_id. Returns one JSON line."""
    feats = [json.loads(c) for c in copies]
    if all(f["geometry"]["type"] in ("LineString", "MultiLineString") for f in feats):
        g = shapely.line_merge(shapely.unary_union([shapely.geometry.shape(f["geometry"]) for f in feats]))
        feats[0]["geometry"] = shapely.geometry.mapping(g)
        return json.dumps(feats[0], ensure_ascii=False)
    return max(copies, key=len)


def main(out, inputs):
    count = Counter()
    for p in inputs:
        with open(p, encoding="utf-8") as f:
            for line in f:
                count[json.loads(line)["properties"]["osm_id"]] += 1
    dups, written = {}, 0
    with open(out, "w", encoding="utf-8") as o:
        for p in inputs:
            with open(p, encoding="utf-8") as f:
                for line in f:
                    line = line.rstrip("\n")
                    osm_id = json.loads(line)["properties"]["osm_id"]
                    if count[osm_id] == 1:
                        o.write(line + "\n"); written += 1
                    else:
                        dups.setdefault(osm_id, []).append(line)
        for copies in dups.values():  # insertion order: same input gives the same output
            o.write(merge(copies) + "\n"); written += 1
    # Check: one feature per osm_id
    assert written == len(count), f"wrote {written} features for {len(count)} osm_ids"
    print(f"{out}: {written} features from {sum(count.values())} ({len(dups)} osm_ids in more than one region merged)",
          file=sys.stderr)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2:])
