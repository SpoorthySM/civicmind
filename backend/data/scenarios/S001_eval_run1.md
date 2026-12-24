# Evaluation: scenario S001, engine run 1

| What | Precision | Recall | F1 | Details |
|---|---|---|---|---|
| Snapping (project, segment) | 0.826 | 0.953 | 0.885 | 54 of 500 projects matched exactly |
| Coordination opportunities | 0.879 | 1.000 | 0.936 | recall: planted 1.0, chance 1.0 |
| Moratorium violations | 0.966 | 0.933 | 0.949 | 28 found, 1 false, 2 missed |
| Baseline: lines within 50 m | 0.642 | 1.000 | 0.782 | 142 false recommendations; decoys wrongly flagged: non_disturbing 0, spatial 29, temporal 0 |

## Decoys (hard negatives) wrongly recommended by the engine

| Kind | Wrongly recommended | Total | False-alarm rate |
|---|---|---|---|
| non_disturbing | 0 | 24 | 0.000 |
| spatial | 11 | 29 | 0.379 |
| temporal | 0 | 22 | 0.000 |

## Engine score: true recommendations average 88.4, false ones 69.7

| Minimum score | Recommendations kept | Precision | Recall |
|---|---|---|---|
| 0 | 290 | 0.879 | 1.000 |
| 10 | 290 | 0.879 | 1.000 |
| 20 | 290 | 0.879 | 1.000 |
| 30 | 289 | 0.879 | 0.996 |
| 40 | 286 | 0.888 | 0.996 |
| 50 | 281 | 0.890 | 0.980 |
| 60 | 271 | 0.900 | 0.957 |
| 70 | 238 | 0.937 | 0.875 |
| 80 | 205 | 0.951 | 0.765 |
| 90 | 158 | 0.962 | 0.596 |
