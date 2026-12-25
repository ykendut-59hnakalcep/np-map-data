"""Write a minimal synthetic BRouter rd5 file (index, one non-empty cell, trailer) for the publish.py routing test.

usage: python tests/make_rd5.py <out.rd5> [<lookup version>]   (default 11, minor version 3, as BRouter v1.7.11)
Layout as scripts/check_rd5.read_rd5 reads it: 25 big-endian longs (version << 48 | cell end; entry 1 holds the minor
version), the cells, then the trailer (creation time, index CRC, 25 cell CRCs, elevation type 1). CRCs are zero: only
the index layout is tested, not BRouter's reader.
"""
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from check_rd5 import TRAILER, read_rd5  # noqa: E402


def write_rd5(path, version=11, minor=3):
    cell = b"\x00" * 10  # cell 7 only
    ends = [200 + (len(cell) if i >= 7 else 0) for i in range(25)]
    entries = [((minor if i == 1 else version) << 48) | end for i, end in enumerate(ends)]
    Path(path).write_bytes(struct.pack(">25Q", *entries) + cell + b"\x00" * (TRAILER - 1) + b"\x01")


if __name__ == "__main__":
    out, lookup = Path(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 11
    out.parent.mkdir(parents=True, exist_ok=True)
    write_rd5(out, lookup)
    version, sizes, elevation_type = read_rd5(out)
    assert (version, sizes[7], sum(sizes), elevation_type) == (f"{lookup}.3", 10, 10, 1)
    print(f"{out}: rd5 lookup version {version}, {out.stat().st_size} bytes")
