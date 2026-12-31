"""trial_europe.sh on copies of the fixture (tests/make_fixture.py): check_trial.py FIXTURE.osm; run in a copy of the repo.
HU in one job; AT, PT (cut into two overlapping extracts) and a broken SK file in another; LU's job is lost."""
import json, os, subprocess, sys, tarfile, time

import osmium

with open(sys.argv[1], encoding="utf-8") as f:
    fixture = f.read()
os.makedirs("pbf")
# the fixture has a coast in every country
with open("config/regions.json", encoding="utf-8") as f:
    config = json.load(f)
for region in config["regions"]:
    region.pop("coastline", None)
with open("config/regions.json", "w", encoding="utf-8") as f:
    json.dump(config, f)
for iso, names in (("HU", ["hungary"]), ("AT", ["austria"]), ("PT", ["portugal", "azores"])):
    with open(f"{iso}.osm", "w", encoding="utf-8") as f:
        f.write(fixture.replace('"HU', f'"{iso}'))
    for part, name in enumerate(names):
        with osmium.SimpleWriter(f"pbf/{name}.osm.pbf") as w:
            for n, o in enumerate(osmium.FileProcessor(f"{iso}.osm")):
                if len(names) == 1 or n % 3 in (part, 2):
                    w.add(o)
with open("pbf/slovakia.osm.pbf", "w") as f:
    f.write("not an extract")
env = {**os.environ, "JOB_START": str(int(time.time())), "DATE": "000000", "USER_AGENT": "none"}
sh = lambda *args: subprocess.run(["bash", "scripts/trial_europe.sh", *args], env=env, capture_output=True, text=True)
for part, isos in ((1, "HU"), (2, "AT SK PT")):
    r = sh("countries", isos, f"part-{part}.tar.xz")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not os.listdir("pbf") if part == 2 else True, os.listdir("pbf")
names = tarfile.open("part-2.tar.xz").getnames()
assert "work/AT-stats.json" in names and "measure/SK-steps.jsonl" in names and not any("SK-" in n for n in names if n.startswith("work")), names
assert not any("cycling" in n or "search" in n for n in names), names
r = sh("merge", "HU AT SK PT LU", "part-1.tar.xz", "part-2.tar.xz")
assert r.returncode == 0, r.stdout + r.stderr
t = json.load(open("measure/trial.json", encoding="utf-8"))
rows = {c["iso"]: c for c in t["countries"]}
same = lambda iso: {k: v for k, v in rows[iso].items() if k not in ("iso", "seconds", "peak_mib", "warnings", "look_at")}
assert sorted(rows) == ["AT", "HU", "PT"] and same("AT") == same("HU") == same("PT"), rows
assert (rows["HU"]["areas"], rows["HU"]["units"], rows["HU"]["sea_percent"]) == (3, 2, 5.0), rows["HU"]
assert [m[:2] for m in t["missing"]] == ["SK", "LU"], t["missing"]
assert '"PT": ["PT-AA", "PT-BB"]' in t["notes"] and any("units missing" in n for n in t["notes"]), t["notes"]
assert set(t["tiles"]) == {"protected-areas-released", "protected-areas-trial", "routes-trial"}, t["tiles"].keys()
features = [json.loads(line)["properties"] for line in open("work/all.geojsonseq", encoding="utf-8")]
assert len(features) == 4 and sum(p.get("countries") == "AT,HU,PT" for p in features) == 3, features
overlaps = open("measure/overlaps.md", encoding="utf-8").read()
assert all(f"| {pair} |" in overlaps for pair in ("AT HU", "AT PT", "HU PT")), overlaps
# the workflow's plan
for tag, ok in (("trial-europe-1", True), ("trial-europe-MT-LU-2", True), ("trial-europe-from18-3", True), ("trial-europe-MT", False), ("trial-europe-XX-1", False)):
    r = subprocess.run([sys.executable, "scripts/trial_europe.py", "plan", tag, "r.txt"], capture_output=True, text=True)
    assert (r.returncode == 0) == ok, (tag, r.stdout, r.stderr)
    if tag.endswith("LU-2"):
        assert r.stdout.splitlines()[-1] == "isos=LU MT" and open("r.txt").read() == "- europe/luxembourg\n- europe/malta\n", r.stdout
print("trial ok")
