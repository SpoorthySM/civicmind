"""HMM map matching on the harder network (divided roads, service roads, tiny pieces).

This network reproduces what went wrong on the real Hyderabad roads with the buffer
method, so these tests pin down that map matching fixes it.
"""

import pytest

from app.coordination.engine import CoordinationEngine, EngineParams
from app.coordination.evaluation import evaluate_run
from app.simulation.generator import ScenarioConfig, ScenarioGenerator
from app.simulation.persist import load_network, save_scenario
from app.simulation.roads import demo_complex_graph, graph_to_segment_rows, load_segments

SID = "X900"


@pytest.fixture(scope="module")
def scenario():
    from app.db import session_factory

    db = session_factory()()
    rows = graph_to_segment_rows(demo_complex_graph(rows=22, cols=22), source="demo_complex")
    assert sum(r.length_m < 30 for r in rows) / len(rows) > 0.2   # like real OSM: many tiny pieces
    load_segments(db, rows)
    sc = ScenarioGenerator(load_network(db, source="demo_complex"),
                           ScenarioConfig(scenario_id=SID, n_projects=220, seed=5)).generate()
    save_scenario(db, sc, replace=True)
    db.close()
    return sc


@pytest.fixture(scope="module")
def results(scenario):
    from app.db import session_factory

    db = session_factory()()
    out = {}
    for method in ("buffer", "hmm"):
        run = CoordinationEngine(db, EngineParams(snap_method=method)).run(SID)
        out[method] = evaluate_run(db, run.id, scenario.truth())
    db.close()
    return out


def test_buffer_method_struggles_on_real_looking_roads(results):
    b = results["buffer"]
    assert b["snapping"]["precision"] < 0.9                    # matches parallel and tiny roads too
    assert b["hard_negatives"]["spatial"]["wrongly_recommended"] > 0


def test_map_matching_fixes_it(results):
    h, b = results["hmm"], results["buffer"]
    assert h["snapping"]["precision"] > 0.97 and h["snapping"]["recall"] > 0.95
    assert h["snapping"]["precision"] > b["snapping"]["precision"] + 0.1
    assert h["opportunities"]["precision"] > 0.97 and h["opportunities"]["recall"] > 0.97
    assert h["hard_negatives"]["spatial"]["wrongly_recommended"] == 0
    assert h["moratorium"]["precision"] >= b["moratorium"]["precision"]


def test_map_matching_handles_a_divided_road(scenario):
    """A line drawn along one carriageway of a divided avenue matches that carriageway only."""
    from app.db import session_factory
    from app.coordination.mapmatch import HMMMatcher
    from app.models import Project
    from sqlalchemy import select

    db = session_factory()()
    names = {s.id: s for s in load_network(db, with_geometry=False, source="demo_complex")}
    on_avenue = [p for p in scenario.projects
                 if sum(1 for s in p.segment_ids if (names[s].name or "").startswith("Demo Avenue")) >= 3]
    assert on_avenue
    checked = 0
    for p in on_avenue[:10]:
        pid = db.scalar(select(Project.id).where(Project.reference == p.reference))
        got = {m.segment_id for m in HMMMatcher(db).match([pid])}
        true_avenue = {s for s in p.segment_ids if (names[s].name or "").startswith("Demo Avenue")}
        assert true_avenue <= got
        other_side = {s for s in got - set(p.segment_ids) if (names[s].name or "").startswith("Demo Avenue")}
        assert not other_side, f"{p.reference} also matched the opposite carriageway: {other_side}"
        checked += 1
    db.close()
    assert checked
