"""Synthetic scenario generator for evaluating the coordination engine.

Real departmental work schedules are not available, so this module creates
realistic ones on the real (or demo) road network, with known answers:

* **Planted opportunities**: two departments plan surface-disturbing work on
  shared road segments within the coordination window. The engine should find these.
* **Hard negatives** that a naive engine would wrongly flag:
  - ``temporal``: same road, but months apart;
  - ``spatial``: same dates, on an adjacent road that shares no segment;
  - ``non_disturbing``: same road and dates, but the work does not open the road
    (sanitation, traffic signage).
* **Moratorium cases**: a road relaid recently, with a cut planned inside the moratorium.

Ground truth is not just the planted list: after generation every pair of
projects is checked against the definition below, so chance overlaps between
background projects are labelled correctly too.

Definition of a coordination opportunity (the "truth" the engine is scored on):
two projects from different departments that both disturb the road surface,
share at least one road segment, and whose planned intervals are at most
``window_days`` apart (0 if they overlap).

Everything is driven by one seed, so a scenario can be regenerated exactly.
"""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from itertools import combinations

# ---------------------------------------------------------------- domain tables

SURFACE_WORK = {
    "water_pipeline", "sewer_line", "storm_drain", "power_cable", "telecom_cable", "road_resurfacing",
}
NON_SURFACE_WORK = {"sanitation", "traffic_infra"}

DEPARTMENT_WORK: dict[str, list[str]] = {
    "GHMC": ["road_resurfacing"],
    "HMWSSB": ["water_pipeline", "sewer_line"],
    "TGSPDCL": ["power_cable"],
    "GHMC_SWD": ["storm_drain"],
    "GHMC_SAN": ["sanitation"],
    "HTP": ["traffic_infra"],
    "TELECOM": ["telecom_cable"],
}

WORK_LABEL = {
    "water_pipeline": "Water pipeline replacement",
    "sewer_line": "Sewer line rehabilitation",
    "storm_drain": "Storm water drain desilting and repair",
    "power_cable": "Underground HT cable laying",
    "telecom_cable": "Optical fibre duct laying",
    "road_resurfacing": "Road resurfacing (BT relaying)",
    "sanitation": "Sanitation drive and bin placement",
    "traffic_infra": "Traffic signage and lane marking",
}

DURATION_DAYS = {  # (min, max) typical duration
    "water_pipeline": (14, 45), "sewer_line": (21, 60), "storm_drain": (14, 40),
    "power_cable": (10, 35), "telecom_cable": (7, 21), "road_resurfacing": (5, 20),
    "sanitation": (2, 7), "traffic_infra": (2, 10),
}


def disturbs_surface(work_type: str) -> bool:
    return work_type in SURFACE_WORK


def requires_excavation(work_type: str) -> bool:
    return work_type in SURFACE_WORK and work_type != "road_resurfacing"


# ---------------------------------------------------------------- data classes

@dataclass(frozen=True)
class Segment:
    id: int
    u: int
    v: int
    length_m: float
    name: str | None = None
    last_relaid_on: date | None = None
    coords: tuple[tuple[float, float], ...] | None = None   # (lon, lat) points, needed for noisy lines


@dataclass
class ScenarioConfig:
    scenario_id: str = "S001"
    seed: int = 42
    n_projects: int = 500
    horizon_start: date = date(2027, 1, 1)
    horizon_days: int = 180
    window_days: int = 30
    min_shared_m: float = 50.0          # pairs sharing less road than this are not opportunities
    moratorium_months: int = 12
    planted_fraction: float = 0.20      # share of projects created as a planted opportunity partner
    hard_negative_fraction: float = 0.15
    moratorium_fraction: float = 0.04
    min_route_m: float = 300.0
    max_route_m: float = 2000.0
    line_noise_m: float = 5.0           # how far a submitted line wanders off the road (std. dev.)
    line_spacing_m: float = 25.0        # distance between points of a submitted line


@dataclass
class SyntheticProject:
    reference: str
    department: str
    work_type: str
    segment_ids: list[int]
    planned_start: date
    planned_end: date
    latest_acceptable_end: date
    title: str
    kind: str                     # background | planted | hard_negative_* | moratorium
    anchor: str | None = None     # reference of the project it was planted against
    submitted_line: list[tuple[float, float]] = field(default_factory=list)  # what the engine sees

    @property
    def disturbs_surface(self) -> bool:
        return disturbs_surface(self.work_type)

    @property
    def requires_excavation(self) -> bool:
        return requires_excavation(self.work_type)


