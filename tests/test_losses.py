"""scripts/check_losses.py through its command line: which losses stop a build. Usage: test_losses.py DIR"""
import json, subprocess, sys
from pathlib import Path

work = Path(sys.argv[1])
area = lambda i, name, km2: {"osm_id": i, "name": name, "category": "II", "area_km2": km2}
old = {"countries": [
    {"iso": "RO", "largest": [area("r1", "Delta", 4525.0)],
     "subdivisions": [{"largest": [area("r1", "Delta", 4525.0), area("r2", None, 170.0), area("r3", "Small", 99.9)]}]},
    {"iso": "XX", "largest": [area("r9", "Country not built", 500.0)], "subdivisions": []}]}
(work / "losses-old.json").write_text(json.dumps(old), encoding="utf-8")


def run(areas, allow=""):
    """(exit code, output) for a build with these (osm_id, name, km2) areas."""
    with open(work / "losses-new.txt", "w", encoding="utf-8") as f:
        for i, name, km2 in [("r5", "Other", 10), *areas]:
            f.write(json.dumps({"properties": {"osm_id": i, "area_km2": km2, "countries": "HU,RO", **({"name": name} if name else {})}}) + "\n")
    r = subprocess.run([sys.executable, "scripts/check_losses.py", work / "losses-old.json", work / "losses-new.txt", "--allow", allow],
                       capture_output=True, text=True, encoding="utf-8")
    return r.returncode, r.stdout + r.stderr


DELTA, NAMELESS = ("r1", "Delta", 4500), ("r2", None, 170)
code, text = run([DELTA, NAMELESS])
assert code == 0 and "3 areas" in text and "0 lost" in text, text  # r3 is too small; r9 is watched, but XX is not in this build
assert run([("w7", "Delta", 4400), NAMELESS])[0] == 0  # mapped again as another object with the same name
code, text = run([NAMELESS])
assert code == 1 and "::error::RO: Delta (r1, 4,525 km2)" in text, text
assert run([("r1", "Delta", 2000), NAMELESS])[0] == 1  # less than half left
code, text = run([DELTA])
assert code == 1 and "area without a name (r2" in text, text
code, text = run([], "r1")
assert code == 1 and "::warning::RO: Delta" in text and "::error::RO: area without" in text, text
assert run([], "r1, r2")[0] == 0 and run([], "all")[0] == 0
print("lost areas: ok")
