"""Load a road network into the road_segments table.

Real Hyderabad roads from OpenStreetMap (needs internet; downloads once, then caches):

    python -m scripts.load_roads --point 17.4126,78.4482 --dist 3000      # 3 km around Banjara Hills
    python -m scripts.load_roads --place "Hyderabad, Telangana, India"     # whole city: large, slow

From a GraphML file saved earlier with osmnx.save_graphml:

    python -m scripts.load_roads --graphml data/hyderabad_drive.graphml

Offline demo grid (not real streets; for development and tests):

    python -m scripts.load_roads --demo
"""

import argparse
import sys

from app.db import session_factory
from app.simulation.roads import (
    demo_complex_graph,
    demo_grid_graph,
    graph_to_segment_rows,
    load_segments,
    segment_count,
)


def _osm_graph(args):
    import osmnx as ox  # imported here so the rest of the app does not need it

    ox.settings.use_cache = True
    ox.settings.log_console = False
    if args.graphml:
        return ox.load_graphml(args.graphml)
    if args.place:
        graph = ox.graph_from_place(args.place, network_type="drive")
    else:
        lat, lon = (float(x) for x in args.point.split(","))
        graph = ox.graph_from_point((lat, lon), dist=args.dist, network_type="drive")
    if args.save_graphml:
        ox.save_graphml(graph, args.save_graphml)
        print(f"Saved graph to {args.save_graphml}")
    return graph


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--point", help="lat,lon centre for an OSM download")
    source.add_argument("--place", help="Place name for an OSM download")
    source.add_argument("--graphml", help="Load a saved OSMnx GraphML file")
    source.add_argument("--demo", action="store_true", help="Offline demo grid over Banjara Hills")
    source.add_argument("--demo-complex", action="store_true",
                        help="Offline harder network: divided roads, service roads, tiny pieces")
    parser.add_argument("--dist", type=int, default=3000, help="Radius in metres for --point (default 3000)")
    parser.add_argument("--save-graphml", help="Also save the downloaded graph to this file")
    parser.add_argument("--replace", action="store_true",
                        help="Delete existing segments first (fails if projects reference them)")
    args = parser.parse_args()

    if args.demo:
        graph, source_label = demo_grid_graph(), "demo"
    elif args.demo_complex:
        graph, source_label = demo_complex_graph(), "demo_complex"
    else:
        graph, source_label = _osm_graph(args), "osm"

    rows = graph_to_segment_rows(graph, source=source_label)
    print(f"Graph: {graph.number_of_nodes()} junctions, {len(rows)} road segments")

    db = session_factory()()
    try:
        inserted = load_segments(db, rows, replace=args.replace)
        print(f"Inserted {inserted} segments; table now holds {segment_count(db)}")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
