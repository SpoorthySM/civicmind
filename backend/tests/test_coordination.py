"""Phase 2: snapping, the engine, its evaluation, and the approval rules."""

import random
from datetime import date

import pytest
from sqlalchemy import func, select, text

from app.coordination.engine import CoordinationEngine, EngineParams, score_pair
from app.coordination.evaluation import evaluate_run
from app.models import (
    AuditLog,
    Department,
    Project,
    ProjectSegment,
    ProjectStatus,
    Recommendation,
    RecommendationKind,
    RecommendationStatus,
    Role,
    WorkType,
)
from app.simulation.generator import ScenarioConfig, ScenarioGenerator
from app.simulation.noise import chain_segments, noisy_line
from app.simulation.persist import load_network, save_scenario
from app.simulation.roads import demo_grid_graph, graph_to_segment_rows, load_segments
from tests.conftest import auth

SID = "C001"


# ---------------------------------------------------------------- pure functions

def test_chain_segments_orients_each_part():
    a = [(0.0, 0.0), (1.0, 0.0)]
    b = [(2.0, 0.0), (1.0, 0.0)]  # stored backwards
    c = [(2.0, 0.0), (3.0, 0.0)]
    assert chain_segments([a, b, c]) == [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0), (3.0, 0.0)]
    assert chain_segments([list(reversed(a)), b]) == [(0.0, 0.0), (1.0, 0.0), (2.0, 0.0)]


def test_noisy_line_stays_near_the_route_and_is_reproducible():
    route = [(78.44, 17.41), (78.45, 17.41)]  # about 1 km east-west
    one = noisy_line(route, random.Random(1), sigma_m=5)
    two = noisy_line(route, random.Random(1), sigma_m=5)
    assert one == two and len(one) > 30
    max_off_m = max(abs(lat - 17.41) for _, lat in one) * 111_000
    assert 2 < max_off_m < 30


def test_score_pair_is_explainable():
    score, parts = score_pair(shared_m=1000, gap=0, both_excavate=True, p=EngineParams())
    assert score == 100.0
    score, parts = score_pair(shared_m=250, gap=15, both_excavate=False, p=EngineParams())
    assert parts["shared_road"]["value"] == 0.5 and parts["timing"]["value"] == 0.5
    # longer overlaps keep ranking higher instead of all tying at the top
    s400, _ = score_pair(shared_m=400, gap=0, both_excavate=True, p=EngineParams())
    s800, _ = score_pair(shared_m=800, gap=0, both_excavate=True, p=EngineParams())
    assert s400 < s800 < 100
    assert score == pytest.approx(sum(v["points"] for v in parts.values()), abs=0.2)


# ---------------------------------------------------------------- engine on a scenario

@pytest.fixture(scope="module")
def scenario():
    from app.db import session_factory

    db = session_factory()()
    load_segments(db, graph_to_segment_rows(demo_grid_graph(), source="demo"))
    sc = ScenarioGenerator(load_network(db, source="demo"),
                           ScenarioConfig(scenario_id=SID, n_projects=250, seed=21)).generate()
    save_scenario(db, sc, replace=True)
    db.close()
    return sc


@pytest.fixture(scope="module")
def run(scenario):
    from app.db import session_factory

    db = session_factory()()
    r = CoordinationEngine(db).run(SID)
    db.close()
    return r


def test_engine_run_snaps_scores_and_audits(db, run):
    assert run.status == "finished" and run.counts["projects"] == 250
    assert run.counts["projects_snapped"] == 250
    assert db.scalar(select(func.count()).select_from(ProjectSegment).where(ProjectSegment.run_id == run.id)) > 250
    recs = db.scalars(select(Recommendation).where(Recommendation.run_id == run.id)).all()
    assert recs and all(0 <= r.score <= 100 and r.explanation for r in recs)
    assert {r.kind for r in recs} >= {RecommendationKind.JOINT_EXECUTION, RecommendationKind.MORATORIUM_VIOLATION}
    assert db.scalar(select(AuditLog.id).where(AuditLog.action == "coordination.run",
                                               AuditLog.entity_id == str(run.id))) is not None


def test_engine_matches_the_answer_key_and_beats_the_baseline(db, run, scenario):
    result = evaluate_run(db, run.id, scenario.truth())
    assert result["snapping"]["recall"] > 0.97 and result["snapping"]["precision"] > 0.97
    assert result["opportunities"]["f1"] > 0.95
    assert result["moratorium"]["recall"] > 0.9
    for reason, v in result["hard_negatives"].items():
        assert v["false_alarm_rate"] < 0.05, reason
    # the naive "lines within 50 m" method is clearly worse: it flags the next-road decoys
    assert result["baseline"]["precision"] < result["opportunities"]["precision"] - 0.2
    assert result["baseline"]["hard_negatives_wrongly_recommended"]["spatial"] > 0


