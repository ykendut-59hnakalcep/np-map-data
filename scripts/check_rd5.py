"""Checks BRouter rd5 files and test routes; prints Markdown (rd5 sizes per 1-degree cell, routes) for the job summary.

usage: python scripts/check_rd5.py <segments-dir> <lookups.dat> <bef-dir> <expected rd5 names, comma-separated, "" = none>
           [<route.gpx> <min ascent m>]...
       python scripts/check_rd5.py --stubs <segments-dir> <bef-dir> [<expected rd5 names, comma-separated>]
           (prints the rd5 names that are not released, see stubs())
An rd5 file must have 1" elevation (type 1) when it is expected or when a .bef raster exists for its 5-degree square.
Exits non-zero when a check fails.
"""
import re
import struct
import sys
from pathlib import Path

TRAILER = 8 + 4 + 25 * 4 + 1  # creation time, index CRC, 25 cell CRCs, elevation type (WayLinker / PhysicalFile)


def read_rd5(path):
    """Lookup "version.minor" (entry 1 holds the minor version, entries 0 and 2-24 the version: WayLinker.compileFileIndex),
    25 cell sizes (index = lon offset * 5 + lat offset), elevation type (1 = 1", 3 = 3")."""
    with open(path, "rb") as f:
        entries = struct.unpack(">25Q", f.read(200))
        ends = [e & 0xFFFFFFFFFFFF for e in entries]
        f.seek(ends[24])
        tail = f.read(TRAILER + 1)
    versions = {e >> 48 for i, e in enumerate(entries) if i != 1}
    assert len(versions) == 1, f"{path.name}: mixed lookup versions {versions}"
    sizes = [end - start for start, end in zip([200] + ends[:-1], ends)]
    assert min(sizes) >= 0, f"{path.name}: index not ascending"
    assert len(tail) == TRAILER, f"{path.name}: trailer is {len(tail)} bytes, expected {TRAILER}"
    return f"{versions.pop()}.{entries[1] >> 48}", sizes, tail[-1]


def cell_name(rd5_name, i):
    """E15_N45.rd5, index 7 -> E16_N47 (south-west corner of the 1-degree cell)."""
    m = re.fullmatch(r"([EW])(\d+)_([NS])(\d+)\.rd5", rd5_name)
    lon = (1 if m[1] == "E" else -1) * int(m[2]) + i // 5
    lat = (1 if m[3] == "N" else -1) * int(m[4]) + i % 5
    return f"{'E' if lon >= 0 else 'W'}{abs(lon)}_{'N' if lat >= 0 else 'S'}{abs(lat)}"


def bef_name(rd5_name):
    """.bef raster BRouter's PosUnifier reads for the 5-degree square of an rd5 file (srtmForNode, genFilenameXY)."""
    m = re.fullmatch(r"([EW])(\d+)_([NS])(\d+)\.rd5", rd5_name)
    lon = (1 if m[1] == "E" else -1) * int(m[2])
    lat = (1 if m[3] == "N" else -1) * int(m[4])
    x, y = f"0{(lon + 180) // 5 + 1}"[-2:], f"0{(60 - lat) // 5}"[-2:]  # last two characters, as Java substring
    return f"srtm_{x}_{y}.bef"


def stubs(names, bef_names, expected=()):
    """rd5 names without a .bef raster for their 5-degree square (outside the DEM tiles of the extracts' bboxes, elevation
    type 3) and, when an expected list is given, every name not in it: a square inside a country's bbox but without its
    land (E5_N55-E20_N55: Germany's bbox reaches 55 N, only Danish/Swedish ferry and buffer pieces) has a .bef, so only
    the list catches it. All are ferry and buffer fragments; scripts/build_rd5.sh moves them out: never published, the
    app gets 404. An empty list = .bef rule only (dry runs of other country sets)."""
    return sorted(n for n in names if bef_name(n) not in bef_names or (expected and n not in expected))


def route_stats(gpx_text):
    """(length m, filtered ascent m, number of track points, elevations) from a BRouter GPX."""
    m = re.search(r"track-length = (\d+) filtered ascend = (-?\d+)", gpx_text)
    assert m, "no route in the GPX (BRouter prints its error to the log, not the exit code)"
    eles = [float(e) for e in re.findall(r"<trkpt[^>]*>\s*<ele>([-\d.]+)</ele>", gpx_text)]
    return int(m[1]), int(m[2]), gpx_text.count("<trkpt"), eles


