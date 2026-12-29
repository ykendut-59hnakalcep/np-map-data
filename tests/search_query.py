"""The app's search query on a gzipped search or street file, shared by check_fixture.py and check_streets.py.

SEARCH_SQL is a copy of the app's query (np-map data/search/SearchRules.kt, vault "71 - Search" §4.2): change both together.
Bound as the app binds it (framework rawQuery: strings only), so :n is text here too.
"""
import gzip, os, shutil, sqlite3, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
from search_fold import fold  # noqa: E402

SEARCH_SQL = """
SELECT p.rowid, p.*, MIN(CASE WHEN k.key = :q THEN 0
                              WHEN substr(k.key, 1, :n) = :q THEN 1 ELSE 2 END) AS tier
FROM keys_fts f JOIN keys k ON k.rowid = f.docid JOIN places p ON p.rowid = k.place
WHERE keys_fts MATCH :m
GROUP BY p.rowid ORDER BY tier, p.importance DESC LIMIT 100;
"""


def open_gz(gz, raw):
    """Unzips gz to raw and opens it read-only."""
    with gzip.open(gz, "rb") as fi, open(raw, "wb") as fo:
        shutil.copyfileobj(fi, fo)
    con = sqlite3.connect(f"file:{raw}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def hits(con, query):
    q = fold(query)
    return [dict(r) for r in con.execute(SEARCH_SQL, {"q": q, "n": str(len(q)), "m": " ".join(w + "*" for w in q.split())})]