@dataclass
class Scenario:
    config: ScenarioConfig
    projects: list[SyntheticProject]
    relaid: dict[int, date]                      # segment id -> relaid date set by this scenario
    network_segments: int = 0
    opportunities: list[dict] = field(default_factory=list)
    hard_negatives: list[dict] = field(default_factory=list)
    moratorium_violations: list[dict] = field(default_factory=list)

    def truth(self) -> dict:
        cfg = asdict(self.config)
        cfg["horizon_start"] = self.config.horizon_start.isoformat()
        kinds: dict[str, int] = defaultdict(int)
        for p in self.projects:
            kinds[p.kind] += 1
        return {
            "scenario_id": self.config.scenario_id,
            "definition": (
                "A coordination opportunity is a pair of projects from different departments that both "
                f"disturb the road surface, share at least {self.config.min_shared_m:g} m of road, and are "
                f"planned at most {self.config.window_days} days apart (0 if overlapping)."
            ),
            "config": cfg,
            "counts": {
                "projects": len(self.projects),
                "projects_by_kind": dict(sorted(kinds.items())),
                "network_segments": self.network_segments,
                # average number of projects that touch each road segment during the horizon
                "projects_per_segment": round(
                    sum(len(p.segment_ids) for p in self.projects) / max(1, self.network_segments), 2),
                "opportunities": len(self.opportunities),
                "opportunities_planted": sum(1 for o in self.opportunities if o["planted"]),
                "hard_negatives": len(self.hard_negatives),
                "moratorium_violations": len(self.moratorium_violations),
            },
            "opportunities": self.opportunities,
            "hard_negatives": self.hard_negatives,
            "moratorium_violations": self.moratorium_violations,
            "relaid_segments": {str(k): v.isoformat() for k, v in sorted(self.relaid.items())},
            # the true road segments of every project: the engine never sees these
            "projects": {p.reference: {"kind": p.kind, "department": p.department, "work_type": p.work_type,
                                       "segment_ids": p.segment_ids}
                         for p in self.projects},
        }


# ---------------------------------------------------------------- helpers

def interval_gap_days(a_start: date, a_end: date, b_start: date, b_end: date) -> int:
    """Days between two closed intervals; 0 if they overlap or touch."""
    if a_end < b_start:
        return (b_start - a_end).days
    if b_end < a_start:
        return (a_start - b_end).days
    return 0


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(year, month, day)
        except ValueError:
            continue
    raise ValueError(d)


class _Network:
    """Segment adjacency, and routes that a vehicle could actually drive."""

    def __init__(self, segments: list[Segment]):
        self.by_id = {s.id: s for s in segments}
        self.by_node: dict[int, list[int]] = defaultdict(list)
        for s in segments:
            self.by_node[s.u].append(s.id)
            if s.v != s.u:
                self.by_node[s.v].append(s.id)
        self.neighbours: dict[int, list[int]] = {
            s.id: sorted({n for node in (s.u, s.v) for n in self.by_node[node] if n != s.id}) for s in segments
        }
        self.ids = sorted(self.by_id)

    def _other_end(self, seg: int, node: int) -> int:
        s = self.by_id[seg]
        return s.v if s.u == node else s.u

    def _chain_ends(self, path: list[int], rng: random.Random) -> tuple[int, int]:
        """(tail node, head node) of a connected chain of segments."""
        first, last = self.by_id[path[0]], self.by_id[path[-1]]
        if len(path) == 1:
            return (first.u, first.v) if rng.random() < 0.5 else (first.v, first.u)
        second, before_last = self.by_id[path[1]], self.by_id[path[-2]]
        tail = first.u if first.u not in (second.u, second.v) else first.v
        head = last.u if last.u not in (before_last.u, before_last.v) else last.v
        return tail, head

    def walk(self, rng: random.Random, start: int, target_m: float,
             avoid: set[int] | frozenset[int] = frozenset(), initial: list[int] | None = None) -> list[int]:
        """A continuous route, roughly ``target_m`` long: each step carries on from the far end of the
        last segment (never branching back at a junction already passed), so the route is a path a
        vehicle could drive and a department could draw in one stroke."""
        path = list(initial) if initial else [start]
        seen = set(path)
        visited_nodes: set[int] = set()
        for sid in path:
            visited_nodes.update((self.by_id[sid].u, self.by_id[sid].v))
        tail, head = self._chain_ends(path, rng)
        length = sum(self.by_id[s].length_m for s in path)
        while length < target_m:
            frontier = [n for n in self.by_node[head] if n not in seen and n not in avoid
                        and self._other_end(n, head) not in visited_nodes]
            if frontier:
                nxt = rng.choice(frontier)
                path.append(nxt)
                head = self._other_end(nxt, head)
            else:  # dead end ahead: try to extend backwards from the start instead
                frontier = [n for n in self.by_node[tail] if n not in seen and n not in avoid
                            and self._other_end(n, tail) not in visited_nodes]
                if not frontier:
                    break
                nxt = rng.choice(frontier)
                path.insert(0, nxt)
                tail = self._other_end(nxt, tail)
            seen.add(nxt)
            visited_nodes.update((self.by_id[nxt].u, self.by_id[nxt].v))
            length += self.by_id[nxt].length_m
        return path