def test_cross_street_is_not_snapped(db, scenario, run):
    """A line that only passes a junction must not match the road crossing it."""
    p = scenario.projects[0]
    true = set(p.segment_ids)
    pid = db.scalar(select(Project.id).where(Project.reference == p.reference))
    got = set(db.scalars(select(ProjectSegment.segment_id).where(ProjectSegment.project_id == pid,
                                                                ProjectSegment.run_id == run.id)))
    assert got == true


def test_rerun_supersedes_pending_but_keeps_decided(db, scenario, run, client, make_user, token_for):
    rec = db.scalars(select(Recommendation).where(Recommendation.run_id == run.id,
                                                  Recommendation.kind == RecommendationKind.JOINT_EXECUTION)
                     .order_by(Recommendation.id)).first()
    dept_a = db.get(Project, rec.project_a_id).department.code
    token = token_for(make_user(Role.DEPT_ADMIN, department_code=dept_a))
    r = client.post(f"/coordination/recommendations/{rec.id}/decisions",
                    json={"decision": "reject", "note": "Funds for this work are not released yet"},
                    headers=auth(token))
    assert r.status_code == 200 and r.json()["status"] == "rejected"

    second = CoordinationEngine(db).run(SID)
    db.expire_all()
    assert db.get(Recommendation, rec.id).status == RecommendationStatus.REJECTED
    # the decided pair is not raised again for review
    again = db.scalar(select(func.count(Recommendation.id)).where(
        Recommendation.run_id == second.id, Recommendation.project_a_id == rec.project_a_id,
        Recommendation.project_b_id == rec.project_b_id, Recommendation.kind == rec.kind))
    assert again == 0
    still_pending_old = db.scalar(select(func.count(Recommendation.id)).where(
        Recommendation.run_id == run.id, Recommendation.status == RecommendationStatus.PENDING))
    assert still_pending_old == 0
    assert second.counts["superseded"] > 0


# ---------------------------------------------------------------- approval rules (API)

@pytest.fixture
def fresh_run(scenario, db):
    return CoordinationEngine(db).run(SID)


def _pair_rec(db, run_id, kind=RecommendationKind.JOINT_EXECUTION):
    rec = db.scalars(select(Recommendation).where(Recommendation.run_id == run_id, Recommendation.kind == kind)
                     .order_by(Recommendation.score.desc())).first()
    a = db.get(Project, rec.project_a_id).department.code
    b = db.get(Project, rec.project_b_id).department.code if rec.project_b_id else None
    return rec, a, b


def test_both_departments_must_approve(db, fresh_run, client, make_user, token_for):
    rec, a, b = _pair_rec(db, fresh_run.id)
    ta = token_for(make_user(Role.DEPT_ADMIN, department_code=a))
    tb = token_for(make_user(Role.DEPT_ADMIN, department_code=b))

    r1 = client.post(f"/coordination/recommendations/{rec.id}/decisions", json={"decision": "approve"},
                     headers=auth(ta))
    assert r1.status_code == 200
    assert r1.json()["status"] == "pending" and r1.json()["awaiting_departments"] == [b]

    again = client.post(f"/coordination/recommendations/{rec.id}/decisions", json={"decision": "approve"},
                        headers=auth(ta))
    assert again.status_code == 409  # one decision per department

    r2 = client.post(f"/coordination/recommendations/{rec.id}/decisions", json={"decision": "approve"},
                     headers=auth(tb))
    assert r2.status_code == 200 and r2.json()["status"] == "approved"
    assert {d["department"] for d in r2.json()["decisions"]} == {a, b}
    assert db.scalar(select(func.count(AuditLog.id)).where(AuditLog.action == "recommendation.approve",
                                                           AuditLog.entity_id == str(rec.id))) == 2


def test_rejection_needs_a_reason(db, fresh_run, client, make_user, token_for):
    rec, a, _ = _pair_rec(db, fresh_run.id)
    token = token_for(make_user(Role.DEPT_ADMIN, department_code=a))
    url = f"/coordination/recommendations/{rec.id}/decisions"
    assert client.post(url, json={"decision": "reject"}, headers=auth(token)).status_code == 422
    assert client.post(url, json={"decision": "reject", "note": "   "}, headers=auth(token)).status_code == 422
    r = client.post(url, json={"decision": "reject", "note": "Contractor already mobilised"}, headers=auth(token))
    assert r.status_code == 200 and r.json()["status"] == "rejected"


