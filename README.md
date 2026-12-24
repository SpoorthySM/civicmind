# CivicMind AI — backend (Phases 1 and 2)

Interdepartmental coordination of road works for Hyderabad, informed by citizen reports.
This is the Phase 1 foundation: the data layer, sign-in with roles, the road network,
and the synthetic scenario generator used to evaluate everything that comes later.

## What Phase 1 contains

| Part | Where | What it does |
|---|---|---|
| Schema | `backend/alembic/versions/0001_initial_schema.py` | Departments, users, road segments, projects, project↔segment links, complaints, audit log. PostGIS geometry with spatial indexes. |
| Append-only audit log | same migration | A database trigger refuses any `UPDATE`, `DELETE` or `TRUNCATE` on `audit_log`, so the record can't be edited, even by the app. |
| Auth and roles | `backend/app/routers/auth.py`, `admin.py`, `deps.py` | JWT sign-in, bcrypt passwords. Roles: `citizen`, `dept_official`, `dept_admin`, `system_admin`. Citizens sign up themselves; officials are created by an admin. Logins, failed logins, refused access and admin actions are all audited. |
| Road network | `backend/scripts/load_roads.py` | Loads real Hyderabad roads from OpenStreetMap (via OSMnx), or an offline demo grid. A two-way street is stored once. |
| Scenario generator | `backend/app/simulation/generator.py` | Creates realistic project schedules for all 7 departments with **planted** coordination opportunities, **hard negatives** (same road but months apart; same dates on the next road over; work that doesn't open the road) and **moratorium** cases, then labels every pair against a written definition. The output is the ground truth you score the coordination engine against. |
| Tests | `backend/tests/` | 46 tests (27 from Phase 1) against a real PostGIS database: schema, audit trigger, auth, role checks, generator correctness (checked against a brute-force pass over every pair), and the full scenario flow. |

## Run it (Docker: easiest)

You need Docker Desktop.

```bash
cp .env.example .env
# put a long random value in JWT_SECRET:
python -c "import secrets; print(secrets.token_urlsafe(48))"

docker compose up -d --build          # starts PostGIS and the API, runs migrations
docker compose exec api python -m scripts.seed --admin-email you@example.com   # asks for a password

# real roads: 3 km around Banjara Hills (needs internet, takes a minute or two)
docker compose exec api python -m scripts.load_roads --point 17.4126,78.4482 --dist 3000
#   or, offline:  docker compose exec api python -m scripts.load_roads --demo

docker compose exec api python -m scripts.generate_scenario --id S001 --projects 500 --seed 42
```

Open http://localhost:8000/docs for the interactive API. Use **Authorize** with your admin email and password.

The ground truth is written to `backend/data/scenarios/S001_truth.json`.

## Run it without Docker

You need Python 3.12+ and PostgreSQL 16 with PostGIS 3.

```bash
cd backend
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp ../.env.example .env                                   # fill in JWT_SECRET and DATABASE_URL
alembic upgrade head
python -m scripts.seed --admin-email you@example.com
python -m scripts.load_roads --point 17.4126,78.4482 --dist 3000
python -m scripts.generate_scenario --id S001 --projects 500 --seed 42
uvicorn app.main:app --reload
```

## Run the tests

The tests drop and recreate their own database each run, so point them at a **throwaway** one,
using a role that may create databases (the Docker `civicmind` user can):

```bash
cd backend
export TEST_DATABASE_URL=postgresql+psycopg://civicmind:civicmind@localhost:5432/civicmind_test
#   Windows PowerShell:  $env:TEST_DATABASE_URL="postgresql+psycopg://..."
pytest -q
```

## The ground truth, explained

A **coordination opportunity** is a pair of projects from different departments that both disturb
the road surface (any excavation, or resurfacing), share at least one road segment, and are planned at
most 30 days apart (0 if they overlap). The window is `--window`.

`S001_truth.json` holds:

- `opportunities`: every such pair, with the shared segments, shared length and gap. `planted: true` marks the ones planted on purpose; the rest are genuine chance overlaps.
- `hard_negatives`: pairs that look close but are **not** opportunities, each with its `reason` (`temporal`, `spatial`, `non_disturbing`). A good engine flags none of these.
- `moratorium_violations`: cuts planned on a road within 12 months of its relaying.
- `counts.projects_per_segment`: how busy the network is. Real-city values are well under 2. The script warns if it's higher, because chance overlaps then swamp the planted ones.

Same seed on the same road network gives the same scenario, so every result in the report can be reproduced.

## Design decisions worth mentioning in the viva

- **Segments, not radius buffers.** Projects are stored as the road segments they occupy (`project_segments`), so "same road" is exact, and a pipeline on a parallel lane 40 m away doesn't count as a clash.
- **The database enforces rules, not just the app.** Dates must be in order, department roles must have a department, and the audit log can't be edited. Each rule is a constraint or trigger.
- **Tokens don't hold permissions.** Each request re-reads the user, so deactivating an account cuts off access immediately.
- **No account enumeration.** An unknown email and a wrong password get the same answer and take the same time.
- **Synthetic but honest.** Ground truth is computed from a written definition and checked by an independent brute-force test; the generator doesn't just trust its own planting.

## Before deploying anywhere public

This is set up for development on your own machine. Before any public deployment: put the API behind
HTTPS, add rate limiting on `/auth/login`, use a non-superuser database role for the app, and rotate
`JWT_SECRET`.

## Phase 2: the coordination engine

### How it works
1. **Departments submit a rough line**, not road segment ids. The scenario generator imitates this: each
   project's line wanders a few metres off the road (`--noise`, default 5 m), has fewer points, and may stop short.
2. **Snapping** recovers the road segments from that line. The default is **HMM map matching**
   (`app/coordination/mapmatch.py`, after Newson & Krumm 2009): it finds the most likely *connected route* that
   would produce the drawn points, so parallel carriageways, service roads and side streets lose, and tiny junction
   pieces on the route are included. The simpler **buffer** method (`app/coordination/snapping.py`: most of a segment
   within 20 m of the line and running the same way) is kept for comparison (`run_engine --snap buffer`).
3. **Pairs and scores** (`app/coordination/engine.py`): projects of different departments that share at least
   **50 m** of road, both open the road, and are at most 30 days apart. Score = 45% shared road + 35% timing + 20% compatibility,
   with the breakdown stored for every recommendation.
4. **Advice**: *dig once together*; or *swap the order* when a road would be resurfaced before a utility cuts it;
   or a *moratorium* flag for a cut on a road relaid in the last 12 months.
5. **Decisions** (`app/routers/coordination.py`): each department involved must approve (GHMC too, for moratorium
   flags). One rejection rejects it, and a rejection must give a reason. Every decision is in the audit log.

### Run it
```bash
docker compose exec api python -m scripts.generate_scenario --id S001 --projects 500 --seed 42 --replace
docker compose exec api python -m scripts.run_engine --scenario S001
docker compose exec api python -m scripts.evaluate --scenario S001
```
The evaluation prints tables and saves them to `backend/data/scenarios/S001_eval_run<N>.md` (ready for the report)
and `.json` (all numbers, plus examples of every mistake for error analysis).

**The console:** open http://localhost:8000/console, sign in as a department admin, and review recommendations on
the map. Create department admins at http://localhost:8000/docs → `POST /admin/users` (as the system admin), e.g.
`{"email": "ae.hmwssb@example.com", "full_name": "AE HMWSSB", "password": "...", "role": "dept_admin",
"department_code": "HMWSSB"}`. Email addresses must use a real-looking domain: `.local` is rejected.

### Offline test networks
- `load_roads --demo`: a plain grid. Too easy: everything scores near 100%.
- `load_roads --demo-complex`: copies real OpenStreetMap problems (divided roads, service roads, ~28% of segments
  shorter than 30 m). On it, buffer snapping fails the same way it did on the real Hyderabad roads, and map
  matching fixes it. Use `generate_scenario --source demo_complex` when several networks are loaded.

### Develop on one scenario, report on fresh ones
S001 was used to find and fix problems, so its numbers are optimistic. For the report, generate **new** scenarios
with other seeds and report their average:
```bash
for s in 101 102 103; do
  docker compose exec api python -m scripts.generate_scenario --id R$s --seed $s --replace
  docker compose exec api python -m scripts.run_engine --scenario R$s
  docker compose exec api python -m scripts.evaluate --scenario R$s
done
```

### Experiments for the report
- **Engine vs naive baseline.** The evaluation always includes the Stage-1 idea ("lines within 50 m of each other").
  It finds every overlap but also flags every *next road over* decoy, so its precision is far lower.
- **Stress test.** Regenerate with sloppier lines and re-evaluate:
  ```bash
  for n in 5 10 20 30; do
    docker compose exec api python -m scripts.generate_scenario --id N$n --noise $n --replace
    docker compose exec api python -m scripts.run_engine --scenario N$n
    docker compose exec api python -m scripts.evaluate --scenario N$n
  done
  ```
- **Parameter sensitivity.** `run_engine --tolerance 10|20|30`, `--min-alignment`, `--window`.

- **Buffer vs map matching.** Run the engine twice (`--snap buffer`, then `--snap hmm`) and evaluate each.
- **Diagnosing snapping errors.** `python -m scripts.diagnose_snapping S001` sorts every wrong match by cause
  (tiny segments, parallel roads, overshoot).

Results on the harder offline network (400 projects):

| Line wobble | Buffer: opportunity precision | Map matching: opportunity precision |
|---|---|---|
| 5 m | 0.94 | 1.00 |
| 10 m | 0.90 | 0.99 |
| 20 m | 0.94 | 0.82 |

Map matching assumes drawing errors of about 8 m. On very sloppy lines (20 m) it trusts the nearest road too much;
estimating the error per line (`HMMParams.estimate_sigma`) helped only a little there and slightly hurt at 5-10 m,
so it is off by default.

### Honest limits of v1 (say these before an examiner does)
- The engine's rules (30-day window, work types that open the road) match the answer key's definition, so on the
  pair-finding step it is only as good as its snapping. That is why snapping, noise and the baseline are measured.
- On the demo grid (straight, 180 m roads) everything scores near 100%. The real Hyderabad network, with curved
  roads, very short segments and divided carriageways, is the real test: report those numbers.
- The answer key treats the two carriageways of a divided road as different roads. For coordination they are
  arguably one road; a "corridor" definition would be a sensible next step.
- The order of works is advised, not optimised. Choosing actual joint dates is Phase 3 (OR-Tools).

## Next: Phase 3 (weeks 6–7)
Schedule optimisation with OR-Tools: for approved recommendations, pick joint dates that minimise how often each
road is opened, within each project's latest acceptable end date.
