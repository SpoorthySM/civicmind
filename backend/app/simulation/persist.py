"""Reading the road network from, and writing scenarios to, the database."""

from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session

from app import audit
from app.models import Department, Project, ProjectSegment, ProjectStatus, RoadSegment, WorkType
from app.simulation.generator import Scenario, Segment


def load_network(db: Session) -> list[Segment]:
    rows = db.execute(
        select(RoadSegment.id, RoadSegment.u, RoadSegment.v, RoadSegment.length_m,
               RoadSegment.name, RoadSegment.last_relaid_on)
    ).all()
    return [Segment(id=r[0], u=r[1], v=r[2], length_m=r[3], name=r[4], last_relaid_on=r[5]) for r in rows]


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

    for seg_id, relaid in scenario.relaid.items():
        db.execute(update(RoadSegment).where(RoadSegment.id == seg_id).values(last_relaid_on=relaid))

    for p in scenario.projects:
        project = Project(
            reference=p.reference, department_id=dept_ids[p.department], title=p.title[:300],
            work_type=WorkType(p.work_type), requires_excavation=p.requires_excavation,
            requires_road_closure=p.disturbs_surface, planned_start=p.planned_start,
            planned_end=p.planned_end, latest_acceptable_end=p.latest_acceptable_end,
            status=ProjectStatus.SUBMITTED, scenario_id=sid,
        )
        project.segments = [ProjectSegment(segment_id=s) for s in p.segment_ids]
        db.add(project)
    db.flush()

    # Each project's geometry is the union of the road segments it occupies.
    db.execute(text(
        """
        UPDATE projects p
        SET geom = sub.geom
        FROM (
            SELECT ps.project_id, ST_Multi(ST_Collect(rs.geom))::geometry(MultiLineString, 4326) AS geom
            FROM project_segments ps JOIN road_segments rs ON rs.id = ps.segment_id
            GROUP BY ps.project_id
        ) sub
        WHERE p.id = sub.project_id AND p.scenario_id = :sid
        """
    ), {"sid": sid})

    counts = scenario.truth()["counts"]
    audit.record(db, "scenario.generate", entity_type="scenario", entity_id=sid,
                 details={"seed": scenario.config.seed, "replaced": existing is not None, **counts})
    db.commit()
    return len(scenario.projects)
