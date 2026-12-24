# Evaluation: scenario R101, engine run 4

| What | Precision | Recall | F1 | Details |
|---|---|---|---|---|
| Snapping (project, segment) | 0.986 | 0.968 | 0.977 | 383 of 500 projects matched exactly |
| Coordination opportunities | 1.000 | 0.996 | 0.998 | recall: planted 1.0, chance 0.9925 |
| Moratorium violations | 1.000 | 0.897 | 0.946 | 26 found, 0 false, 3 missed |
| Baseline: lines within 50 m | 0.555 | 1.000 | 0.714 | 186 false recommendations; decoys wrongly flagged: non_disturbing 0, spatial 22, temporal 0 |

## Decoys (hard negatives) wrongly recommended by the engine

| Kind | Wrongly recommended | Total | False-alarm rate |
|---|---|---|---|
| non_disturbing | 0 | 22 | 0.000 |
| spatial | 0 | 22 | 0.000 |
| temporal | 0 | 31 | 0.000 |

## Engine score: true recommendations average 83.3, false ones None

| Minimum score | Recommendations kept | Precision | Recall |
|---|---|---|---|
| 0 | 231 | 1.000 | 0.996 |
| 10 | 231 | 1.000 | 0.996 |
| 20 | 231 | 1.000 | 0.996 |
| 30 | 231 | 1.000 | 0.996 |
| 40 | 226 | 1.000 | 0.974 |
| 50 | 223 | 1.000 | 0.961 |
| 60 | 209 | 1.000 | 0.901 |
| 70 | 183 | 1.000 | 0.789 |
| 80 | 141 | 1.000 | 0.608 |
| 90 | 98 | 1.000 | 0.422 |
