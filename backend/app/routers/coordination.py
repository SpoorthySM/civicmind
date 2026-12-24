"""Coordination: run the engine, review its recommendations, and decide on them.

Rules enforced here:
* Citizens have no access. Department staff see only recommendations that involve
  their own department; system admins see all.
* Only a department admin decides, and only for their own department.
* A pair recommendation needs a decision from **each** department involved; a
  moratorium flag needs the project's department and GHMC (the road owner).
  It is approved once all of them approve, and rejected as soon as one rejects.
* A rejection must give a reason. Every decision is audited.
"""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, or_, select, true
from sqlalchemy.orm import Session, aliased, selectinload

from app import audit
from app.config import get_settings
from app.coordination.engine import CoordinationEngine, EngineParams, latest_run_id
from app.db import get_db
from app.deps import client_ip, require_roles
from app.models import (
    CoordinationRun,
    Department,
    Project,
    Recommendation,
    RecommendationDecision,
    RecommendationKind,
    RecommendationStatus,
    Role,
    User,
)

router = APIRouter(prefix="/coordination", tags=["coordination"])
staff = require_roles(Role.DEPT_OFFICIAL, Role.DEPT_ADMIN, Role.SYSTEM_ADMIN)
can_run = require_roles(Role.DEPT_ADMIN, Role.SYSTEM_ADMIN)
deciders = require_roles(Role.DEPT_ADMIN)

ROAD_OWNER = "GHMC"


# ---------------------------------------------------------------- schemas

class RunCreate(BaseModel):
    scenario_id: str | None = Field(default=None, max_length=64)


class RunOut(BaseModel):
    id: int
    started_at: datetime
    finished_at: datetime | None
    scenario_id: str | None
    status: str
    counts: dict
    params: dict


class DecisionIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _reason_for_rejection(self):
        if self.decision == "reject" and not (self.note or "").strip():
            raise ValueError("A rejection needs a reason in 'note'")
        return self


# ---------------------------------------------------------------- helpers

def _required_departments(db: Session, rec: Recommendation) -> set[int]:
    required = rec.departments_involved()
    if rec.kind == RecommendationKind.MORATORIUM_VIOLATION:
        owner = db.scalar(select(Department.id).where(Department.code == ROAD_OWNER))
        if owner:
            required.add(owner)
    return required


def _visible(user: User):
    """SQL filter: recommendations this user may see."""
    if user.role == Role.SYSTEM_ADMIN:
        return true()
    pa, pb = aliased(Project), aliased(Project)
    own = select(Recommendation.id).join(pa, pa.id == Recommendation.project_a_id) \
        .outerjoin(pb, pb.id == Recommendation.project_b_id) \
        .where(or_(pa.department_id == user.department_id, pb.department_id == user.department_id))
    # the road owner also reviews every moratorium flag
    if user.department and user.department.code == ROAD_OWNER:
        own = own.union(select(Recommendation.id).where(
            Recommendation.kind == RecommendationKind.MORATORIUM_VIOLATION))
    return Recommendation.id.in_(own)


def _project_summary(p: Project | None) -> dict | None:
    if p is None:
        return None
    return {"id": p.id, "reference": p.reference, "department": p.department.code, "title": p.title,
            "work_type": p.work_type.value, "planned_start": p.planned_start.isoformat(),
            "planned_end": p.planned_end.isoformat(), "status": p.status.value}


def _rec_out(db: Session, rec: Recommendation, dept_codes: dict[int, str]) -> dict:
    required = _required_departments(db, rec)
    decided = {d.department_id for d in rec.decisions}
    return {
        "id": rec.id, "run_id": rec.run_id, "kind": rec.kind.value, "status": rec.status.value,
        "score": rec.score, "explanation": rec.explanation, "breakdown": rec.breakdown,
        "shared_length_m": rec.shared_length_m, "gap_days": rec.gap_days,
        "shared_segment_ids": rec.shared_segment_ids,
        "project_a": _project_summary(rec.project_a), "project_b": _project_summary(rec.project_b),
        "required_departments": sorted(dept_codes[d] for d in required),
        "awaiting_departments": sorted(dept_codes[d] for d in required - decided),
        "decisions": [{"department": dept_codes[d.department_id], "decision": d.decision, "note": d.note,
                       "decided_by": d.decided_by, "decided_at": d.decided_at.isoformat()}
                      for d in rec.decisions],
        "created_at": rec.created_at.isoformat(),
    }


def _load(db: Session):
    return select(Recommendation).options(
        selectinload(Recommendation.project_a).selectinload(Project.department),
        selectinload(Recommendation.project_b).selectinload(Project.department),
        selectinload(Recommendation.decisions))


# ---------------------------------------------------------------- runs

