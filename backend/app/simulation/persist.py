"""Reading the road network from, and writing scenarios to, the database.

A saved project holds only what a department would submit: dates, work type
and a hand-drawn line. Which road segments it really occupies is written to the
answer key alone; the coordination engine has to work that out by snapping.
"""

import json

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app import audit
from app.models import Department, Project, ProjectStatus, RoadSegment, WorkType
from app.simulation.generator import Scenario, Segment


def load_network(db: Session, with_geometry: bool = True, source: str | None = None) -> list[Segment]:
    """The road network for the generator; ``source`` limits it to one loaded network (osm, demo, ...)."""
    cols = [RoadSegment.id, RoadSegment.u, RoadSegment.v, RoadSegment.length_m,
            RoadSegment.name, RoadSegment.last_relaid_on]
    if with_geometry:
        cols.append(func.ST_AsGeoJSON(RoadSegment.geom))
    q = select(*cols)
    if source:
        q = q.where(RoadSegment.source == source)
    segments = []
    for r in db.execute(q).all():
        coords = tuple(tuple(c) for c in json.loads(r[6])["coordinates"]) if with_geometry else None
        segments.append(Segment(id=r[0], u=r[1], v=r[2], length_m=r[3], name=r[4],
                                last_relaid_on=r[5], coords=coords))
    return segments


def _line_wkt(points: list[tuple[float, float]]) -> str:
    return "MULTILINESTRING((" + ", ".join(f"{x:.7f} {y:.7f}" for x, y in points) + "))"


def save_scenario(db: Session, scenario: Scenario, replace: bool = False) -> int:
    """Write the scenario's projects and road history. Returns projects written."""
    sid = scenario.config.scenario_id
    existing = db.scalar(select(Project.id).where(Project.scenario_id == sid).limit(1))
    if existing is not None:
        if not replace:
            raise ValueError(f"Scenario {sid} already exists; pass replace=True to regenerate it")
        db.execute(delete(Project).where(Project.scenario_id == sid))

    dept_ids = dict(db.execute(select(Department.code, Department.id)).all())
    missing = {p.department for p in scenario.projects} - set(dept_ids)
    if missing:
        raise ValueError(f"Departments not in database (run scripts/seed.py): {sorted(missing)}")
    if any(len(p.submitted_line) < 2 for p in scenario.projects):
        raise ValueError("Every project needs a submitted line: load the network with geometry")

    for seg_id, relaid in scenario.relaid.items():
        db.execute(update(RoadSegment).where(RoadSegment.id == seg_id).values(last_relaid_on=relaid))

    for p in scenario.projects:
        db.add(Project(
            reference=p.reference, department_id=dept_ids[p.department], title=p.title[:300],
            work_type=WorkType(p.work_type), requires_excavation=p.requires_excavation,
            requires_road_closure=p.disturbs_surface, planned_start=p.planned_start,
            planned_end=p.planned_end, latest_acceptable_end=p.latest_acceptable_end,
            status=ProjectStatus.SUBMITTED, scenario_id=sid,
            geom=func.ST_GeomFromText(_line_wkt(p.submitted_line), 4326),
        ))

    counts = scenario.truth()["counts"]
    audit.record(db, "scenario.generate", entity_type="scenario", entity_id=sid,
                 details={"seed": scenario.config.seed, "replaced": existing is not None, **counts})
    db.commit()
    return len(scenario.projects)
