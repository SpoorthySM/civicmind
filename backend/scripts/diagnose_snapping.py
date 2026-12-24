"""Why did snapping match extra segments or miss some? Sorts every error by likely cause.

    python -m scripts.diagnose_snapping S001
"""
import json, sys
from collections import Counter
from sqlalchemy import text
from app.db import session_factory
from app.coordination.engine import latest_run_id

sid = sys.argv[1] if len(sys.argv) > 1 else "S001"
base = sys.argv[2] if len(sys.argv) > 2 else "data/scenarios"
truth = json.load(open(f"{base}/{sid}_truth.json"))
db = session_factory()()
run = latest_run_id(db, sid)
ref_id = dict(db.execute(text("SELECT reference, id FROM projects WHERE scenario_id=:s"), {"s": sid}).all())
got = {}
for pid, seg in db.execute(text("SELECT project_id, segment_id FROM project_segments WHERE run_id=:r"), {"r": run}).all():
    got.setdefault(pid, set()).add(seg)

SQL = text("""
SELECT s.length_m, s.highway,
  (SELECT min(ST_Distance(s.geom::geography, t.geom::geography)) FROM road_segments t WHERE t.id = ANY(:true)) AS dist,
  (SELECT bool_or(t.name IS NOT NULL AND t.name = s.name) FROM road_segments t
     WHERE t.id = ANY(:true) AND ST_DWithin(s.geom::geography, t.geom::geography, 40)) AS same_name_near,
  degrees(ST_Azimuth(ST_StartPoint(s.geom), ST_EndPoint(s.geom))) AS az,
  (SELECT array_agg(degrees(ST_Azimuth(ST_StartPoint(t.geom), ST_EndPoint(t.geom))))
     FROM road_segments t WHERE t.id = ANY(:true) AND ST_DWithin(s.geom::geography, t.geom::geography, 40)) AS near_az
FROM road_segments s WHERE s.id = :seg
""")
fp_cat, fn_len, hw = Counter(), Counter(), Counter()
n_fp = n_fn = 0
for ref, info in truth["projects"].items():
    true = set(info["segment_ids"]); g = got.get(ref_id[ref], set())
    for seg in g - true:
        n_fp += 1
        length, highway, dist, same, az, near = db.execute(SQL, {"true": list(true), "seg": seg}).one()
        angle = None
        if az is not None and near:
            angle = min(min(abs(az - b) % 180, 180 - abs(az - b) % 180) for b in near if b is not None)
        hw[highway] += 1
        parallel = angle is not None and angle < 25
        if length < 30:
            cat = "short segment (<30 m)"
        elif parallel and dist is not None and dist < 1:
            cat = "continues past the route's end (same line)"
        elif parallel and same:
            cat = "parallel, same road name (other carriageway?)"
        elif parallel:
            cat = "parallel, different/no name (service or slip road?)"
        else:
            cat = "other"
        fp_cat[cat] += 1
    for seg in true - g:
        n_fn += 1
        length = db.scalar(text("SELECT length_m FROM road_segments WHERE id=:s"), {"s": seg})
        fn_len["<30 m" if length < 30 else "30-100 m" if length < 100 else ">100 m"] += 1

print(f"Run {run}: {n_fp} extra segments matched, {n_fn} true segments missed")
print("Extra matches by cause:", dict(fp_cat.most_common()))
print("Extra matches by road type:", dict(hw.most_common(6)))
print("Missed segments by length:", dict(fn_len))
seg_names = db.execute(text("SELECT count(*), count(DISTINCT name) FILTER (WHERE name IS NOT NULL), "
    "round(100.0*avg((length_m<30)::int),1) FROM road_segments")).one()
print(f"Network: {seg_names[0]} segments, {seg_names[2]}% shorter than 30 m")
