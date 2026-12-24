"""Run the coordination engine.

    python -m scripts.run_engine --scenario S001
    python -m scripts.run_engine                    # all submitted and approved projects

Optional parameters change the engine's rules, so their effect can be measured:

    python -m scripts.run_engine --scenario S001 --tolerance 30 --window 45
"""

import argparse
import json

from app.config import get_settings
from app.coordination.engine import CoordinationEngine, EngineParams
from app.coordination.snapping import SnapParams
from app.db import session_factory


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenario", help="Only this scenario's projects")
    parser.add_argument("--window", type=int, default=30, help="Coordination window in days (default 30)")
    parser.add_argument("--snap", choices=["hmm", "buffer"], default="hmm",
                        help="Snapping method: hmm (map matching, default) or buffer (simple, for comparison)")
    parser.add_argument("--min-shared", type=float, default=50.0, help="Least shared road in metres (default 50)")
    parser.add_argument("--tolerance", type=float, default=20.0, help="Buffer method: tolerance in metres")
    parser.add_argument("--min-coverage", type=float, default=0.6)
    parser.add_argument("--min-alignment", type=float, default=0.6)
    args = parser.parse_args()

    params = EngineParams(
        window_days=args.window, moratorium_months=get_settings().road_moratorium_months,
        snap_method=args.snap, min_shared_m=args.min_shared,
        snap=SnapParams(tolerance_m=args.tolerance, min_coverage=args.min_coverage,
                        min_alignment=args.min_alignment),
    )
    db = session_factory()()
    try:
        run = CoordinationEngine(db, params).run(args.scenario)
        print(f"Run {run.id} finished")
        print(json.dumps(run.counts, indent=2))
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
