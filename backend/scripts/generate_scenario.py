"""Generate a synthetic scenario of departmental projects, with ground truth.

    python -m scripts.generate_scenario --id S001 --projects 500 --seed 42

Writes the projects to the database (tagged with the scenario id) and the
ground truth to data/scenarios/<id>_truth.json. The same seed on the same road
network always gives the same scenario.
"""

import argparse
import json
from datetime import date
from pathlib import Path

from app.config import get_settings
from app.db import session_factory
from app.simulation.generator import ScenarioConfig, ScenarioGenerator
from app.simulation.persist import load_network, save_scenario


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--id", dest="scenario_id", default="S001")
    parser.add_argument("--projects", type=int, default=500)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--start", type=date.fromisoformat, default=date(2027, 1, 1), help="Horizon start date")
    parser.add_argument("--days", type=int, default=180, help="Horizon length in days")
    parser.add_argument("--window", type=int, default=30, help="Coordination window in days")
    parser.add_argument("--min-shared", type=float, default=50.0,
                        help="Least shared road (m) for a pair to count as an opportunity (default 50)")
    parser.add_argument("--source", help="Use only this loaded network: osm, demo or demo_complex")
    parser.add_argument("--noise", type=float, default=5.0,
                        help="How far submitted lines wander off the road, in metres (std. dev., default 5)")
    parser.add_argument("--out", type=Path, default=Path("data/scenarios"))
    parser.add_argument("--replace", action="store_true", help="Overwrite an existing scenario with this id")
    args = parser.parse_args()

    cfg = ScenarioConfig(
        scenario_id=args.scenario_id, seed=args.seed, n_projects=args.projects,
        horizon_start=args.start, horizon_days=args.days, window_days=args.window,
        moratorium_months=get_settings().road_moratorium_months, line_noise_m=args.noise, min_shared_m=args.min_shared,
    )
    db = session_factory()()
    try:
        network = load_network(db, source=args.source)
        print(f"Road network: {len(network)} segments")
        scenario = ScenarioGenerator(network, cfg).generate()
        written = save_scenario(db, scenario, replace=args.replace)
    finally:
        db.close()

    truth = scenario.truth()
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / f"{cfg.scenario_id}_truth.json"
    path.write_text(json.dumps(truth, indent=2))
    print(f"Wrote {written} projects to the database and ground truth to {path}")
    print(json.dumps(truth["counts"], indent=2))
    load = truth["counts"]["projects_per_segment"]
    if load > 2.0:
        print(f"\nWarning: each road segment carries {load} projects on average, far busier than a real "
              "city. Chance overlaps will swamp the planted ones. Use fewer projects or a larger network.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
