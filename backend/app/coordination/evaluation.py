"""Scoring an engine run against a scenario's answer key.

Four questions, each with its own numbers:

1. **Snapping**: did the engine recover the right road segments from the noisy lines?
   (precision and recall over (project, segment) pairs)
2. **Opportunities**: did it recommend exactly the pairs the answer key lists?
   (precision, recall, F1; recall reported separately for planted and chance overlaps)
3. **Hard negatives**: how many of the deliberate decoys did it wrongly recommend, by kind?
4. **Moratorium**: did it flag the right projects?

The engine's own score is also checked: true recommendations should score higher than
false ones, and a precision/recall table over score thresholds shows how officials
could filter the list.
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session, aliased

from app.models import Project, ProjectSegment, Recommendation, RecommendationKind, RecommendationStatus


def _prf(tp: int, fp: int, fn: int) -> dict:
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": round(precision, 4),
            "recall": round(recall, 4), "f1": round(f1, 4)}


_BASELINE_SQL = text(
    """
    SELECT a.reference, b.reference
    FROM projects a
    JOIN projects b
      ON a.scenario_id = b.scenario_id AND a.id < b.id AND a.department_id <> b.department_id
     AND a.geom && ST_Expand(b.geom, :pad_deg)
     AND ST_DWithin(a.geom::geography, b.geom::geography, :radius)
    WHERE a.scenario_id = :sid
      AND (a.requires_excavation OR a.work_type = 'road_resurfacing')
      AND (b.requires_excavation OR b.work_type = 'road_resurfacing')
      AND GREATEST(0, GREATEST(a.planned_start, b.planned_start) - LEAST(a.planned_end, b.planned_end)) <= :window
    """
)


def baseline_pairs(db: Session, scenario_id: str, radius_m: float, window_days: int) -> set[tuple[str, str]]:
    """The naive approach: any two projects whose lines come within ``radius_m`` of each other.
    Same work-type and date rules as the engine, so only the spatial method differs."""
    rows = db.execute(_BASELINE_SQL, {"sid": scenario_id, "radius": radius_m, "window": window_days,
                                      "pad_deg": radius_m / 111_000 * 1.5}).all()
    return {tuple(sorted(r)) for r in rows}


def evaluate_run(db: Session, run_id: int, truth: dict, examples: int = 10,
                 baseline_radius_m: float | None = 50.0) -> dict:
    sid = truth["scenario_id"]
    ref_of = dict(db.execute(select(Project.id, Project.reference).where(Project.scenario_id == sid)).all())

    # 1. snapping
    engine_segs: dict[str, set[int]] = defaultdict(set)
    for pid, seg in db.execute(select(ProjectSegment.project_id, ProjectSegment.segment_id)
                               .where(ProjectSegment.run_id == run_id)).all():
        if pid in ref_of:
            engine_segs[ref_of[pid]].add(seg)
    tp = fp = fn = perfect = 0
    for ref, info in truth["projects"].items():
        true = set(info["segment_ids"])
        got = engine_segs.get(ref, set())
        tp += len(true & got)
        fp += len(got - true)
        fn += len(true - got)
        perfect += got == true
    snapping = _prf(tp, fp, fn) | {"projects_matched_exactly": perfect, "projects": len(truth["projects"])}

    # load the run's recommendations as (kind, ref_a, ref_b or None, score)
    pa, pb = aliased(Project), aliased(Project)
    rows = db.execute(
        select(Recommendation.kind, pa.reference, pb.reference, Recommendation.score, Recommendation.gap_days,
               Recommendation.shared_length_m)
        .join(pa, pa.id == Recommendation.project_a_id)
        .outerjoin(pb, pb.id == Recommendation.project_b_id)
        .where(or_(Recommendation.run_id == run_id,
                   # decisions taken earlier still count as this engine's recommendations: later runs
                   # deliberately do not raise decided items again
                   (Recommendation.status.in_((RecommendationStatus.APPROVED, RecommendationStatus.REJECTED))
                    & pa.scenario_id.__eq__(sid))))).all()

    pair_scores: dict[tuple[str, str], float] = {}
    pair_info: dict[tuple[str, str], dict] = {}
    flagged_moratorium: dict[str, float] = {}
    for kind, a, b, score, gap, shared in rows:
        if kind == RecommendationKind.MORATORIUM_VIOLATION:
            flagged_moratorium[a] = score
        else:
            key = tuple(sorted((a, b)))
            pair_scores[key] = score
            pair_info[key] = {"score": score, "gap_days": gap, "shared_length_m": shared}

    # 2. opportunities
    truth_pairs = {(o["project_a"], o["project_b"]): o for o in truth["opportunities"]}
    predicted = set(pair_scores)
    actual = set(truth_pairs)
    opp = _prf(len(predicted & actual), len(predicted - actual), len(actual - predicted))
    planted = {k for k, o in truth_pairs.items() if o["planted"]}
    chance = actual - planted
    opp["recall_planted"] = round(len(planted & predicted) / len(planted), 4) if planted else None
    opp["recall_chance"] = round(len(chance & predicted) / len(chance), 4) if chance else None

    # 3. hard negatives
    hard = defaultdict(lambda: {"total": 0, "wrongly_recommended": 0})
    for n in truth["hard_negatives"]:
        key = (n["project_a"], n["project_b"])
        hard[n["reason"]]["total"] += 1
        hard[n["reason"]]["wrongly_recommended"] += key in predicted
    hard_out = {r: v | {"false_alarm_rate": round(v["wrongly_recommended"] / v["total"], 4)}
                for r, v in sorted(hard.items())}

    baseline = None
    if baseline_radius_m:
        window = truth["config"]["window_days"]
        bp = baseline_pairs(db, sid, baseline_radius_m, window)
        baseline = _prf(len(bp & actual), len(bp - actual), len(actual - bp)) | {
            "method": f"lines within {baseline_radius_m:g} m", "radius_m": baseline_radius_m,
            "hard_negatives_wrongly_recommended": {
                r: sum(1 for n in truth["hard_negatives"]
                       if n["reason"] == r and (n["project_a"], n["project_b"]) in bp)
                for r in sorted({n["reason"] for n in truth["hard_negatives"]})},
        }

    # 4. moratorium (per project)
    truth_mor = {v["project"] for v in truth["moratorium_violations"]}
    got_mor = set(flagged_moratorium)
    moratorium = _prf(len(truth_mor & got_mor), len(got_mor - truth_mor), len(truth_mor - got_mor))

    # score quality
    tp_scores = [pair_scores[k] for k in predicted & actual]
    fp_scores = [pair_scores[k] for k in predicted - actual]
    thresholds = []
    for t in range(0, 100, 10):
        kept = {k for k, s in pair_scores.items() if s >= t}
        row = _prf(len(kept & actual), len(kept - actual), len(actual - kept))
        thresholds.append({"min_score": t, "recommendations": len(kept), "precision": row["precision"],
                           "recall": row["recall"]})

    def _ex(keys, source):
        out = []
        for k in sorted(keys)[:examples]:
            item = {"project_a": k[0], "project_b": k[1]}
            item.update(source.get(k, {}))
            if source is truth_pairs:
                item = {key: item[key] for key in ("project_a", "project_b", "gap_days", "shared_length_m",
                                                    "planted", "shared_segment_ids") if key in item}
            out.append(item)
        return out

    return {
        "scenario_id": sid,
        "run_id": run_id,
        "snapping": snapping,
        "opportunities": opp,
        "baseline": baseline,
        "hard_negatives": hard_out,
        "moratorium": moratorium,
        "score_quality": {
            "mean_score_true": round(sum(tp_scores) / len(tp_scores), 1) if tp_scores else None,
            "mean_score_false": round(sum(fp_scores) / len(fp_scores), 1) if fp_scores else None,
            "thresholds": thresholds,
        },
        "errors": {
            "missed_opportunities": _ex(actual - predicted, truth_pairs),
            "false_recommendations": _ex(predicted - actual, pair_info),
        },
    }


def to_markdown(result: dict) -> str:
    s, o, m = result["snapping"], result["opportunities"], result["moratorium"]
    lines = [
        f"# Evaluation: scenario {result['scenario_id']}, engine run {result['run_id']}",
        "",
        "| What | Precision | Recall | F1 | Details |",
        "|---|---|---|---|---|",
        f"| Snapping (project, segment) | {s['precision']:.3f} | {s['recall']:.3f} | {s['f1']:.3f} | "
        f"{s['projects_matched_exactly']} of {s['projects']} projects matched exactly |",
        f"| Coordination opportunities | {o['precision']:.3f} | {o['recall']:.3f} | {o['f1']:.3f} | "
        f"recall: planted {o['recall_planted']}, chance {o['recall_chance']} |",
        f"| Moratorium violations | {m['precision']:.3f} | {m['recall']:.3f} | {m['f1']:.3f} | "
        f"{m['tp']} found, {m['fp']} false, {m['fn']} missed |",
    ]
    b = result.get("baseline")
    if b:
        lines += [
            f"| Baseline: {b['method']} | {b['precision']:.3f} | {b['recall']:.3f} | {b['f1']:.3f} | "
            f"{b['fp']} false recommendations; decoys wrongly flagged: "
            + ", ".join(f"{k} {v}" for k, v in b["hard_negatives_wrongly_recommended"].items()) + " |",
        ]
    lines += [
        "",
        "## Decoys (hard negatives) wrongly recommended by the engine",
        "",
        "| Kind | Wrongly recommended | Total | False-alarm rate |",
        "|---|---|---|---|",
    ]
    for reason, v in result["hard_negatives"].items():
        lines.append(f"| {reason} | {v['wrongly_recommended']} | {v['total']} | {v['false_alarm_rate']:.3f} |")
    q = result["score_quality"]
    lines += [
        "",
        f"## Engine score: true recommendations average {q['mean_score_true']}, "
        f"false ones {q['mean_score_false']}",
        "",
        "| Minimum score | Recommendations kept | Precision | Recall |",
        "|---|---|---|---|",
    ]
    for t in q["thresholds"]:
        lines.append(f"| {t['min_score']} | {t['recommendations']} | {t['precision']:.3f} | {t['recall']:.3f} |")
    return "\n".join(lines) + "\n"
