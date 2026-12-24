"""Turning a road graph into rows of the road_segments table.

The graph follows the OSMnx convention: a networkx MultiDiGraph whose nodes
carry ``x`` (longitude) and ``y`` (latitude) and whose edges carry ``length``
in metres, and optionally ``geometry``, ``name``, ``highway`` and ``osmid``.
A two-way street appears twice (u->v and v->u); it is one physical road, so
it becomes one segment.
"""

import math
from dataclasses import dataclass

import networkx as nx
from shapely.geometry import LineString
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import RoadSegment

EARTH_RADIUS_M = 6_371_000.0


@dataclass(frozen=True)
class SegmentRow:
    u: int
    v: int
    key: int
    osm_way_id: int | None
    name: str | None
    highway: str | None
    length_m: float
    wkt: str
    source: str


def _first(value):
    """OSMnx stores merged attributes as lists; keep the first value."""
    if isinstance(value, (list, tuple)):
        return value[0] if value else None
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def graph_to_segment_rows(graph: nx.MultiDiGraph, source: str = "osm") -> list[SegmentRow]:
    rows: dict[tuple[int, int, int], SegmentRow] = {}
    for u, v, key, data in graph.edges(keys=True, data=True):
        a, b = (u, v) if u <= v else (v, u)
        ident = (int(a), int(b), int(key))
        if ident in rows:
            continue
        geom = data.get("geometry")
        if geom is None:
            nu, nv = graph.nodes[u], graph.nodes[v]
            geom = LineString([(nu["x"], nu["y"]), (nv["x"], nv["y"])])
        osm_id = _first(data.get("osmid"))
        rows[ident] = SegmentRow(
            u=ident[0], v=ident[1], key=ident[2],
            osm_way_id=int(osm_id) if osm_id is not None else None,
            name=_first(data.get("name")),
            highway=_first(data.get("highway")),
            length_m=float(data.get("length") or 0.0),
            wkt=geom.wkt,
            source=source,
        )
    return list(rows.values())


def demo_grid_graph(rows: int = 30, cols: int = 30, spacing_m: float = 180.0,
                    origin: tuple[float, float] = (17.4065, 78.4310)) -> nx.MultiDiGraph:
    """A rectangular street grid laid over Banjara Hills, for offline development and tests.

    Not real streets: use scripts/load_roads.py on a machine with internet access
    to load the actual Hyderabad network from OpenStreetMap.
    """
    lat0, lon0 = origin
    dlat = math.degrees(spacing_m / EARTH_RADIUS_M)
    dlon = math.degrees(spacing_m / (EARTH_RADIUS_M * math.cos(math.radians(lat0))))
    g = nx.MultiDiGraph(crs="EPSG:4326", name="demo_grid")

    def node(r: int, c: int) -> int:
        return 9_000_000_000 + r * 1000 + c  # well away from real OSM node ids

    for r in range(rows):
        for c in range(cols):
            g.add_node(node(r, c), x=lon0 + c * dlon, y=lat0 + r * dlat)

    for r in range(rows):
        for c in range(cols):
            highway_ns = "primary" if c % 4 == 0 else "residential"
            highway_ew = "secondary" if r % 4 == 0 else "residential"
            if c + 1 < cols:  # east-west street
                attrs = dict(length=spacing_m, name=f"Demo Road No. {r + 1}", highway=highway_ew)
                g.add_edge(node(r, c), node(r, c + 1), 0, **attrs)
                g.add_edge(node(r, c + 1), node(r, c), 0, **attrs)
            if r + 1 < rows:  # north-south street
                attrs = dict(length=spacing_m, name=f"Demo Avenue {c + 1}", highway=highway_ns)
                g.add_edge(node(r, c), node(r + 1, c), 0, **attrs)
                g.add_edge(node(r + 1, c), node(r, c), 0, **attrs)
    return g


def load_segments(db: Session, rows: list[SegmentRow], replace: bool = False, batch_size: int = 2000) -> int:
    """Insert segments, skipping ones already present (same u, v, key). Returns rows inserted."""
    from sqlalchemy.dialects.postgresql import insert

    if replace:
        db.execute(delete(RoadSegment))
    before = segment_count(db)
    for start in range(0, len(rows), batch_size):
        chunk = rows[start:start + batch_size]
        stmt = insert(RoadSegment).values([
            {
                "u": r.u, "v": r.v, "key": r.key, "osm_way_id": r.osm_way_id,
                "name": (r.name or None) and str(r.name)[:200],
                "highway": (r.highway or None) and str(r.highway)[:64],
                "length_m": r.length_m, "source": r.source,
                "geom": func.ST_GeomFromText(r.wkt, 4326),
            }
            for r in chunk
        ]).on_conflict_do_nothing(constraint="uq_road_segments_uvk")
        db.execute(stmt)
    db.commit()
    return segment_count(db) - before


def segment_count(db: Session) -> int:
    return db.scalar(select(func.count(RoadSegment.id))) or 0
