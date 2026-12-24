# Evaluation: scenario S001, engine run 3

| What | Precision | Recall | F1 | Details |
|---|---|---|---|---|
| Snapping (project, segment) | 0.779 | 0.944 | 0.854 | 67 of 500 projects matched exactly |
| Coordination opportunities | 0.879 | 0.992 | 0.932 | recall: planted 1.0, chance 0.9878 |
| Moratorium violations | 0.906 | 0.967 | 0.935 | 29 found, 3 false, 1 missed |
| Baseline: lines within 50 m | 0.564 | 1.000 | 0.721 | 204 false recommendations; decoys wrongly flagged: non_disturbing 0, spatial 24, temporal 0 |

## Decoys (hard negatives) wrongly recommended by the engine

| Kind | Wrongly recommended | Total | False-alarm rate |
|---|---|---|---|
| non_disturbing | 0 | 29 | 0.000 |
| spatial | 3 | 24 | 0.125 |
| temporal | 0 | 22 | 0.000 |

## Engine score: true recommendations average 87.0, false ones 74.5

| Minimum score | Recommendations kept | Precision | Recall |
|---|---|---|---|
| 0 | 298 | 0.879 | 0.992 |
| 10 | 298 | 0.879 | 0.992 |
| 20 | 298 | 0.879 | 0.992 |
| 30 | 298 | 0.879 | 0.992 |
| 40 | 297 | 0.879 | 0.989 |
| 50 | 292 | 0.880 | 0.974 |
| 60 | 278 | 0.888 | 0.936 |
| 70 | 242 | 0.921 | 0.845 |
| 80 | 194 | 0.943 | 0.693 |
| 90 | 143 | 0.965 | 0.523 |