@router.post("/runs", response_model=RunOut, status_code=status.HTTP_201_CREATED)
def start_run(body: RunCreate, db: Session = Depends(get_db), user: User = Depends(can_run)) -> CoordinationRun:
    params = EngineParams(moratorium_months=get_settings().road_moratorium_months)
    return CoordinationEngine(db, params).run(body.scenario_id, actor=user)


@router.get("/runs", response_model=list[RunOut])
def list_runs(db: Session = Depends(get_db), _: User = Depends(staff),
              limit: int = Query(20, le=100)) -> list[CoordinationRun]:
    return list(db.scalars(select(CoordinationRun).order_by(CoordinationRun.id.desc()).limit(limit)))


# ---------------------------------------------------------------- recommendations

def _scope(run_id: int | None, scenario_id: str | None):
    """Which recommendations to show: one run's if asked, otherwise the current ones (everything not
    superseded: pending from the latest run, plus decisions taken in any run)."""
    if run_id is not None:
        return Recommendation.run_id == run_id
    cond = Recommendation.status != RecommendationStatus.SUPERSEDED
    if scenario_id:
        cond = cond & Recommendation.project_a_id.in_(select(Project.id).where(Project.scenario_id == scenario_id))
    return cond


@router.get("/summary")
def summary(db: Session = Depends(get_db), user: User = Depends(staff), scenario_id: str | None = None) -> dict:
    """Headline numbers for the console: how many recommendations are in each state, and how much road
    approved coordination means is opened once instead of twice."""
    rows = db.execute(
        select(Recommendation.status, Recommendation.kind, func.count(), func.coalesce(func.sum(
            Recommendation.shared_length_m), 0.0))
        .where(_scope(None, scenario_id), _visible(user))
        .group_by(Recommendation.status, Recommendation.kind)).all()
    out = {"pending": 0, "approved": 0, "rejected": 0, "approved_shared_m": 0.0, "pending_shared_m": 0.0,
           "latest_run_id": latest_run_id(db, scenario_id)}
    for st, kind, n, metres in rows:
        out[st.value] = out.get(st.value, 0) + n
        if kind != RecommendationKind.MORATORIUM_VIOLATION and st.value in ("approved", "pending"):
            out[f"{st.value}_shared_m"] += float(metres)
    out["approved_shared_m"] = round(out["approved_shared_m"], 1)
    out["pending_shared_m"] = round(out["pending_shared_m"], 1)
    return out


@router.get("/recommendations")
def list_recommendations(
    db: Session = Depends(get_db), user: User = Depends(staff),
    run_id: int | None = None, scenario_id: str | None = None,
    status_: RecommendationStatus | None = Query(None, alias="status"),
    kind: RecommendationKind | None = None, min_score: float = Query(0, ge=0, le=100),
    limit: int = Query(200, le=2000), offset: int = 0,
) -> dict:
    """Current recommendations (or one run's, with run_id), highest score first."""
    latest = latest_run_id(db, scenario_id)
    if latest is None and run_id is None:
        return {"run_id": None, "total": 0, "items": []}
    q = _load(db).where(_scope(run_id, scenario_id), Recommendation.score >= min_score, _visible(user))
    if status_:
        q = q.where(Recommendation.status == status_)
    if kind:
        q = q.where(Recommendation.kind == kind)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    recs = db.scalars(q.order_by(Recommendation.score.desc(), Recommendation.shared_length_m.desc(),
                                 Recommendation.id).limit(limit).offset(offset)).all()
    codes = dict(db.execute(select(Department.id, Department.code)).all())
    return {"run_id": run_id or latest, "total": total, "items": [_rec_out(db, r, codes) for r in recs]}


@router.get("/recommendations/map")
def recommendations_map(db: Session = Depends(get_db), user: User = Depends(staff),
                        run_id: int | None = None, scenario_id: str | None = None,
                        min_score: float = Query(0, ge=0, le=100)) -> dict:
    """GeoJSON for the map: each recommendation drawn over the road segments it is about."""
    from sqlalchemy import text

    visible_ids = db.scalars(select(Recommendation.id).where(
        _scope(run_id, scenario_id), Recommendation.score >= min_score, _visible(user))).all()
    if not visible_ids:
        return {"type": "FeatureCollection", "features": []}
    rows = db.execute(text(
        """
        SELECT r.id, r.kind, r.status, r.score, ST_AsGeoJSON(ST_Collect(s.geom), 6)
        FROM recommendations r
        CROSS JOIN LATERAL jsonb_array_elements_text(r.shared_segment_ids) AS sid
        JOIN road_segments s ON s.id = sid::int
        WHERE r.id = ANY(:ids)
        GROUP BY r.id
        """), {"ids": list(visible_ids)}).all()
    import json
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": r[0], "geometry": json.loads(r[4]),
         "properties": {"id": r[0], "kind": r[1], "status": r[2], "score": r[3]}} for r in rows]}


