"""Validation for a prismatic part made from one contour and circular through cuts."""
import math

EPS = 1e-6  # mm endpoint tolerance


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def cross(a, b, c):
    return (b[0]-a[0])*(c[1]-a[1]) - (c[0]-a[0])*(b[1]-a[1])


def distance(point, a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    t = max(0., min(1., ((point[0]-a[0])*dx + (point[1]-a[1])*dy)/(dx*dx+dy*dy)))
    return math.dist(point, (a[0]+dx*t, a[1]+dy*t))


def chain(lines):
    edges = [(p[:2], p[2:]) for p in lines]
    require(len(edges) >= 3 and all(math.dist(a, b) > EPS for a, b in edges), "Short or empty contour")
    start, last = edges.pop()
    points = [start, last]
    while edges:
        require(math.dist(last, start) > EPS, "Multiple contours or branching")
        hits = [(i, b if math.dist(last, a) <= EPS else a) for i, (a, b) in enumerate(edges)
                if min(math.dist(last, a), math.dist(last, b)) <= EPS]
        require(len(hits) == 1, "Open contour, branch or duplicate edge")
        idx, last = hits[0]
        points.append(last)
        edges.pop(idx)
    require(math.dist(last, start) <= EPS, "Open contour")
    points[-1] = start
    segments = list(zip(points, points[1:]))
    require(all(math.dist(a, b) > EPS for a, b in segments), "Collapsed edge")
    for i, (a, b) in enumerate(segments):
        c = segments[i-1][0]
        require(min(distance(c, a, b), distance(b, c, a)) > EPS, "Backtracking edge")
        for j in range(i+2, len(segments)):
            if i == 0 and j == len(segments)-1:
                continue
            c, d = segments[j]
            crosses = cross(a,b,c)*cross(a,b,d) < 0 and cross(c,d,a)*cross(c,d,b) < 0
            gap = min(distance(a,c,d), distance(b,c,d), distance(c,a,b), distance(d,a,b))
            require(not crosses and gap > EPS, "Self-intersection or touching edges")
    return segments


def validate_profile(lines, circles):
    require(lines or circles, "No editable line or circle in this view")
    require(all(math.isfinite(x) and abs(x) <= 1e6 for p in lines + circles for x in p),
            "Invalid or unbounded coordinates")
    require(all(c[2] > EPS for c in circles), "Invalid radius")
    holes = sorted(circles, key=lambda c: -c[2])
    if lines:
        segments = chain(lines)
        area = abs(sum(a[0]*b[1]-a[1]*b[0] for a,b in segments)) / 2
        outer = [{"type": "line", "points": [*a, *b]} for a,b in segments]
        for x,y,r in holes:
            crossings = sum(1 for a,b in segments if (a[1]>y) != (b[1]>y)
                            and x < a[0]+(y-a[1])*(b[0]-a[0])/(b[1]-a[1]))
            require(crossings % 2 and min(distance((x,y),a,b) for a,b in segments) > r+EPS,
                    "Circle outside or touching the boundary")
    else:
        cx, cy, radius = holes.pop(0)
        area = math.pi * radius**2
        outer = [{"type": "circle", "points": [cx,cy,radius]}]
        for x,y,r in holes:
            require(math.hypot(x-cx,y-cy)+r < radius-EPS, "Separate or intersecting circular profiles")
    for i, (x,y,r) in enumerate(holes):
        for u,v,s in holes[:i]:
            require(math.hypot(x-u,y-v) > r+s+EPS, "Overlapping, touching or nested holes")
    net = area - sum(math.pi*c[2]**2 for c in holes)
    require(net > EPS, "Degenerate area")
    return {"outer": outer, "holes": holes, "area_mm2": net}
