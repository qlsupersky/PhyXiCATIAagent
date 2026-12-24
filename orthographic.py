"""Constrained inverse projection. No links to the source solid or external metadata."""

import itertools
import math
from collections import defaultdict

from profile_geometry import require, validate_profile


def bounds(xy):
    if xy["lines"] and not circular_windows(xy):
        pts = [p[j : j + 2] for p in xy["lines"] for j in (0, 2)]
        validate_profile(xy["lines"], [])
        return [(min(axis), max(axis)) for axis in zip(*pts)], None
    require(xy["circles"], "No XY outline")
    x, y, r = outside = max(xy["circles"], key=lambda v: v[2])
    return [(round(a - r, 7), round(a + r, 7)) for a in (x, y)], outside


def side(data, extent):
    require(not data["circles"], "Transverse holes require a section or separate operations")
    vertical, horizontal = defaultdict(set), defaultdict(set)
    for a, b, c, d in data["lines"]:
        require((a == c) != (b == d), "Side views require horizontal and vertical segments")
        if a == c:
            vertical[a].add(tuple(sorted((b, d))))
        else:
            horizontal[b].add(tuple(sorted((a, c))))
    require(vertical and (min(vertical), max(vertical)) == extent, "View extents or origins disagree")
    return vertical, horizontal


def covers(segments, lo, hi):
    for a, b in sorted(segments):
        if a <= lo:
            lo = max(lo, b)
    return lo >= hi


def solve(views):
    """Common XY/XZ/YZ origins, parallel axial bores, base at Z=0 and upper bosses."""
    for v in (views[key] for key in ("XY", "XZ", "YZ")):
        require(
            all(math.isfinite(n) and abs(n) < 1e6 for p in v["lines"] + v["circles"] for n in p),
            "Invalid coordinates",
        )
    xy = views["XY"]
    ext, outside = bounds(xy)
    sides = [side(views[name], box) for name, box in zip(("XZ", "YZ"), ext)]
    if outside and xy["lines"]:
        return solve_rim(xy, ext, outside, sides)
    claimed = [set(), set()]
    expected = [defaultdict(list), defaultdict(list)]

    def level(z, edges):
        for i, pair in enumerate(edges):
            expected[i][z].append(pair)

    def span(edges):
        options = [sides[i][0].get(a, set()) for i, pair in enumerate(edges) for a in pair]
        hits = set.intersection(*options)
        require(len(hits) == 1, "Missing or ambiguous hidden lines at " + str(edges))
        interval = hits.pop()
        for i, pair in enumerate(edges):
            for a in pair:
                claimed[i].add((a, interval))
        return interval

    z0, h = span(ext)
    require(z0 == 0 and 0 < h <= 10000, "Base must start at Z=0 and extend toward +Z")
    level(0, ext)
    level(h, ext)
    groups = defaultdict(list)
    require(len(set(map(tuple, xy["circles"]))) == len(xy["circles"]), "Duplicate XY circle")
    for circle in xy["circles"]:
        if circle == outside:
            continue
        x, y, r = circle
        require(r > 0, "Invalid circle radius")
        edges = [(round(v - r, 7), round(v + r, 7)) for v in (x, y)]
        low, high = span(edges)
        require(0 <= low < high <= 10000, "Unsupported Z range")
        groups[x, y].append((low, high, r, edges))
    outer = validate_profile(xy["lines"], [outside] if outside else [])
    envelopes = [[x, y, max(v[2] for v in stack)] for (x, y), stack in groups.items()]
    validate_profile(xy["lines"], ([outside] if outside else []) + envelopes)
    volume = outer["area_mm2"] * h
    features = []
    for (x, y), stack in sorted(groups.items()):
        # A boss rises from the top face. Ambiguous overlapping projections are rejected below.
        roof = h
        remaining = sorted(stack)
        prev = math.inf
        while True:
            bosses = [s for s in remaining if s[0] == roof]
            if not bosses:
                break
            require(len(bosses) == 1 and bosses[0][2] < prev, "Ambiguous or undercut boss")
            low, high, r, edges = bosses[0]
            remaining.remove(bosses[0])
            prev, roof = r, high
            level(high, edges)
            features.append({"kind": "boss", "center": [x, y], "radius": r, "start": low, "end": high})
            volume += math.pi * r * r * (high - low)
        if not remaining:
            continue
        require(remaining[0][0] == 0 or remaining[-1][1] == roof, "Closed cavity or missing bore floor")
        require(all(b[0] == a[1] for a, b in itertools.pairwise(remaining)), "Non-contiguous bore intervals")
        for low, high, r, edges in remaining:
            require(high <= roof and r < prev, "Bore exceeds supporting material")
            if low != 0:
                level(low, edges)
            if high != roof:
                level(high, edges)
            kind = "through" if low == 0 and high == roof else "step" if len(remaining) > 1 else "blind"
            features.append({"kind": kind, "center": [x, y], "radius": r, "start": low, "end": high})
            volume -= math.pi * r * r * (high - low)
    for i, (vertical, horizontal) in enumerate(sides):
        # Account for intermediate edges of an extruded polygon with chamfered corners.
        if xy["lines"] and not circular_windows(xy):
            for p in xy["lines"]:
                for v in (p[i], p[i + 2]):
                    if (0, h) in vertical.get(v, ()):
                        claimed[i].add((v, (0, h)))
        require(
            claimed[i] == {(a, v) for a, values in vertical.items() for v in values},
            "Unexplained axial edge in side view",
        )
        require(horizontal.keys() == expected[i].keys(), "Unexpected or missing depth level")
        for z, ranges in expected[i].items():
            require(
                all(covers(horizontal[z], a, b) for a, b in ranges)
                and all(covers(ranges, a, b) for a, b in horizontal[z]),
                "Inconsistent floor at Z=" + str(z),
            )
    require(volume > 0, "No material remaining")
    return {
        "outer": outer["outer"],
        "base_mm": h,
        "features": features,
        "expected_mm3": volume,
        "hole_count": len({tuple(f["center"]) for f in features if f["kind"] != "boss"}),
        "units": "mm",
        "extents": ext,
    }


