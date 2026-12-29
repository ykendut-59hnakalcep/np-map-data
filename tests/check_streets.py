"""Check the street files built from tests/make_street_fixture.py (synthetic data). Usage: check_streets.py WORK_DIR BUILD

Expects WORK/streets-HU-<BUILD>.sqlite.gz and WORK/streets-XX-<BUILD>.sqlite.gz (scripts/street_index.py).
"""
import json, os, sqlite3, sys, tempfile

from search_query import SEARCH_SQL, hits, open_gz  # first: puts scripts/ on the path
from search_index import DDL

# The rows have no OSM id: the fixture's way is known by the point, the middle of the way (degrees x 1e6)
WAYS = {(19507500, 47500000): "w7", (19500500, 47681000): "w9", (20510000, 47501000): "w10", (19640500, 47500000): "w11",
        (19360500, 47500000): "w12", (19110000, 47100000): "w14", (19502500, 47501000): "w15", (20995000, 47500000): "w19",
        (21505000, 47500000): "w20", (19110000, 47250000): "w21"}


def way(row):
    return WAYS.get((row["lon"], row["lat"]), (row["lon"], row["lat"]))


work, build = sys.argv[1:]
with tempfile.TemporaryDirectory() as tmp:
    con = open_gz(os.path.join(work, f"streets-HU-{build}.sqlite.gz"), os.path.join(tmp, "HU.sqlite"))
    # The contract of the search files: version, meta, column names of places and keys in the same order
    assert con.execute("PRAGMA user_version").fetchone()[0] == 1
    assert dict(con.execute("SELECT key, value FROM meta").fetchall()) == {"schema": "1", "build": build, "country": "HU"}
    search = sqlite3.connect(":memory:")
    search.executescript(DDL)
    for table in ("places", "keys"):
        want = [r[1] for r in search.execute(f"PRAGMA table_info({table})")]
        assert [r["name"] for r in con.execute(f"PRAGMA table_info({table})")] == ["rowid", *want], table
    ddl = " ".join(r[0] for r in con.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL"))
    assert "fts4" in ddl and "fts5" not in ddl.lower() and "STRICT" not in ddl and "GENERATED" not in ddl.upper(), ddl
    # The views are flattened: the query looks rows up by id, no table scan and no copy of a view
    plan = [r["detail"] for r in con.execute("EXPLAIN QUERY PLAN " + SEARCH_SQL, {"q": "a", "n": "1", "m": "a*"})]
    assert sum(d.startswith("SEARCH") for d in plan) == 5 and all(
        d.startswith("SEARCH") or "VIRTUAL TABLE" in d or "TEMP B-TREE" in d for d in plan), plan

    rows = {way(r): dict(r) for r in con.execute("SELECT * FROM places")}
    assert sorted(rows, key=str) == ["w10", "w11", "w12", "w14", "w15", "w19", "w21", "w7", "w9"], sorted(rows, key=str)
    assert {(r["kind"], r["osm"]) for r in rows.values()} == {(200, "")}

    h = hits(con, "fo utca")  # the bare name is an exact match everywhere; the larger place first
    assert [(way(x), x["tier"], x["importance"]) for x in h] == [("w7", 0, 82), ("w10", 0, 57), ("w9", 0, 30)], h
    # Three ways, one row: middle of the way nearest to the middle of the bbox (19.5-19.514), rounded outward to 1e-4 degrees
    a = h[0]
    assert (a["name"], a["name_de"], a["sub"], a["extra"]) == ("Fő utca", "Hauptstraße", "HU-AA", '{"place":"Nagyváros"}'), a
    assert (a["lon"], a["lat"]) == (19507500, 47500000), a
    assert a["w"] in (19499900, 19500000, 19499500) and a["e"] in (19514000, 19514100, 19514500) and a["s"] <= a["lat"] <= a["n"], a
    # the settlement comes from the nearest village in the city's boundary ("in"), else from the nearest node
    assert [json.loads(x["extra"]) for x in h[1:]] == [{"place": "Távol"}, {"place": "Kisfalu", "in": "Nagyváros"}], h
    assert h[1]["w"] is not None and h[2]["w"] is h[2]["n"] is None  # 1.5 km; 75 m: no bbox
    # the settlement narrows the query: a word match, not part of the key
    assert [(way(x), x["tier"]) for x in hits(con, "fő utca nagyváros")] == [("w7", 2), ("w9", 2)]
    assert [way(x) for x in hits(con, "fo utca kisf")] == ["w9"] and [way(x) for x in hits(con, "tavol fo")] == ["w10"]
    # further names of a street: same row, own tier
    assert [(way(x), x["tier"], x["name"]) for x in hits(con, "hauptstrasse")] == [("w7", 0, "Fő utca")]
    assert [(way(x), x["tier"]) for x in hits(con, "vasar")] == [("w7", 1)] and [way(x) for x in hits(con, "regi ut nagyvaros")] == ["w7"]
    # two streets of one name in the city: told apart by the suburb
    assert {way(x): x["extra"] for x in hits(con, "rákóczi")} == {
        "w11": '{"place":"Nagyváros","part":"Kelet"}', "w12": '{"place":"Nagyváros","part":"Nyugat"}'}
    assert [way(x) for x in hits(con, "rakoczi kelet")] == ["w11"]
    assert (rows["w14"]["extra"], rows["w14"]["sub"], rows["w14"]["importance"]) == (None, None, 30), rows["w14"]
    assert (rows["w21"]["extra"], rows["w21"]["sub"]) == (None, "HU-AA"), "the city owns its own boundary, not the county of its name"
    assert [way(x) for x in hits(con, "donáti lépcső")] == ["w15"]
    assert all(hits(con, q) == [] for q in ("maganyos", "raktar", "m1", "tul")), "left out"
    con.close()
    con = open_gz(os.path.join(work, f"streets-XX-{build}.sqlite.gz"), os.path.join(tmp, "XX.sqlite"))
    # a street over the border is in one file only, the one its middle lies in
    assert [(way(r), r["name"]) for r in con.execute("SELECT * FROM places")] == [("w20", "Túl utca")]
    con.close()
print("street files OK")
