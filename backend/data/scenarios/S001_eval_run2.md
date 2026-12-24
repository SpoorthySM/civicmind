# Evaluation: scenario S001, engine run 2

| What | Precision | Recall | F1 | Details |
|---|---|---|---|---|
| Snapping (project, segment) | 0.985 | 0.967 | 0.976 | 368 of 500 projects matched exactly |
| Coordination opportunities | 1.000 | 0.992 | 0.996 | recall: planted 0.99, chance 0.9939 |
| Moratorium violations | 1.000 | 1.000 | 1.000 | 30 found, 0 false, 0 missed |
| Baseline: lines within 50 m | 0.564 | 1.000 | 0.721 | 204 false recommendations; decoys wrongly flagged: non_disturbing 0, spatial 24, temporal 0 |

## Decoys (hard negatives) wrongly recommended by the engine

| Kind | Wrongly recommended | Total | False-alarm rate |
|---|---|---|---|
| non_disturbing | 0 | 29 | 0.000 |
| spatial | 0 | 24 | 0.000 |
| temporal | 0 | 22 | 0.000 |

## Engine score: true recommendations average 84.7, false ones None

| Minimum score | Recommendations kept | Precision | Recall |
|---|---|---|---|
| 0 | 262 | 1.000 | 0.992 |
| 10 | 262 | 1.000 | 0.992 |
| 20 | 262 | 1.000 | 0.992 |
| 30 | 262 | 1.000 | 0.992 |
| 40 | 261 | 1.000 | 0.989 |
| 50 | 256 | 1.000 | 0.970 |
| 60 | 243 | 1.000 | 0.920 |
| 70 | 214 | 1.000 | 0.811 |
| 80 | 166 | 1.000 | 0.629 |
| 90 | 118 | 1.000 | 0.447 |
