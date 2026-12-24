# CivicMind AI — backend (Phase 1)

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
| Tests | `backend/tests/` | 27 tests against a real PostGIS database: schema, audit trigger, auth, role checks, generator correctness (checked against a brute-force pass over every pair), and the full scenario flow. |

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

## Next: Phase 2 (weeks 3–5)

Coordination engine v1: score each candidate pair (shared length, time gap, work compatibility), and write
a recommendation table where an official approves or rejects each one, with every decision in the audit
log. Then score it against `S001_truth.json` (precision and recall, with hard negatives counted separately).