def _geometry(db: Session, rec: Recommendation) -> dict:
    """GeoJSON for the map: each project's matched route and the stretch the recommendation is about."""
    import json

    from sqlalchemy import text

    def route(project_id: int | None):
        if project_id is None:
            return None
        g = db.scalar(text(
            "SELECT ST_AsGeoJSON(ST_Collect(s.geom), 6) FROM project_segments ps "
            "JOIN road_segments s ON s.id = ps.segment_id WHERE ps.project_id = :pid"), {"pid": project_id})
        return json.loads(g) if g else None

    ids = [int(x) for x in rec.shared_segment_ids]
    shared = db.scalar(text(
        "SELECT ST_AsGeoJSON(ST_Collect(geom), 6) FROM road_segments WHERE id = ANY(:ids)"), {"ids": ids})

    def route_ends(project_id: int | None) -> list[list[float]]:
        """Start and end of the line the department drew."""
        if project_id is None:
            return []
        row = db.execute(text(
            "SELECT ST_X(ST_StartPoint(ST_GeometryN(geom, 1))), ST_Y(ST_StartPoint(ST_GeometryN(geom, 1))), "
            "ST_X(ST_EndPoint(ST_GeometryN(geom, ST_NumGeometries(geom)))), "
            "ST_Y(ST_EndPoint(ST_GeometryN(geom, ST_NumGeometries(geom)))) FROM projects WHERE id = :pid"),
            {"pid": project_id}).one_or_none()
        if row is None or row[0] is None:
            return []
        return [[round(row[0], 6), round(row[1], 6)], [round(row[2], 6), round(row[3], 6)]]

    # Pin each department's name to an end of its own route, choosing the two ends farthest apart,
    # so the labels never sit on top of each other even when the routes are almost the same.
    ends_a, ends_b = route_ends(rec.project_a_id), route_ends(rec.project_b_id)
    label_a = ends_a[0] if ends_a else None
    label_b = None
    if ends_a and ends_b:
        def far(p, q):
            return ((p[0] - q[0]) * 0.954) ** 2 + (p[1] - q[1]) ** 2   # cos(17.4°) for longitude
        label_a, label_b = max(((a, b) for a in ends_a for b in ends_b), key=lambda pq: far(*pq))

    return {"project_a": route(rec.project_a_id), "project_b": route(rec.project_b_id),
            "shared": json.loads(shared) if shared else None,
            "label_a": label_a, "label_b": label_b}


@router.get("/recommendations/{rec_id}")
def get_recommendation(rec_id: int, db: Session = Depends(get_db), user: User = Depends(staff)) -> dict:
    rec = db.scalar(_load(db).where(Recommendation.id == rec_id, _visible(user)))
    if rec is None:
        raise HTTPException(status_code=404, detail="Recommendation not found")
    out = _rec_out(db, rec, dict(db.execute(select(Department.id, Department.code)).all()))
    out["geometry"] = _geometry(db, rec)
    return out


@router.post("/recommendations/{rec_id}/decisions")
def decide(rec_id: int, body: DecisionIn, request: Request, db: Session = Depends(get_db),
           user: User = Depends(deciders)) -> dict:
    rec = db.scalar(_load(db).where(Recommendation.id == rec_id, _visible(user)).with_for_update(of=Recommendation))
    if rec is None:
        raise HTTPException(status_code=404, detail="Recommendation not found")
    if rec.status != RecommendationStatus.PENDING:
        raise HTTPException(status_code=409, detail=f"Recommendation is already {rec.status.value}")
    required = _required_departments(db, rec)
    if user.department_id not in required:
        raise HTTPException(status_code=403, detail="Your department is not party to this recommendation")
    if any(d.department_id == user.department_id for d in rec.decisions):
        raise HTTPException(status_code=409, detail="Your department has already decided")

    rec.decisions.append(RecommendationDecision(
        department_id=user.department_id, decision=body.decision,
        note=(body.note or "").strip() or None, decided_by=user.id))
    decided = {d.department_id: d.decision for d in rec.decisions}
    if body.decision == "reject":
        rec.status, rec.decided_at = RecommendationStatus.REJECTED, datetime.now(UTC)
    elif required <= set(decided) and all(v == "approve" for v in decided.values()):
        rec.status, rec.decided_at = RecommendationStatus.APPROVED, datetime.now(UTC)

    audit.record(db, f"recommendation.{body.decision}", actor=user, entity_type="recommendation",
                 entity_id=rec.id, client_ip=client_ip(request),
                 details={"department_id": user.department_id, "note": body.note,
                          "resulting_status": rec.status.value, "score": rec.score, "kind": rec.kind.value})
    db.commit()
    db.refresh(rec)
    return _rec_out(db, rec, dict(db.execute(select(Department.id, Department.code)).all()))
