"""The coordination engine (v1: transparent rules and scoring).

One run does four things, and every result can be explained line by line:

1. **Snap** each project's submitted line to road segments: HMM map matching by
   default (mapmatch.py), or the simpler buffer method (snapping.py) for comparison.
2. **Find candidate pairs**: projects of different departments that share at least
   ``min_shared_m`` metres of road, that both open the road surface, and whose planned
   dates are within ``window_days`` of each other.
3. **Score** each pair from 0 to 100 as a weighted sum of three parts, each 0 to 1:
     - shared road   = sqrt(shared length / ``full_credit_shared_m``), capped at 1: the first
                       hundred metres count most, but longer overlaps keep ranking higher
     - timing        = 1 - gap / window (1 when the dates overlap)
     - compatibility = 1.0 if both excavate, 0.9 for an excavation plus resurfacing
   and say what to do: dig once together (``joint_execution``), or, when a road is
   due to be resurfaced before a utility cuts it, swap the order (``sequence_utility_first``).
4. **Flag moratorium violations**: excavation on a segment relaid less than
   ``moratorium_months`` before the planned start.

The engine never reads the scenario's answer key, and it decides only what to
*recommend*. Officials of every department involved approve or reject each one.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime

from dateutil.relativedelta import relativedelta
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app import audit
from app.coordination.mapmatch import HMMMatcher, HMMParams
from app.coordination.snapping import SnapParams, snap_projects
from app.models import (
    CoordinationRun,
    Department,
    Project,
    ProjectSegment,
    ProjectStatus,
    Recommendation,
    RecommendationKind,
    RecommendationStatus,
    RoadSegment,
    User,
    WorkType,
)

ACTIVE_STATUSES = (ProjectStatus.SUBMITTED, ProjectStatus.APPROVED)

WORK_LABEL = {
    WorkType.WATER_PIPELINE: "water pipeline", WorkType.SEWER_LINE: "sewer line",
    WorkType.STORM_DRAIN: "storm drain", WorkType.POWER_CABLE: "power cable",
    WorkType.TELECOM_CABLE: "telecom cable", WorkType.ROAD_RESURFACING: "road resurfacing",
    WorkType.SANITATION: "sanitation work", WorkType.TRAFFIC_INFRA: "traffic signage",
}


@dataclass(frozen=True)
class EngineParams:
    window_days: int = 30
    moratorium_months: int = 12
    min_shared_m: float = 50.0          # less shared road than this is not worth coordinating
    full_credit_shared_m: float = 1000.0
    weight_shared: float = 0.45
    weight_timing: float = 0.35
    weight_compat: float = 0.20
    snap_method: str = "hmm"            # "hmm" (map matching) or "buffer"
    snap: SnapParams = field(default_factory=SnapParams)
    hmm: HMMParams = field(default_factory=HMMParams)

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class _P:
    id: int
    reference: str
    department_id: int
    department: str
    work_type: WorkType
    excavates: bool
    start: date
    end: date
    title: str

    @property
    def opens_surface(self) -> bool:
        return self.excavates or self.work_type == WorkType.ROAD_RESURFACING

    def label(self) -> str:
        return f"{self.department} {WORK_LABEL[self.work_type]} ({self.reference})"


def gap_days(a: _P, b: _P) -> int:
    if a.end < b.start:
        return (b.start - a.end).days
    if b.end < a.start:
        return (a.start - b.end).days
    return 0


def score_pair(shared_m: float, gap: int, both_excavate: bool, p: EngineParams) -> tuple[float, dict]:
    parts = {
        "shared_road": round(min(1.0, math.sqrt(max(0.0, shared_m) / p.full_credit_shared_m)), 3),
        "timing": round(1.0 - gap / p.window_days, 3) if p.window_days else 1.0,
        "compatibility": 1.0 if both_excavate else 0.9,
    }
    weights = {"shared_road": p.weight_shared, "timing": p.weight_timing, "compatibility": p.weight_compat}
    total = 100 * sum(parts[k] * weights[k] for k in parts)
    breakdown = {k: {"value": parts[k], "weight": weights[k], "points": round(100 * parts[k] * weights[k], 1)}
                 for k in parts}
    return round(total, 1), breakdown


def _road_names(segment_ids: list[int], names: dict[int, str | None]) -> str:
    named = [names[s] for s in segment_ids if names.get(s)]
    if not named:
        return "an unnamed road"
    top = max(set(named), key=named.count)
    others = len(set(named)) - 1
    return top + (f" and {others} other road{'s' if others > 1 else ''}" if others else "")


class CoordinationEngine:
    def __init__(self, db: Session, params: EngineParams | None = None):
        self.db = db
        self.p = params or EngineParams()

    # -- loading

    def _projects(self, scenario_id: str | None) -> dict[int, _P]:
        q = (select(Project.id, Project.reference, Project.department_id, Department.code, Project.work_type,
                    Project.requires_excavation, Project.planned_start, Project.planned_end, Project.title)
             .join(Department, Department.id == Project.department_id)
             .where(Project.status.in_(ACTIVE_STATUSES)))
        if scenario_id is not None:
            q = q.where(Project.scenario_id == scenario_id)
        return {r[0]: _P(*r) for r in self.db.execute(q).all()}

    # -- the run

    def run(self, scenario_id: str | None = None, actor: User | None = None) -> CoordinationRun:
        run = CoordinationRun(triggered_by=actor.id if actor else None, scenario_id=scenario_id,
                              params=self.p.as_dict(), status="running")
        self.db.add(run)
        self.db.flush()

        projects = self._projects(scenario_id)
        ids = list(projects)

        # 1. snap
        if self.p.snap_method == "hmm":
            matches = HMMMatcher(self.db, self.p.hmm).match(ids)
        elif self.p.snap_method == "buffer":
            matches = snap_projects(self.db, ids, self.p.snap)
        else:
            raise ValueError(f"Unknown snap_method: {self.p.snap_method}")
        self.db.execute(ProjectSegment.__table__.delete().where(
            ProjectSegment.project_id.in_(ids), ProjectSegment.matched_by == "engine"))
        if matches:
            self.db.execute(ProjectSegment.__table__.insert(), [
                {"project_id": m.project_id, "segment_id": m.segment_id, "coverage": round(m.coverage, 3),
                 "matched_by": "engine", "run_id": run.id} for m in matches])
        segs_of: dict[int, set[int]] = defaultdict(set)
        for m in matches:
            segs_of[m.project_id].add(m.segment_id)
        touched = {s for ss in segs_of.values() for s in ss}
        seg_rows = self.db.execute(select(RoadSegment.id, RoadSegment.length_m, RoadSegment.name,
                                          RoadSegment.last_relaid_on).where(RoadSegment.id.in_(touched))).all()
        length = {r[0]: r[1] for r in seg_rows}
        names = {r[0]: r[2] for r in seg_rows}
        relaid = {r[0]: r[3] for r in seg_rows if r[3] is not None}

        # older pending advice for these projects is replaced by this run's
        superseded = 0
        if ids:
            superseded = self.db.execute(
                update(Recommendation)
                .where(Recommendation.status == RecommendationStatus.PENDING,
                       Recommendation.project_a_id.in_(ids))
                .values(status=RecommendationStatus.SUPERSEDED)).rowcount or 0

        # Decisions stick: a pair (or a moratorium flag) that a department already approved or
        # rejected is not raised again by later runs.
        decided = set()
        if ids:
            decided = {tuple(r) for r in self.db.execute(
                select(Recommendation.kind, Recommendation.project_a_id, Recommendation.project_b_id)
                .where(Recommendation.status.in_((RecommendationStatus.APPROVED, RecommendationStatus.REJECTED)),
                       Recommendation.project_a_id.in_(ids))).all()}

        # 2 + 3. pairs
        by_segment: dict[int, list[int]] = defaultdict(list)
        for pid, ss in segs_of.items():
            if projects[pid].opens_surface:
                for s in ss:
                    by_segment[s].append(pid)
        pairs: dict[tuple[int, int], set[int]] = defaultdict(set)
        for s, pids in by_segment.items():
            for i, a in enumerate(pids):
                for b in pids[i + 1:]:
                    pairs[(min(a, b), max(a, b))].add(s)

        recs: list[Recommendation] = []
        for (a_id, b_id), shared in pairs.items():
            a, b = projects[a_id], projects[b_id]
            if a.department_id == b.department_id:
                continue
            gap = gap_days(a, b)
            if gap > self.p.window_days:
                continue
            shared_ids = sorted(shared)
            shared_m = sum(length[s] for s in shared_ids)
            if shared_m < self.p.min_shared_m:
                continue
            both_excavate = a.excavates and b.excavates
            score, breakdown = score_pair(shared_m, gap, both_excavate, self.p)
            kind, advice = self._advice(a, b)
            if (kind, a_id, b_id) in decided:
                continue
            when = "overlap in time" if gap == 0 else f"are planned {gap} days apart"
            explanation = (f"{a.label()} and {b.label()} share {shared_m:,.0f} m of "
                           f"{_road_names(shared_ids, names)} and {when}. {advice}")
            recs.append(Recommendation(
                run_id=run.id, kind=kind, project_a_id=a_id, project_b_id=b_id, score=score,
                breakdown=breakdown, explanation=explanation, shared_segment_ids=shared_ids,
                shared_length_m=round(shared_m, 1), gap_days=gap))

        # 4. moratorium
        for pid, ss in segs_of.items():
            proj = projects[pid]
            if not proj.excavates:
                continue
            hits = []
            for s in sorted(ss):
                if s in relaid:
                    allowed = relaid[s] + relativedelta(months=self.p.moratorium_months)
                    if proj.start < allowed:
                        hits.append((s, relaid[s], allowed))
            if not hits or (RecommendationKind.MORATORIUM_VIOLATION, pid, None) in decided:
                continue
            latest_allowed = max(h[2] for h in hits)
            days_early = (latest_allowed - proj.start).days
            score = round(min(100.0, 100.0 * days_early / (30.4 * self.p.moratorium_months)), 1)
            hit_m = sum(length[h[0]] for h in hits)
            explanation = (
                f"{proj.label()} plans to cut {hit_m:,.0f} m of {_road_names([h[0] for h in hits], names)} "
                f"that was relaid on {min(h[1] for h in hits):%d %b %Y}. The {self.p.moratorium_months}-month "
                f"moratorium runs until {latest_allowed:%d %b %Y}, {days_early} days after the planned start. "
                "Reschedule after the moratorium, or record why the cut cannot wait.")
            recs.append(Recommendation(
                run_id=run.id, kind=RecommendationKind.MORATORIUM_VIOLATION, project_a_id=pid, project_b_id=None,
                score=score, explanation=explanation, shared_segment_ids=[h[0] for h in hits],
                shared_length_m=round(hit_m, 1), gap_days=None,
                breakdown={"days_before_moratorium_ends": days_early,
                           "segments": [{"segment_id": h[0], "relaid_on": h[1].isoformat(),
                                         "cut_allowed_from": h[2].isoformat()} for h in hits]}))

        self.db.add_all(recs)
        kinds: dict[str, int] = defaultdict(int)
        for r in recs:
            kinds[r.kind.value] += 1
        run.counts = {
            "projects": len(projects), "projects_snapped": len(segs_of),
            "segment_matches": len(matches), "candidate_pairs": len(pairs),
            "recommendations": len(recs), "by_kind": dict(kinds), "superseded": superseded,
        }
        run.status = "finished"
        run.finished_at = datetime.now(UTC)
        audit.record(self.db, "coordination.run", actor=actor, entity_type="coordination_run",
                     entity_id=run.id, details={"scenario_id": scenario_id, **run.counts})
        self.db.commit()
        return run

    @staticmethod
    def _advice(a: _P, b: _P) -> tuple[RecommendationKind, str]:
        resurfacing = [p for p in (a, b) if p.work_type == WorkType.ROAD_RESURFACING]
        if resurfacing:
            road = resurfacing[0]
            cut = b if road is a else a
            if road.start <= cut.start:
                return (RecommendationKind.SEQUENCE_UTILITY_FIRST,
                        f"The road would be resurfaced first and then cut open. Schedule the "
                        f"{WORK_LABEL[cut.work_type]} first and resurface once it is finished.")
            return (RecommendationKind.JOINT_EXECUTION,
                    f"Resurface straight after the {WORK_LABEL[cut.work_type]} is finished, as one planned "
                    "sequence, so the road is restored once.")
        return (RecommendationKind.JOINT_EXECUTION,
                "Both works excavate: open the road once, lay both together, and restore it once.")


def latest_run_id(db: Session, scenario_id: str | None = None) -> int | None:
    q = select(func.max(CoordinationRun.id)).where(CoordinationRun.status == "finished")
    if scenario_id is not None:
        q = q.where(CoordinationRun.scenario_id == scenario_id)
    return db.scalar(q)
