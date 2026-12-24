"""Score an engine run against a scenario's answer key.

    python -m scripts.evaluate --scenario S001              # latest run of S001
    python -m scripts.evaluate --scenario S001 --run 7

Writes data/scenarios/<id>_eval_run<N>.json (all numbers and example errors)
and .md (tables ready for the report), and prints the tables.
"""

import argparse
import json
import sys
from pathlib import Path

from app.coordination.engine import latest_run_id
from app.coordination.evaluation import evaluate_run, to_markdown
from app.db import session_factory


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenario", required=True)
    parser.add_argument("--run", type=int, help="Engine run id (default: latest for the scenario)")
    parser.add_argument("--dir", type=Path, default=Path("data/scenarios"))
    args = parser.parse_args()

    truth_path = args.dir / f"{args.scenario}_truth.json"
    if not truth_path.exists():
        print(f"No answer key at {truth_path}. Generate the scenario first.", file=sys.stderr)
        return 1
    truth = json.loads(truth_path.read_text())

    db = session_factory()()
    try:
        run_id = args.run or latest_run_id(db, args.scenario)
        if run_id is None:
            print(f"No engine run for {args.scenario}. Run: python -m scripts.run_engine --scenario "
                  f"{args.scenario}", file=sys.stderr)
            return 1
        result = evaluate_run(db, run_id, truth)
    finally:
        db.close()

    stem = args.dir / f"{args.scenario}_eval_run{run_id}"
    stem.with_suffix(".json").write_text(json.dumps(result, indent=2))
    md = to_markdown(result)
    stem.with_suffix(".md").write_text(md)
    print(md)
    print(f"Saved {stem.with_suffix('.json')} and {stem.with_suffix('.md')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