def test_outsiders_cannot_see_or_decide(db, fresh_run, client, make_user, token_for):
    rec, a, b = _pair_rec(db, fresh_run.id)
    outsider_dept = db.scalar(select(Department.code).where(Department.code.notin_([a, b, "GHMC"]))
                              .order_by(Department.code))
    outsider = token_for(make_user(Role.DEPT_ADMIN, department_code=outsider_dept))
    assert client.get(f"/coordination/recommendations/{rec.id}", headers=auth(outsider)).status_code == 404
    assert client.post(f"/coordination/recommendations/{rec.id}/decisions", json={"decision": "approve"},
                       headers=auth(outsider)).status_code == 404
    listed = client.get("/coordination/recommendations", params={"run_id": fresh_run.id},
                        headers=auth(outsider)).json()
    for item in listed["items"]:  # sees only recommendations involving their own department
        assert outsider_dept in {item["project_a"]["department"], (item["project_b"] or {}).get("department")}


def test_only_department_admins_decide(db, fresh_run, client, make_user, token_for):
    rec, a, _ = _pair_rec(db, fresh_run.id)
    official = token_for(make_user(Role.DEPT_OFFICIAL, department_code=a))
    admin = token_for(make_user(Role.SYSTEM_ADMIN))
    citizen = token_for(make_user(Role.CITIZEN))
    url = f"/coordination/recommendations/{rec.id}/decisions"
    assert client.get(f"/coordination/recommendations/{rec.id}", headers=auth(official)).status_code == 200
    assert client.post(url, json={"decision": "approve"}, headers=auth(official)).status_code == 403
    assert client.post(url, json={"decision": "approve"}, headers=auth(admin)).status_code == 403
    assert client.get("/coordination/recommendations", headers=auth(citizen)).status_code == 403


def test_moratorium_needs_the_road_owner(db, fresh_run, client, make_user, token_for):
    rec, a, _ = _pair_rec(db, fresh_run.id, RecommendationKind.MORATORIUM_VIOLATION)
    assert a != "GHMC"
    ta = token_for(make_user(Role.DEPT_ADMIN, department_code=a))
    tg = token_for(make_user(Role.DEPT_ADMIN, department_code="GHMC"))
    detail = client.get(f"/coordination/recommendations/{rec.id}", headers=auth(tg)).json()
    assert set(detail["required_departments"]) == {a, "GHMC"}
    client.post(f"/coordination/recommendations/{rec.id}/decisions", json={"decision": "approve"}, headers=auth(ta))
    r = client.post(f"/coordination/recommendations/{rec.id}/decisions", json={"decision": "approve"},
                    headers=auth(tg))
    assert r.json()["status"] == "approved"


def test_run_endpoint_map_and_console(scenario, client, make_user, token_for):
    admin = token_for(make_user(Role.SYSTEM_ADMIN))
    official = token_for(make_user(Role.DEPT_OFFICIAL, department_code="HMWSSB"))
    assert client.post("/coordination/runs", json={"scenario_id": SID}, headers=auth(official)).status_code == 403
    r = client.post("/coordination/runs", json={"scenario_id": SID}, headers=auth(admin))
    assert r.status_code == 201 and r.json()["counts"]["recommendations"] > 0

    geo = client.get("/coordination/recommendations/map", params={"scenario_id": SID}, headers=auth(admin)).json()
    assert geo["features"] and geo["features"][0]["geometry"]["type"] == "MultiLineString"

    rec_id = geo["features"][0]["properties"]["id"]
    detail = client.get(f"/coordination/recommendations/{rec_id}", headers=auth(admin)).json()
    assert detail["geometry"]["shared"]["type"] == "MultiLineString"
    assert detail["geometry"]["project_a"] is not None

    assert detail["geometry"]["label_a"] and len(detail["geometry"]["label_a"]) == 2

    summ = client.get("/coordination/summary", params={"scenario_id": SID}, headers=auth(admin)).json()
    assert summ["pending"] > 0 and summ["latest_run_id"] is not None

    page = client.get("/console")
    assert page.status_code == 200 and "Coordination console" in page.text


def test_non_surface_and_same_department_pairs_are_never_recommended(db, run):
    rows = db.execute(text(
        "SELECT pa.department_id = pb.department_id, pa.work_type, pb.work_type FROM recommendations r "
        "JOIN projects pa ON pa.id = r.project_a_id JOIN projects pb ON pb.id = r.project_b_id "
        "WHERE r.run_id = :rid"), {"rid": run.id}).all()
    assert rows
    for same, wa, wb in rows:
        assert not same
        assert wa not in ("sanitation", "traffic_infra") and wb not in ("sanitation", "traffic_infra")
