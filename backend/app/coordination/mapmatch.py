"""HMM map matching: the most likely connected route behind a hand-drawn line.

Method: Newson, P. and Krumm, J. (2009). "Hidden Markov Map Matching Through Noise
and Sparseness." Proc. 17th ACM SIGSPATIAL GIS, pp. 336-343.

The drawn line is sampled every ``step_m`` metres. Each sample point is an
*observation*; the road position it really came from is the *hidden state*.

* **Candidates**: for each point, the nearest position on every road segment within
  ``search_radius_m``.
* **Emission probability**: how likely the point is, given the road position. The
  drawing error is assumed Gaussian, so a road 3 m away is far likelier than one 15 m away:
      log P = -0.5 * (distance / sigma_m)^2
* **Transition probability**: how likely it is to move between two candidates of
  consecutive points. Along the true road, the distance driven on the network is about
  the same as the straight distance between the points; jumping to a parallel
  carriageway or turning into a side street and back makes the driven distance much
  longer. So:
      log P = -|network distance - straight distance| / beta_m
* **Viterbi**: dynamic programming finds the sequence of road positions with the
  highest total probability. Because consecutive states are joined by actual network
  routes, the result is a connected path, and tiny junction pieces on that path are
  included automatically.

A segment is reported as matched when the path covers at least half of it, or at
least ``min_end_cover_m``; this keeps a few metres of overshoot at either end of the
line from counting as the next road.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass

import networkx as nx
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.coordination.snapping import SnapMatch

EARTH_RADIUS_M = 6_371_000.0
NEG_INF = float("-inf")


@dataclass(frozen=True)
class HMMParams:
    step_m: float = 20.0           # sample the drawn line every 20 m
    search_radius_m: float = 35.0  # candidate roads per point
    max_candidates: int = 8
    sigma_m: float = 8.0           # expected drawing error when it is not estimated (std. dev.)
    estimate_sigma: bool = False   # estimate it per line (Newson & Krumm 2009): helped only on very sloppy lines
    min_sigma_m: float = 4.0
    beta_m: float = 15.0           # tolerance for route detours
    min_end_cover_m: float = 25.0
    min_end_cover_frac: float = 0.5
    route_cutoff_m: float = 1500.0  # longest network distance considered between two points


class RoadGraph:
    """The road network as a graph, with each segment's geometry direction known."""

    def __init__(self, db: Session):
        rows = db.execute(text(
            "SELECT id, u, v, length_m, round(ST_X(ST_StartPoint(geom))::numeric, 7), "
            "round(ST_Y(ST_StartPoint(geom))::numeric, 7), round(ST_X(ST_EndPoint(geom))::numeric, 7), "
            "round(ST_Y(ST_EndPoint(geom))::numeric, 7) FROM road_segments")).all()
        self.length: dict[int, float] = {}
        self.ends: dict[int, tuple[int, int]] = {}   # (node at geometry start, node at geometry end)
        point_sets: dict[int, list[set]] = defaultdict(list)
        raw = {}
        for sid, u, v, length, x1, y1, x2, y2 in rows:
            p1, p2 = (float(x1), float(y1)), (float(x2), float(y2))
            raw[sid] = (u, v, p1, p2)
            self.length[sid] = float(length)
            point_sets[u].append({p1, p2})
            point_sets[v].append({p1, p2})
        coord = {}
        for n, sets in point_sets.items():
            common = set.intersection(*sets)
            if len(common) == 1:
                coord[n] = next(iter(common))
        self.graph = nx.Graph()
        self._edge_segment: dict[tuple[int, int], int] = {}
        for sid, (u, v, p1, p2) in raw.items():
            if coord.get(u) == p1 or coord.get(v) == p2:
                self.ends[sid] = (u, v)
            elif coord.get(u) == p2 or coord.get(v) == p1:
                self.ends[sid] = (v, u)
            else:
                self.ends[sid] = (u, v)
            if u == v:
                continue
            key = (min(u, v), max(u, v))
            if key not in self._edge_segment or self.length[sid] < self.length[self._edge_segment[key]]:
                self._edge_segment[key] = sid
                self.graph.add_edge(u, v, weight=self.length[sid])
        self._dist_cache: dict[int, dict[int, float]] = {}

    def dist_from(self, node: int, cutoff: float) -> dict[int, float]:
        d = self._dist_cache.get(node)
        if d is None:
            d = nx.single_source_dijkstra_path_length(self.graph, node, cutoff=cutoff, weight="weight") \
                if node in self.graph else {node: 0.0}
            self._dist_cache[node] = d
        return d

    def segment_between(self, a: int, b: int) -> int:
        return self._edge_segment[(min(a, b), max(a, b))]

    def route(self, sa: int, pa: float, sb: int, pb: float, cutoff: float) -> tuple[float, int, int]:
        """Shortest network distance from position ``pa`` on segment ``sa`` to ``pb`` on ``sb``.
        Returns (distance, exit node of sa, entry node of sb); exit/entry are -1 on the same segment."""
        if sa == sb:
            return abs(pb - pa), -1, -1
        best = (math.inf, -1, -1)
        la, lb = self.length[sa], self.length[sb]
        (a0, a1), (b0, b1) = self.ends[sa], self.ends[sb]
        for na, da in ((a0, pa), (a1, la - pa)):
            reach = self.dist_from(na, cutoff)
            for nb, db_ in ((b0, pb), (b1, lb - pb)):
                g = reach.get(nb)
                if g is not None and da + g + db_ < best[0]:
                    best = (da + g + db_, na, nb)
        return best