# ---------------------------------------------------------------- generator

class ScenarioGenerator:
    def __init__(self, segments: list[Segment], config: ScenarioConfig, departments: list[str] | None = None):
        if len(segments) < 50:
            raise ValueError("Need at least 50 road segments to generate a meaningful scenario")
        self.cfg = config
        self.rng = random.Random(config.seed)
        self.net = _Network(segments)
        self.departments = departments or list(DEPARTMENT_WORK)
        unknown = set(self.departments) - set(DEPARTMENT_WORK)
        if unknown:
            raise ValueError(f"No work types defined for departments: {sorted(unknown)}")
        self.surface_depts = [d for d in self.departments if any(disturbs_surface(w) for w in DEPARTMENT_WORK[d])]
        self.non_surface_depts = [d for d in self.departments if d not in self.surface_depts]
        self.projects: list[SyntheticProject] = []
        self.relaid: dict[int, date] = {}
        self._counter = 0

    # -- building blocks

    def _reference(self, dept: str) -> str:
        self._counter += 1
        return f"{self.cfg.scenario_id}-{dept}-{self._counter:04d}"

    def _route_length(self) -> float:
        return self.rng.uniform(self.cfg.min_route_m, self.cfg.max_route_m)

    def _dates(self, work_type: str, start: date | None = None) -> tuple[date, date, date]:
        lo, hi = DURATION_DAYS[work_type]
        if start is None:
            start = self.cfg.horizon_start + timedelta(days=self.rng.randrange(self.cfg.horizon_days))
        end = start + timedelta(days=self.rng.randint(lo, hi) - 1)
        slack = end + timedelta(days=self.rng.randint(15, 60))
        return start, end, slack

    def _title(self, work_type: str, segment_ids: list[int]) -> str:
        names = [self.net.by_id[s].name for s in segment_ids if self.net.by_id[s].name]
        where = max(set(names), key=names.count) if names else "unnamed road"
        return f"{WORK_LABEL[work_type]}, {where}"

    def _add(self, dept: str, work_type: str, segment_ids: list[int], dates: tuple[date, date, date],
             kind: str, anchor: str | None = None) -> SyntheticProject:
        start, end, slack = dates
        project = SyntheticProject(
            reference=self._reference(dept), department=dept, work_type=work_type,
            segment_ids=segment_ids, planned_start=start, planned_end=end, latest_acceptable_end=slack,
            title=self._title(work_type, segment_ids), kind=kind, anchor=anchor,
        )
        self.projects.append(project)
        return project

    def _pick_surface_work(self, exclude_dept: str | None = None) -> tuple[str, str]:
        depts = [d for d in self.surface_depts if d != exclude_dept]
        dept = self.rng.choice(depts)
        work = self.rng.choice([w for w in DEPARTMENT_WORK[dept] if disturbs_surface(w)])
        return dept, work

    def _surface_anchors(self) -> list[SyntheticProject]:
        return [p for p in self.projects if p.disturbs_surface and p.kind == "background"]

    # -- kinds of project

    def _background(self) -> None:
        dept = self.rng.choice(self.departments)
        work = self.rng.choice(DEPARTMENT_WORK[dept])
        path = self.net.walk(self.rng, self.rng.choice(self.net.ids), self._route_length())
        self._add(dept, work, path, self._dates(work), "background")

    def _planted(self) -> None:
        anchor = self.rng.choice(self._surface_anchors())
        dept, work = self._pick_surface_work(exclude_dept=anchor.department)
        # share a contiguous run of the anchor's route (at least min_shared_m long), then carry on
        segs = anchor.segment_ids
        run = self.rng.randint(1, max(1, len(segs) // 2))
        offset = self.rng.randrange(0, len(segs) - run + 1)
        while sum(self.net.by_id[x].length_m for x in segs[offset:offset + run]) < self.cfg.min_shared_m:
            if offset + run < len(segs):
                run += 1
            elif offset > 0:
                offset -= 1
                run += 1
            else:
                break
        shared = segs[offset:offset + run]
        path = self.net.walk(self.rng, shared[-1], self._route_length(), initial=shared)
        w = self.cfg.window_days
        start = anchor.planned_start + timedelta(days=self.rng.randint(-w, w))
        self._add(dept, work, path, self._dates(work, start), "planted", anchor.reference)

    def _hard_negative(self) -> None:
        anchor = self.rng.choice(self._surface_anchors())
        kind = self.rng.choice(["temporal", "spatial", "non_disturbing"])

        if kind == "non_disturbing" and self.non_surface_depts:
            dept = self.rng.choice(self.non_surface_depts)
            work = self.rng.choice(DEPARTMENT_WORK[dept])
            self._add(dept, work, list(anchor.segment_ids), self._dates(work, anchor.planned_start),
                      "hard_negative_non_disturbing", anchor.reference)
            return

        dept, work = self._pick_surface_work(exclude_dept=anchor.department)
        if kind == "spatial":
            avoid = set(anchor.segment_ids)
            starts = [n for s in anchor.segment_ids for n in self.net.neighbours[s] if n not in avoid]
            if starts:
                path = self.net.walk(self.rng, self.rng.choice(starts), self._route_length(), avoid=avoid)
                self._add(dept, work, path, self._dates(work, anchor.planned_start),
                          "hard_negative_spatial", anchor.reference)
                return
            kind = "temporal"  # no free neighbour: fall back
        # temporal: same road, well outside the window
        gap = self.cfg.window_days + self.rng.randint(15, 120)
        start = anchor.planned_end + timedelta(days=gap + 1)
        self._add(dept, work, list(anchor.segment_ids), self._dates(work, start),
                  "hard_negative_temporal", anchor.reference)

    def _moratorium(self) -> None:
        seg = self.rng.choice(self.net.ids)
        months = self.cfg.moratorium_months
        # relaid between 1 and (months - 1) months before the horizon: the cut lands inside the moratorium
        relaid = self.cfg.horizon_start - timedelta(days=self.rng.randint(30, months * 30 - 30))
        self.relaid[seg] = relaid
        dept, work = self._pick_surface_work(exclude_dept="GHMC")  # a utility cutting a fresh road
        path = self.net.walk(self.rng, seg, self._route_length())
        self._add(dept, work, path, self._dates(work), "moratorium")

    def _old_relaid_roads(self, count: int) -> None:
        """Roads relaid long ago: a naive check on 'was ever relaid' would wrongly flag these."""
        for seg in self.rng.sample(self.net.ids, k=min(count, len(self.net.ids))):
            if seg not in self.relaid:
                years_ago = self.rng.randint(2, 6)
                self.relaid[seg] = self.cfg.horizon_start - timedelta(days=365 * years_ago + self.rng.randint(0, 200))

    # -- labelling

    def _label(self) -> tuple[list[dict], list[dict], list[dict]]:
        cfg = self.cfg
        by_ref = {p.reference: p for p in self.projects}
        segment_projects: dict[int, list[str]] = defaultdict(list)
        for p in self.projects:
            for s in p.segment_ids:
                segment_projects[s].append(p.reference)

        candidate_pairs: set[tuple[str, str]] = set()
        for refs in segment_projects.values():
            for a, b in combinations(sorted(set(refs)), 2):
                candidate_pairs.add((a, b))

        planted_pairs = {tuple(sorted((p.reference, p.anchor))) for p in self.projects
                         if p.kind == "planted" and p.anchor}
        opportunities = []
        for a, b in sorted(candidate_pairs):
            pa, pb = by_ref[a], by_ref[b]
            if pa.department == pb.department or not (pa.disturbs_surface and pb.disturbs_surface):
                continue
            gap = interval_gap_days(pa.planned_start, pa.planned_end, pb.planned_start, pb.planned_end)
            if gap > cfg.window_days:
                continue
            shared = sorted(set(pa.segment_ids) & set(pb.segment_ids))
            if sum(self.net.by_id[s].length_m for s in shared) < cfg.min_shared_m:
                continue
            opportunities.append({
                "project_a": a, "project_b": b,
                "departments": [pa.department, pb.department],
                "shared_segment_ids": shared,
                "shared_length_m": round(sum(self.net.by_id[s].length_m for s in shared), 1),
                "gap_days": gap,
                "planted": (a, b) in planted_pairs,
            })

        opportunity_keys = {(o["project_a"], o["project_b"]) for o in opportunities}
        hard_negatives = []
        for p in self.projects:
            if not p.kind.startswith("hard_negative") or not p.anchor:
                continue
            key = tuple(sorted((p.reference, p.anchor)))
            if key in opportunity_keys:
                continue  # a chance overlap turned it into a real opportunity; it is labelled as one
            anchor = by_ref[p.anchor]
            hard_negatives.append({
                "project_a": key[0], "project_b": key[1],
                "reason": p.kind.removeprefix("hard_negative_"),
                "shared_segment_ids": sorted(set(p.segment_ids) & set(anchor.segment_ids)),
                "gap_days": interval_gap_days(p.planned_start, p.planned_end,
                                              anchor.planned_start, anchor.planned_end),
            })

        violations = []
        for p in self.projects:
            if not p.disturbs_surface or p.work_type == "road_resurfacing":
                continue
            for s in p.segment_ids:
                relaid = self.relaid.get(s) or self.net.by_id[s].last_relaid_on
                if relaid is None:
                    continue
                allowed_from = add_months(relaid, cfg.moratorium_months)
                if p.planned_start < allowed_from:
                    violations.append({
                        "project": p.reference, "segment_id": s,
                        "relaid_on": relaid.isoformat(), "cut_allowed_from": allowed_from.isoformat(),
                        "planned_start": p.planned_start.isoformat(),
                    })
        return opportunities, hard_negatives, violations

    # -- what departments submit

    def _draw_submitted_lines(self) -> None:
        """Give each project the noisy line a department would draw. A separate random stream is used,
        so changing the noise settings never changes which projects are generated."""
        from app.simulation.noise import chain_segments, noisy_line

        rng = random.Random(self.cfg.seed + 1_000_003)
        for p in self.projects:
            parts = [self.net.by_id[s].coords for s in p.segment_ids]
            if any(c is None for c in parts):
                continue  # network loaded without geometry (pure unit tests)
            route = chain_segments([list(c) for c in parts])
            p.submitted_line = noisy_line(route, rng, sigma_m=self.cfg.line_noise_m,
                                          spacing_m=self.cfg.line_spacing_m)

    # -- entry point

    def generate(self) -> Scenario:
        cfg = self.cfg
        n_planted = round(cfg.n_projects * cfg.planted_fraction)
        n_negative = round(cfg.n_projects * cfg.hard_negative_fraction)
        n_moratorium = round(cfg.n_projects * cfg.moratorium_fraction)
        n_background = cfg.n_projects - n_planted - n_negative - n_moratorium
        if n_background < 10:
            raise ValueError("Fractions leave too few background projects")

        for _ in range(n_background):
            self._background()
        if not self._surface_anchors():
            raise ValueError("No surface-disturbing background projects to plant against")
        planned = ["planted"] * n_planted + ["negative"] * n_negative + ["moratorium"] * n_moratorium
        self.rng.shuffle(planned)
        for kind in planned:
            {"planted": self._planted, "negative": self._hard_negative, "moratorium": self._moratorium}[kind]()
        self._old_relaid_roads(count=max(5, n_moratorium * 2))

        opportunities, hard_negatives, violations = self._label()
        self._draw_submitted_lines()
        return Scenario(config=cfg, projects=self.projects, relaid=self.relaid,
                        network_segments=len(self.net.ids),
                        opportunities=opportunities, hard_negatives=hard_negatives,
                        moratorium_violations=violations)