def circular_windows(xy):
    if not xy["lines"] or not xy["circles"]:
        return False
    x, y, r = max(xy["circles"], key=lambda p: p[2])
    return all(math.dist((x, y), p[j : j + 2]) < r for p in xy["lines"] for j in (0, 2))


def windows(lines):
    """Partition unordered segments into simple disjoint closed contours."""
    from profile_geometry import EPS, cross, distance

    adjacent = defaultdict(list)
    for i, p in enumerate(lines):
        for j in (0, 2):
            adjacent[tuple(p[j : j + 2])].append(i)
    require(all(len(v) == 2 for v in adjacent.values()), "Open or branching window")
    remaining = set(range(len(lines)))
    loops = []
    while remaining:
        pending = [remaining.pop()]
        component = []
        while pending:
            edge = lines[pending.pop()]
            component.append(edge)
            for j in (0, 2):
                for n in adjacent[tuple(edge[j : j + 2])]:
                    if n in remaining:
                        remaining.remove(n)
                        pending.append(n)
        loop = validate_profile(component, [])
        seg = [(p["points"][:2], p["points"][2:]) for p in loop["outer"]]
        for old in loops:
            for a, b in seg:
                for c, d in old["edges"]:
                    require(
                        not (cross(a, b, c) * cross(a, b, d) < 0 and cross(c, d, a) * cross(c, d, b) < 0)
                        and min(distance(a, c, d), distance(b, c, d), distance(c, a, b), distance(d, a, b))
                        > EPS,
                        "Windows intersect",
                    )
            for (x, y), other in [(seg[0][0], old["edges"]), (old["edges"][0][0], seg)]:
                require(
                    sum(
                        (a[1] > y) != (b[1] > y) and x < a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
                        for a, b in other
                    )
                    % 2
                    == 0,
                    "Nested windows",
                )
        loops.append({**loop, "edges": seg})
    return loops