_OBS_SQL = text(
    """
    WITH parts AS (
        SELECT p.id AS pid, d.path[1] AS part, d.geom AS line
        FROM projects p, LATERAL ST_Dump(p.geom) d
        WHERE p.id = ANY(:ids)
    ),
    pts AS MATERIALIZED (   -- compute each sample point once, not once per use below
        SELECT pid, part, i,
               ST_LineInterpolatePoint(line, CASE WHEN n = 0 THEN 0 ELSE i::float8 / n END) AS pt
        FROM (SELECT *, GREATEST(1, ceil(ST_Length(line::geography) / :step))::int AS n FROM parts) x,
             LATERAL generate_series(0, n) AS i
    )
    SELECT pts.pid, pts.part, pts.i, ST_X(pt), ST_Y(pt), c.id, c.dist, c.frac
    FROM pts
    LEFT JOIN LATERAL (
        SELECT s.id, ST_Distance(s.geom::geography, pt::geography) AS dist, ST_LineLocatePoint(s.geom, pt) AS frac
        FROM road_segments s
        WHERE s.geom && ST_Expand(pt, :pad) AND ST_DWithin(s.geom::geography, pt::geography, :radius)
        ORDER BY s.geom <-> pt
        LIMIT :k
    ) c ON true
    ORDER BY pts.pid, pts.part, pts.i
    """
)


def _metres(p: tuple[float, float], q: tuple[float, float]) -> float:
    lat = math.radians((p[1] + q[1]) / 2)
    dx = math.radians(q[0] - p[0]) * EARTH_RADIUS_M * math.cos(lat)
    dy = math.radians(q[1] - p[1]) * EARTH_RADIUS_M
    return math.hypot(dx, dy)


