"""End to end: demo roads into PostGIS, a scenario into the projects tables."""

import pytest
from sqlalchemy import func, select, text

from app.models import AuditLog, Project, ProjectSegment, Role
from app.simulation.generator import ScenarioConfig, ScenarioGenerator
from app.simulation.persist import load_network, save_scenario
from app.simulation.roads import demo_grid_graph, graph_to_segment_rows, load_segments
from tests.conftest import auth


@pytest.fixture(scope="module")
def loaded_roads():
    from app.db import session_factory

    db = session_factory()()
    rows = graph_to_segment_rows(demo_grid_graph(), source="demo")
    load_segments(db, rows)
    load_segments(db, rows)  # loading twice must not duplicate
    db.close()
    return len(rows)


def test_roads_load_once_with_valid_geometry(db, loaded_roads):
    count = db.scalar(text("SELECT count(*) FROM road_segments WHERE source = 'demo'"))
    assert count == loaded_roads
    assert db.scalar(text("SELECT bool_and(ST_IsValid(geom)) FROM road_segments")) is True
    # stored length (metres) agrees with the geometry
    ratio = db.scalar(text("SELECT avg(ST_Length(geom::geography) / length_m) FROM road_segments"))
    assert 0.97 < ratio < 1.03


def test_scenario_saved_with_noisy_lines_only(db, loaded_roads):
    scenario = ScenarioGenerator(load_network(db), ScenarioConfig(scenario_id="T001", n_projects=120, seed=3)).generate()
    assert save_scenario(db, scenario) == 120

    projects = db.scalar(select(func.count(Project.id)).where(Project.scenario_id == "T001"))
    links = db.scalar(select(func.count()).select_from(ProjectSegment).join(Project)
                      .where(Project.scenario_id == "T001"))
    assert projects == 120
    assert links == 0  # the true segments are in the answer key only; the engine must find them
    assert db.scalar(text("SELECT count(*) FROM projects WHERE scenario_id='T001' AND geom IS NULL")) == 0

    # each submitted line stays close to its true route (noise of a few metres)
    p = scenario.projects[0]
    far = db.scalar(text(
        "SELECT max(ST_Distance(dp.geom::geography, r.route::geography)) FROM projects pr, "
        "LATERAL ST_DumpPoints(pr.geom) dp, "
        "(SELECT ST_Collect(geom) AS route FROM road_segments WHERE id = ANY(:ids)) r "
        "WHERE pr.reference = :ref"), {"ids": p.segment_ids, "ref": p.reference})
    assert far < 30

    assert db.scalar(select(AuditLog.id).where(AuditLog.action == "scenario.generate",
                                               AuditLog.entity_id == "T001")) is not None

    with pytest.raises(ValueError, match="already exists"):
        save_scenario(db, scenario)
    db.rollback()
    assert save_scenario(db, scenario, replace=True) == 120


def test_roads_api_returns_geojson_and_stats(client, loaded_roads, make_user, token_for):
    token = token_for(make_user(Role.DEPT_ADMIN, department_code="GHMC"))
    stats = client.get("/roads/stats", headers=auth(token)).json()
    assert stats["segments"] >= loaded_roads and stats["total_km"] > 0

    r = client.get("/roads", params={"min_lon": 78.42, "min_lat": 17.40, "max_lon": 78.46, "max_lat": 17.43},
                   headers=auth(token))
    assert r.status_code == 200
    fc = r.json()
    assert fc["type"] == "FeatureCollection" and fc["features"]
    assert fc["features"][0]["geometry"]["type"] == "LineString"

    bad = client.get("/roads", params={"min_lon": 78.5, "min_lat": 17.4, "max_lon": 78.4, "max_lat": 17.5},
                     headers=auth(token))
    assert bad.status_code == 422


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"
