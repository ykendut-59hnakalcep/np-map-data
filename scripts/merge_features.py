"""Merge per-region protected-area (or bike lane) GeoJSONSeq files into one, exactly one feature per osm_id.

Geofabrik extracts overlap at country borders: ways and multipolygons that cross a border are complete (identical)
in both extracts, so any copy is right (the longest line = most vertices is kept). Only countries (protected areas) differs:
the kept copy gets the codes of all copies, "HU,SK" in alphabetical order. Routes are merged by
route_segments.py.

Usage: merge_features.py OUT IN [IN ...]
"""
import json, sys
from collections import Counter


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
            line = max(copies, key=len)
            codes = {c for copy in copies for c in json.loads(copy)["properties"].get("countries", "").split(",") if c}
            if codes:
                feature = json.loads(line)
                feature["properties"]["countries"] = ",".join(sorted(codes))
                line = json.dumps(feature, ensure_ascii=False)
            o.write(line + "\n"); written += 1
    # Check: one feature per osm_id
    assert written == len(count), f"wrote {written} features for {len(count)} osm_ids"
    print(f"{out}: {written} features from {sum(count.values())} ({len(dups)} osm_ids in more than one region merged)",
          file=sys.stderr)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2:])