class HMMMatcher:
    def __init__(self, db: Session, params: HMMParams | None = None, graph: RoadGraph | None = None):
        self.db = db
        self.p = params or HMMParams()
        self.g = graph or RoadGraph(db)

    def _observations(self, project_ids: list[int]) -> dict[tuple[int, int], list[tuple]]:
        """(project, part) -> ordered list of (point_xy, [(segment, position_m, distance_m), ...])."""
        rows = self.db.execute(_OBS_SQL, {"ids": project_ids, "step": self.p.step_m,
                                          "radius": self.p.search_radius_m, "k": self.p.max_candidates,
                                          "pad": self.p.search_radius_m / 111_000 * 1.5}).all()
        obs: dict[tuple[int, int], dict[int, tuple]] = defaultdict(dict)
        for pid, part, i, x, y, sid, dist, frac in rows:
            key = (pid, part)
            if i not in obs[key]:
                obs[key][i] = ((x, y), [])
            if sid is not None:
                obs[key][i][1].append((sid, frac * self.g.length[sid], dist))
        return {k: [v[i] for i in sorted(v)] for k, v in obs.items()}

    def sigma_for(self, points: list[tuple]) -> float:
        """Drawing error for one line: 1.4826 x the median distance from its points to the nearest road
        (a robust estimate of a Gaussian's standard deviation; Newson & Krumm 2009, section 4.1)."""
        if not self.p.estimate_sigma:
            return self.p.sigma_m
        nearest = sorted(min(d for _, _, d in cands) for _, cands in points if cands)
        if not nearest:
            return self.p.sigma_m
        return max(self.p.min_sigma_m, 1.4826 * nearest[len(nearest) // 2])

    def _viterbi(self, points: list[tuple]) -> list[list[tuple[int, float]]]:
        """Most likely state sequence(s). A new chain starts where no transition is possible."""
        s2 = 2 * self.sigma_for(points) ** 2
        chains: list[list[tuple[int, float]]] = []
        prev: list[tuple] | None = None    # candidates of the previous usable point
        prev_xy = None
        scores: list[float] = []
        back: list[list[int]] = []
        layers: list[list[tuple]] = []

        def close_chain():
            if not layers:
                return
            j = max(range(len(scores)), key=scores.__getitem__)
            path = []
            for t in range(len(layers) - 1, -1, -1):
                sid, pos, _ = layers[t][j]
                path.append((sid, pos))
                j = back[t][j]
            chains.append(path[::-1])

        for xy, cands in points:
            if not cands:
                continue
            emission = [-(d * d) / s2 for _, _, d in cands]
            if prev is None:
                scores, back, layers = list(emission), [[-1] * len(cands)], [cands]
            else:
                straight = _metres(prev_xy, xy)
                cutoff = min(self.p.route_cutoff_m, 3 * straight + 300)
                new_scores, new_back = [], []
                for j, (sb, pb, _) in enumerate(cands):
                    best, arg = NEG_INF, -1
                    for i, (sa, pa, _) in enumerate(prev):
                        if scores[i] == NEG_INF:
                            continue
                        d_route = self.g.route(sa, pa, sb, pb, cutoff)[0]
                        if d_route == math.inf:
                            continue
                        val = scores[i] - abs(d_route - straight) / self.p.beta_m
                        if val > best:
                            best, arg = val, i
                    new_scores.append(best + emission[j] if arg >= 0 else NEG_INF)
                    new_back.append(arg)
                if all(v == NEG_INF for v in new_scores):   # no way through: end this chain, start another
                    close_chain()
                    scores, back, layers = list(emission), [[-1] * len(cands)], [cands]
                else:
                    scores = new_scores
                    back.append(new_back)
                    layers.append(cands)
            prev, prev_xy = cands, xy
        close_chain()
        return chains

    def _covered(self, chain: list[tuple[int, float]]) -> dict[int, float]:
        """Metres of each segment that the matched path runs along."""
        intervals: dict[int, list[tuple[float, float]]] = defaultdict(list)
        for (sa, pa), (sb, pb) in zip(chain, chain[1:]):
            if sa == sb:
                intervals[sa].append((min(pa, pb), max(pa, pb)))
                continue
            _, na, nb = self.g.route(sa, pa, sb, pb, self.p.route_cutoff_m)
            if na < 0:
                continue
            a0, _ = self.g.ends[sa]
            intervals[sa].append((0.0, pa) if na == a0 else (pa, self.g.length[sa]))
            b0, _ = self.g.ends[sb]
            intervals[sb].append((0.0, pb) if nb == b0 else (pb, self.g.length[sb]))
            if na != nb:
                nodes = nx.dijkstra_path(self.g.graph, na, nb, weight="weight")
                for x, y in zip(nodes, nodes[1:]):
                    s = self.g.segment_between(x, y)
                    intervals[s].append((0.0, self.g.length[s]))
        covered = {}
        for s, ivs in intervals.items():
            ivs.sort()
            total, cur_a, cur_b = 0.0, *ivs[0]
            for a, b in ivs[1:]:
                if a > cur_b:
                    total += cur_b - cur_a
                    cur_a, cur_b = a, b
                else:
                    cur_b = max(cur_b, b)
            covered[s] = total + (cur_b - cur_a)
        return covered

    def match(self, project_ids: list[int]) -> list[SnapMatch]:
        out = []
        for (pid, _part), points in self._observations(project_ids).items():
            seen: dict[int, float] = {}
            for chain in self._viterbi(points):
                for s, metres in self._covered(chain).items():
                    seen[s] = max(seen.get(s, 0.0), metres)
            for s, metres in seen.items():
                length = self.g.length[s]
                if metres >= self.p.min_end_cover_m or metres >= self.p.min_end_cover_frac * length:
                    out.append(SnapMatch(project_id=pid, segment_id=s,
                                         coverage=min(1.0, metres / length) if length else 1.0, alignment=1.0))
        # a project drawn in several parts may list a segment twice
        best: dict[tuple[int, int], SnapMatch] = {}
        for m in out:
            k = (m.project_id, m.segment_id)
            if k not in best or m.coverage > best[k].coverage:
                best[k] = m
        return list(best.values())
