"""Turning an exact route into the kind of line a department would actually submit.

Officials sketch a work route on a map, or a contractor exports it from a GPS
device. Either way the line wobbles a few metres off the road centre line, has
far fewer points than the real road, and may stop a little short at either end.
The coordination engine only ever sees this noisy line, never the true road
segments, so it has to recover them by snapping (see app/coordination/snapping.py).
"""

import math
import random

EARTH_RADIUS_M = 6_371_000.0


def _to_xy(lon: float, lat: float, lat0: float) -> tuple[float, float]:
    x = math.radians(lon) * EARTH_RADIUS_M * math.cos(math.radians(lat0))
    y = math.radians(lat) * EARTH_RADIUS_M
    return x, y


def _to_lonlat(x: float, y: float, lat0: float) -> tuple[float, float]:
    lon = math.degrees(x / (EARTH_RADIUS_M * math.cos(math.radians(lat0))))
    lat = math.degrees(y / EARTH_RADIUS_M)
    return lon, lat


def chain_segments(parts: list[list[tuple[float, float]]]) -> list[tuple[float, float]]:
    """Join consecutive segment coordinate lists into one line, flipping each as needed."""
    if not parts:
        return []
    line = list(parts[0])
    if len(parts) > 1:
        # orient the first part so that its end touches the second part
        nxt = parts[1]
        if min(_d2(line[0], nxt[0]), _d2(line[0], nxt[-1])) < min(_d2(line[-1], nxt[0]), _d2(line[-1], nxt[-1])):
            line.reverse()
    for part in parts[1:]:
        p = list(part)
        if _d2(line[-1], p[-1]) < _d2(line[-1], p[0]):
            p.reverse()
        line.extend(p[1:] if _d2(line[-1], p[0]) < 1e-14 else p)
    return line


def _d2(a: tuple[float, float], b: tuple[float, float]) -> float:
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2


def noisy_line(coords: list[tuple[float, float]], rng: random.Random, *, sigma_m: float = 5.0,
               spacing_m: float = 25.0, trim_max_m: float = 10.0) -> list[tuple[float, float]]:
    """Resample the route every ``spacing_m`` metres, push each point off the road by a
    random amount (standard deviation ``sigma_m``), and trim up to ``trim_max_m`` off each end."""
    if len(coords) < 2:
        return list(coords)
    lat0 = coords[0][1]
    pts = [_to_xy(lon, lat, lat0) for lon, lat in coords]

    # cumulative distance along the route
    cum = [0.0]
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        cum.append(cum[-1] + math.hypot(x2 - x1, y2 - y1))
    total = cum[-1]
    if total <= 0:
        return list(coords)

    start = rng.uniform(0, min(trim_max_m, total * 0.1))
    end = total - rng.uniform(0, min(trim_max_m, total * 0.1))
    n = max(2, int((end - start) / spacing_m) + 1)
    stations = [start + (end - start) * i / (n - 1) for i in range(n)]

    out = []
    j = 0
    for s in stations:
        while j < len(cum) - 2 and cum[j + 1] < s:
            j += 1
        seg_len = cum[j + 1] - cum[j]
        t = 0.0 if seg_len == 0 else (s - cum[j]) / seg_len
        x = pts[j][0] + t * (pts[j + 1][0] - pts[j][0])
        y = pts[j][1] + t * (pts[j + 1][1] - pts[j][1])
        out.append((x + rng.gauss(0, sigma_m), y + rng.gauss(0, sigma_m)))
    return [_to_lonlat(x, y, lat0) for x, y in out]
