"""Print file size, and tile count and tile sizes per zoom of a PMTiles v3 file (stdlib only): total, average, p95 and
largest tile with z/x/y.

Usage: tile_stats.py FILE.pmtiles [...]
       tile_stats.py --complete FILE.pmtiles   fails when tippecanoe dropped features or detail to keep a tile under its
                                               500 KB limit (it only warns), so such a file is never published
Sizes are the stored (compressed) tile bytes, i.e. what the app downloads per tile. A tile shared by several tile ids
(run length) is counted once per id.
"""
import gzip, json, math, os, struct, sys

WARN_BYTES = 485_000  # GitHub warning before the limit stops the build


def varints(buf):
    pos = 0
    while pos < len(buf):
        v = shift = 0
        while True:
            b = buf[pos]; pos += 1
            v |= (b & 0x7F) << shift; shift += 7
            if b < 0x80:
                break
        yield v


def entries(f, h, offset, length):
    f.seek(offset)
    raw = f.read(length)
    it = varints(gzip.decompress(raw) if h["icomp"] == 2 else raw)
    n = next(it)
    ids, tid = [], 0
    for _ in range(n):
        tid += next(it); ids.append(tid)
    runs = [next(it) for _ in range(n)]
    lens = [next(it) for _ in range(n)]
    offs = []
    for i in range(n):
        o = next(it)  # 0 = right after the previous entry, else offset + 1
        offs.append(offs[i - 1] + lens[i - 1] if o == 0 and i > 0 else o - 1)
    for i in range(n):
        if runs[i] == 0:  # leaf directory, offset relative to the leaf section
            yield from entries(f, h, h["leaf_off"] + offs[i], lens[i])
        else:
            for k in range(runs[i]):
                yield ids[i] + k, offs[i], lens[i]  # offset in the tile data section


def zxy(tile_id):
    z, acc = 0, 0
    while acc + 4 ** z <= tile_id:
        acc += 4 ** z; z += 1
    d, n, x, y = tile_id - acc, 2 ** z, 0, 0
    s = 1
    while s < n:  # Hilbert curve index -> x, y
        rx = 1 & (d // 2); ry = 1 & (d ^ rx)
        if ry == 0:
            if rx == 1:
                x, y = s - 1 - x, s - 1 - y
            x, y = y, x
        x += s * rx; y += s * ry; d //= 4; s *= 2
    return z, x, y


def tiles(path):
    """(tile id, offset, length) of every tile id of a PMTiles v3 file; identical tiles share the offset."""
    with open(path, "rb") as f:
        b = f.read(127)
        assert b[:7] == b"PMTiles" and b[7] == 3, "not PMTiles v3"
        assert b[97] in (1, 2), f"internal compression {b[97]} not supported"  # 1 none, 2 gzip
        root_off, root_len, _, _, leaf_off = struct.unpack_from("<5Q", b, 8)
        yield from entries(f, {"leaf_off": leaf_off, "icomp": b[97]}, root_off, root_len)


def pmtiles_metadata(path):
    """JSON metadata of a PMTiles v3 file (gzip or uncompressed)."""
    with open(path, "rb") as f:
        head = f.read(127)
        assert head[:7] == b"PMTiles" and head[7] == 3, f"{path}: not PMTiles v3"
        meta_off, meta_len = struct.unpack_from("<2Q", head, 24)
        f.seek(meta_off)
        raw = f.read(meta_len)
    return json.loads(gzip.decompress(raw) if head[97] == 2 else raw)


def check_complete(path):
    """Exits when tippecanoe had to shrink a tile: its metadata "strategies" lists per zoom what it did. tiny_polygons
    (areas below a pixel drawn as one) is normal at low zooms; anything else means lost features or detail."""
    strategies = pmtiles_metadata(path).get("strategies")
    if not strategies:  # a tippecanoe that no longer writes them would make this check pass blindly
        sys.exit(f"{path}: no tippecanoe strategies in the metadata, cannot tell whether features were dropped")
    lost = {f"z{z}": s for z, s in enumerate(strategies) if set(s) - {"tiny_polygons"}}
    if lost:
        sys.exit(f"{path}: tiles over the size limit, features or detail lost: {lost}")
    size = max(n for _, _, n in tiles(path))
    print(f"{path}: no features dropped, largest tile {size:,} bytes")
    if size > WARN_BYTES:
        print(f"::warning::{path}: largest tile {size:,} bytes is near the 500,000 byte limit (vault decision \"2026-12-29 Park size and links in the tiles\")")


def stats(path):
    per = {}  # zoom -> [tiles, bytes, (largest, "z/x/y"), [sizes]]
    for tid, _, n in tiles(path):
        z, x, y = zxy(tid)
        c = per.setdefault(z, [0, 0, (0, None), []])
        c[0] += 1; c[1] += n; c[3].append(n)
        if n > c[2][0]:
            c[2] = (n, f"{z}/{x}/{y}")
    count, total = sum(c[0] for c in per.values()), sum(c[1] for c in per.values())
    print(f"{path}: {os.path.getsize(path):,} bytes, {count:,} tiles, {total:,} tile bytes")
    for z in sorted(per):
        cnt, tot, (mx, at), sizes = per[z]
        p95 = sorted(sizes)[math.ceil(0.95 * cnt) - 1]
        print(f"  z{z:<2} {cnt:>7} tiles  total {tot / 2**20:8.1f} MiB  avg {tot / cnt / 1024:7.1f} KiB  "
              f"p95 {p95 / 1024:7.1f} KiB  max {mx / 1024:7.1f} KiB at {at}")
    return per


if __name__ == "__main__":
    if sys.argv[1:2] == ["--complete"]:
        check_complete(sys.argv[2])
        sys.exit()
    for p in sys.argv[1:]:
        stats(p)