def solve_rim(xy, ext, outside, sides):
    """Web with polygonal through cuts, raised annulus, hub and axial bores."""
    from profile_geometry import distance

    cx, cy, r = outside
    circles = xy["circles"]
    require(
        len(set(map(tuple, circles))) == len(circles) and all(c[2] > 0 for c in circles),
        "Duplicate or invalid circles",
    )
    concentric = sorted([rad for x, y, rad in circles if (x, y) == (cx, cy)], reverse=True)
    require(len(concentric) in (3, 4), "Require outer and inner rim diameters and one hub")
    _, inner, hub = concentric[:3]
    holes = [p for p in circles if p[2] < hub]
    require(len(holes) + 3 == len(circles), "Unexpected hub or rim circle")
    validate_profile([], [[cx, cy, hub]] + holes)
    loops = windows(xy["lines"])
    for loop in loops:
        for a, b in loop["edges"]:
            require(
                distance((cx, cy), a, b) > hub + 1e-6 and math.dist((cx, cy), a) < inner - 1e-6,
                "Window intersects hub or rim",
            )

    def edges(x, y, r):
        return [(round(a - r, 7), round(a + r, 7)) for a in (x, y)]

    def common(pairs):
        options = [sides[i][0].get(v, set()) for i, p in enumerate(pairs) for v in p]
        hits = set.intersection(*options)
        require(len(hits) == 1, "Missing or ambiguous axial support")
        return hits.pop()

    h, rim_top = common(edges(cx, cy, inner))
    low, hub_top = common(edges(cx, cy, hub))
    require(
        0 < h == low < min(hub_top, rim_top) and max(hub_top, rim_top) <= 10000, "Inconsistent web levels"
    )
    for i, (vert, horiz) in enumerate(sides):
        required = defaultdict(set)
        for v in ext[i]:
            require(vert[v] in ({(0, rim_top)}, {(0, h), (h, rim_top)}), "Incomplete rim projection")
            required[v].update(vert[v])
        for rad, interval in [(inner, (h, rim_top)), (hub, (h, hub_top))]:
            for v in edges(cx, cy, rad)[i]:
                required[v].add(interval)
        for x, y, rad in holes:
            for v in edges(x, y, rad)[i]:
                required[v].add((0, hub_top))
        for p in xy["lines"]:
            for v in (p[i], p[i + 2]):
                required[v].add((0, h))
        require(required == vert, "Inconsistent window, bore or rim edge")
        levels = defaultdict(list)
        for z, rad in [(0, r), (h, inner), (hub_top, hub), (rim_top, r)]:
            levels[z].append(edges(cx, cy, rad)[i])
        require(levels.keys() == horiz.keys(), "Unexpected rim depths")
        for z, ranges in levels.items():
            require(
                all(covers(horiz[z], a, b) for a, b in ranges)
                and all(covers(ranges, a, b) for a, b in horiz[z]),
                "Inconsistent rim floor",
            )
    features = [
        {"kind": "ring", "center": [cx, cy], "radius": r, "inner": inner, "start": h, "end": rim_top},
        {"kind": "boss", "center": [cx, cy], "radius": hub, "start": h, "end": hub_top},
    ]
    features.extend(
        {"kind": "through", "center": [x, y], "radius": rad, "start": 0, "end": hub_top}
        for x, y, rad in holes
    )
    volume = math.pi * (
        r * r * h
        + (r * r - inner * inner) * (rim_top - h)
        + hub * hub * (hub_top - h)
        - sum(rad * rad * hub_top for _, _, rad in holes)
    ) - h * sum(l["area_mm2"] for l in loops)
    require(volume > 0, "No material remaining")
    return {
        "outer": [{"type": "circle", "points": outside}],
        "base_mm": h,
        "features": features,
        "windows": [l["outer"] for l in loops],
        "window_count": len(loops),
        "hole_count": len(holes),
        "expected_mm3": volume,
        "units": "mm",
        "extents": ext,
    }