assert cell_name("E15_N45.rd5", 7) == "E16_N47"
assert cell_name("W5_S10.rd5", 0) == "W5_S10"
assert bef_name("E15_N45.rd5") == "srtm_40_03.bef" and bef_name("E20_N45.rd5") == "srtm_41_03.bef"  # HU run
assert bef_name("E5_N50.rd5") == "srtm_38_02.bef" and bef_name("E15_N35.rd5") == "srtm_40_05.bef"
assert bef_name("W5_N60.rd5") == "srtm_36_00.bef"
assert stubs(["E15_N45.rd5", "E15_N35.rd5", "E40_N40.rd5"], {"srtm_40_03.bef"}) == ["E15_N35.rd5", "E40_N40.rd5"]
# E15_N55 has a .bef (as with Germany's bbox), so only the list makes it a stub; an expected name without a .bef still
# goes (check_rd5 main then fails on it as missing)
assert stubs(["E15_N50.rd5", "E15_N55.rd5"], {"srtm_40_02.bef", "srtm_40_01.bef"}) == []
assert stubs(["E15_N50.rd5", "E15_N55.rd5", "E15_N35.rd5"], {"srtm_40_02.bef", "srtm_40_01.bef"},
             {"E15_N50.rd5", "E15_N35.rd5"}) == ["E15_N35.rd5", "E15_N55.rd5"]
assert route_stats('<!-- track-length = 100 filtered ascend = 5 plain-ascend = 3 cost=1 -->'
                   '<trkpt lon="1" lat="2"><ele>10.5</ele></trkpt><trkpt lon="1" lat="3"></trkpt>') == (100, 5, 2, [10.5])

if __name__ == "__main__" and sys.argv[1:2] == ["--stubs"]:  # check_rd5.py --stubs <segments> <bef> [<expected>]: one name per line
    seg_dir, bef_dir = Path(sys.argv[2]), Path(sys.argv[3])
    expected = set(filter(None, (sys.argv[4] if len(sys.argv) > 4 else "").split(",")))
    for name in stubs([f.name for f in seg_dir.glob("*.rd5")], {f.name for f in bef_dir.glob("*.bef")}, expected):
        print(name)  # nothing at all when there is no stub: an empty line would make build_rd5.sh move segments/ itself
elif __name__ == "__main__":
    seg_dir, lookups, bef_dir, expected, routes = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), sys.argv[4], sys.argv[5:]
    assert len(routes) % 2 == 0, "routes come as pairs: <route.gpx> <min ascent m>"
    text = Path(lookups).read_text()
    lookup_version = f'{re.search(r"---lookupversion:(\d+)", text)[1]}.{re.search(r"---minorversion:(\d+)", text)[1]}'
    files = sorted(seg_dir.glob("*.rd5"))
    assert files, f"no rd5 file in {seg_dir}"
    expected = set(filter(None, expected.split(",")))
    missing = expected - {f.name for f in files}
    assert not missing, f"missing rd5 files: {sorted(missing)}"

    print("| rd5 | bytes | lookup version | elevation type (1 = 1″ .bef; 3 = no 1″ .bef for the square, nodes without elevation) | cells with data (bytes) |\n|---|---|---|---|---|")
    for f in files:
        version, sizes, elevation_type = read_rd5(f)
        assert version == lookup_version, f"{f.name}: lookup version {version}, lookups.dat {lookup_version}"
        # Squares without a .bef (outside the DEM tiles: ferry and buffer stubs of the extracts, e.g. E15_N35) get type 3
        has_bef = (bef_dir / bef_name(f.name)).exists()
        assert elevation_type == 1 or not (has_bef or f.name in expected), \
            f"{f.name}: elevation type {elevation_type}, expected 1 ({bef_name(f.name)} {'exists' if has_bef else 'missing'})"
        cells = ", ".join(f"{cell_name(f.name, i)} {s:,}" for i, s in enumerate(sizes) if s)
        assert cells, f"{f.name}: every cell is empty"
        print(f"| {f.name} | {f.stat().st_size:,} | {version} | {elevation_type} | {cells} |")

    total_cells = sum(1 for f in files for s in read_rd5(f)[1] if s)
    print(f"\n{len(files)} rd5 files, {sum(f.stat().st_size for f in files):,} bytes, {total_cells} cells with data")

    if routes:
        print("\n| Test route (trekking) | length (m) | filtered ascent (m) | points | elevation (m) |\n|---|---|---|---|---|")
    for gpx, min_ascent in zip(routes[::2], map(int, routes[1::2])):
        length, ascent, points, eles = route_stats(Path(gpx).read_text())
        assert points > 10 and len(eles) == points, f"{gpx}: {points} track points, {len(eles)} with elevation"
        assert ascent >= min_ascent, f"{gpx}: filtered ascent {ascent} m < {min_ascent} m: elevation missing or wrong?"
        print(f"| {Path(gpx).stem} | {length:,} | {ascent} | {points} | {min(eles):.0f}-{max(eles):.0f} |")
