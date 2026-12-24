# Evaluation: scenario R103, engine run 6

| What | Precision | Recall | F1 | Details |
|---|---|---|---|---|
| Snapping (project, segment) | 0.988 | 0.970 | 0.979 | 375 of 500 projects matched exactly |
| Coordination opportunities | 0.996 | 0.992 | 0.994 | recall: planted 0.99, chance 0.9925 |
| Moratorium violations | 1.000 | 0.977 | 0.988 | 42 found, 0 false, 1 missed |
| Baseline: lines within 50 m | 0.602 | 1.000 | 0.751 | 155 false recommendations; decoys wrongly flagged: non_disturbing 0, spatial 19, temporal 0 |

## Decoys (hard negatives) wrongly recommended by the engine

| Kind | Wrongly recommended | Total | False-alarm rate |
|---|---|---|---|
| non_disturbing | 0 | 29 | 0.000 |
| spatial | 0 | 19 | 0.000 |
| temporal | 0 | 27 | 0.000 |

## Engine score: true recommendations average 84.0, false ones 67.4

| Minimum score | Recommendations kept | Precision | Recall |
|---|---|---|---|
| 0 | 233 | 0.996 | 0.992 |
| 10 | 233 | 0.996 | 0.992 |
| 20 | 233 | 0.996 | 0.992 |
| 30 | 233 | 0.996 | 0.992 |
| 40 | 229 | 0.996 | 0.974 |
| 50 | 225 | 0.996 | 0.957 |
| 60 | 213 | 0.995 | 0.906 |
| 70 | 184 | 1.000 | 0.786 |
| 80 | 144 | 1.000 | 0.615 |
| 90 | 100 | 1.000 | 0.427 |
