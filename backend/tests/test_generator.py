"""The scenario generator: deterministic, and its ground truth is correct."""

from itertools import combinations

import pytest

from app.simulation.generator import (
    ScenarioConfig,
    ScenarioGenerator,
    Segment,
    add_months,
    interval_gap_days,
)
from app.simulation.roads import demo_grid_graph, graph_to_segment_rows


@pytest.fixture(scope="module")
def network():
    rows = graph_to_segment_rows(demo_grid_graph(rows=14, cols=14))
    return [Segment(id=i + 1, u=r.u, v=r.v, length_m=r.length_m, name=r.name) for i, r in enumerate(rows)]


@pytest.fixture(scope="module")
def scenario(network):
    return ScenarioGenerator(network, ScenarioConfig(n_projects=300, seed=7)).generate()


def test_demo_grid_dedupes_two_way_streets():
    rows = graph_to_segment_rows(demo_grid_graph(rows=3, cols=3))
    assert len(rows) == 12  # 3x3 grid: 6 east-west + 6 north-south segments


def test_interval_gap_and_months():
    from datetime import date as d
    assert interval_gap_days(d(2027, 1, 1), d(2027, 1, 10), d(2027, 1, 5), d(2027, 1, 20)) == 0
    assert interval_gap_days(d(2027, 1, 1), d(2027, 1, 10), d(2027, 1, 20), d(2027, 1, 25)) == 10
    assert add_months(d(2026, 1, 31), 1) == d(2026, 2, 28)


def test_same_seed_gives_identical_scenario(network):
    a = ScenarioGenerator(network, ScenarioConfig(n_projects=200, seed=11)).generate().truth()
    b = ScenarioGenerator(network, ScenarioConfig(n_projects=200, seed=11)).generate().truth()
    c = ScenarioGenerator(network, ScenarioConfig(n_projects=200, seed=12)).generate().truth()
    assert a == b
    assert a != c


def test_project_mix_and_routes(scenario):
    counts = scenario.truth()["counts"]
    assert counts["projects"] == 300
    assert counts["projects_by_kind"]["planted"] == 60
    by_id = {s: True for s in range(1, 10_000)}
    for p in scenario.projects:
        assert p.segment_ids and len(set(p.segment_ids)) == len(p.segment_ids)
        assert all(s in by_id for s in p.segment_ids)
        assert p.planned_end >= p.planned_start and p.latest_acceptable_end > p.planned_end


def test_every_planted_pair_is_a_labelled_opportunity(scenario):
    labelled = {(o["project_a"], o["project_b"]) for o in scenario.opportunities}
    planted = [p for p in scenario.projects if p.kind == "planted"]
    for p in planted:
        assert tuple(sorted((p.reference, p.anchor))) in labelled


def test_hard_negatives_really_are_negative(scenario):
    labelled = {(o["project_a"], o["project_b"]) for o in scenario.opportunities}
    reasons = {n["reason"] for n in scenario.hard_negatives}
    assert reasons == {"temporal", "spatial", "non_disturbing"}
    for n in scenario.hard_negatives:
        assert (n["project_a"], n["project_b"]) not in labelled
        if n["reason"] == "temporal":
            assert n["shared_segment_ids"] and n["gap_days"] > scenario.config.window_days
        if n["reason"] == "spatial":
            assert n["shared_segment_ids"] == []
        if n["reason"] == "non_disturbing":
            assert n["shared_segment_ids"] and n["gap_days"] == 0


def test_ground_truth_matches_brute_force_definition(scenario, network):
    """Check every pair of projects against the written definition, independently of the generator."""
    w = scenario.config.window_days
    lengths = {s.id: s.length_m for s in network}
    expected = set()
    for a, b in combinations(scenario.projects, 2):
        if a.department == b.department or not (a.disturbs_surface and b.disturbs_surface):
            continue
        shared = set(a.segment_ids) & set(b.segment_ids)
        if sum(lengths[s] for s in shared) < scenario.config.min_shared_m:
            continue
        if interval_gap_days(a.planned_start, a.planned_end, b.planned_start, b.planned_end) <= w:
            expected.add(tuple(sorted((a.reference, b.reference))))
    assert {(o["project_a"], o["project_b"]) for o in scenario.opportunities} == expected
    assert len(expected) > 60  # planted ones plus chance overlaps


def test_moratorium_violations_are_inside_the_window(scenario):
    assert scenario.moratorium_violations
    for v in scenario.moratorium_violations:
        assert v["planned_start"] < v["cut_allowed_from"]
    # roads relaid years ago must not produce violations
    old = {str(s) for s, d in scenario.relaid.items() if (scenario.config.horizon_start - d).days > 730}
    assert old and not any(str(v["segment_id"]) in old for v in scenario.moratorium_violations)


def test_too_small_network_is_refused():
    with pytest.raises(ValueError):
        ScenarioGenerator([Segment(id=1, u=1, v=2, length_m=100)], ScenarioConfig())


def test_routes_are_continuous_drives(scenario, network):
    """Each route must be one stroke: consecutive segments share a junction, and no junction repeats."""
    by_id = {s.id: s for s in network}
    for p in scenario.projects:
        segs = [by_id[s] for s in p.segment_ids]
        nodes = []
        for a, b in zip(segs, segs[1:]):
            shared = {a.u, a.v} & {b.u, b.v}
            assert shared, f"{p.reference}: segments {a.id} and {b.id} are not connected"
            nodes.append(next(iter(shared)))
        assert len(nodes) == len(set(nodes)), f"{p.reference} passes a junction twice or branches back"


def test_planted_pairs_share_at_least_the_minimum(scenario):
    for o in scenario.opportunities:
        assert o["shared_length_m"] >= scenario.config.min_shared_m
