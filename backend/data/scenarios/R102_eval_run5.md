# Evaluation: scenario R102, engine run 5

| What | Precision | Recall | F1 | Details |
|---|---|---|---|---|
| Snapping (project, segment) | 0.989 | 0.973 | 0.981 | 400 of 500 projects matched exactly |
| Coordination opportunities | 1.000 | 0.984 | 0.992 | recall: planted 0.98, chance 0.9873 |
| Moratorium violations | 1.000 | 1.000 | 1.000 | 35 found, 0 false, 0 missed |
| Baseline: lines within 50 m | 0.588 | 1.000 | 0.741 | 180 false recommendations; decoys wrongly flagged: non_disturbing 0, spatial 20, temporal 0 |

## Decoys (hard negatives) wrongly recommended by the engine

| Kind | Wrongly recommended | Total | False-alarm rate |
|---|---|---|---|
| non_disturbing | 0 | 26 | 0.000 |
| spatial | 0 | 20 | 0.000 |
| temporal | 0 | 29 | 0.000 |

## Engine score: true recommendations average 81.6, false ones None

| Minimum score | Recommendations kept | Precision | Recall |
|---|---|---|---|
| 0 | 253 | 1.000 | 0.984 |
| 10 | 253 | 1.000 | 0.984 |
| 20 | 253 | 1.000 | 0.984 |
| 30 | 253 | 1.000 | 0.984 |
| 40 | 249 | 1.000 | 0.969 |
| 50 | 246 | 1.000 | 0.957 |
| 60 | 221 | 1.000 | 0.860 |
| 70 | 195 | 1.000 | 0.759 |
| 80 | 142 | 1.000 | 0.552 |
| 90 | 94 | 1.000 | 0.366 |
