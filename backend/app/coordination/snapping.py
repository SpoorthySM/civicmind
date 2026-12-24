"""Snapping: from a department's hand-drawn line to the road segments it follows.

For every road segment near a project's line, PostGIS measures two things:

* **coverage**: the share of the segment's length that lies within ``tolerance_m``
  of the line. A road the work runs along is covered almost completely.
* **alignment**: how far the line travels while passing the segment, divided by
  the segment's length. A road the line follows scores close to 1; a cross street
  that the line merely passes at a junction scores close to 0, even when it is
  short enough to be "covered".

A segment is matched when both clear their thresholds. The thresholds are
parameters, so their effect can be measured in the evaluation.
"""

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class SnapParams:
    tolerance_m: float = 20.0
    min_coverage: float = 0.6
    min_alignment: float = 0.6


@dataclass(frozen=True)
class SnapMatch:
    project_id: int
    segment_id: int
    coverage: float
    alignment: float


_CANDIDATES_SQL = text(
    """
    WITH parts AS (
        SELECT p.id AS project_id, (ST_Dump(p.geom)).geom AS line
        FROM projects p
        WHERE p.id = ANY(:project_ids) AND p.geom IS NOT NULL
    ),
    candidates AS (
        SELECT parts.project_id, parts.line, s.id AS segment_id, s.geom AS sgeom, s.length_m
        FROM parts
        JOIN road_segments s
          ON s.geom && ST_Expand(parts.line, :pad_deg)                       -- uses the spatial index
         AND ST_DWithin(s.geom::geography, parts.line::geography, :tol)      -- exact, in metres
        WHERE s.length_m > 0
    )
    SELECT project_id, segment_id,
           max(LEAST(1.0, ST_Length(ST_Intersection(
                   sgeom, ST_Buffer(line::geography, :tol)::geometry)::geography) / length_m)) AS coverage,
           max(LEAST(1.5, abs(ST_LineLocatePoint(line, ST_EndPoint(sgeom))
                             - ST_LineLocatePoint(line, ST_StartPoint(sgeom)))
                         * ST_Length(line::geography) / length_m)) AS alignment
    FROM candidates
    GROUP BY project_id, segment_id
    """
)


def snap_projects(db: Session, project_ids: list[int], params: SnapParams) -> list[SnapMatch]:
    """Return the matched segments for each project. Does not write anything."""
    if not project_ids:
        return []
    pad_deg = params.tolerance_m / 111_000 * 1.5  # generous: the exact test follows
    rows = db.execute(_CANDIDATES_SQL, {"project_ids": project_ids, "pad_deg": pad_deg,
                                        "tol": params.tolerance_m}).all()
    return [
        SnapMatch(project_id=r[0], segment_id=r[1], coverage=float(r[2]), alignment=float(r[3]))
        for r in rows
        if r[2] is not None and r[2] >= params.min_coverage and r[3] >= params.min_alignment
    ]
