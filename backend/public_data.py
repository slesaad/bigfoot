"""Reduce exact location history to what the map shows: towns, big trips, months.

Everything written to the repo is served publicly, so nothing here may depend on
an exact position in a way that can be worked back. Positions become town centres,
and routes are cut around those centres rather than around the real endpoints: a cut
measured from the real endpoint would leave a ring with that endpoint in the middle.
"""
import math
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

# Every position is published as a town centre at most this far away.
MERGE_KM = 25
# Routes are cut this far around a town. Must exceed MERGE_KM so that the real
# endpoint always falls inside the removed part.
CUT_KM = 30
# A road trip is "big" if it is this long, or happens entirely this far from home.
BIG_TRIP_KM = 150
# Towns with this many visits are cut out of routes that merely pass through.
FREQUENT_VISITS = 100
# Visits needed for the medium and large dot.
SIZE_VISITS = (5, 50)

GEOCODE_GRID = 0.05  # degrees, ~5 km
FALLBACK_GRID = 0.1  # degrees, ~10 km
ROUTE_TOLERANCE = 0.01  # degrees, ~1 km
ROUTE_DECIMALS = 2
DISTANCE_STEP_M = 10_000


def km(a, b):
    """Great-circle distance between two (lat, lng) points."""
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = (math.sin((la2 - la1) / 2) ** 2
         + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2)
    return 12742 * math.asin(min(1, math.sqrt(h)))


def _snap(ll, step):
    return tuple(round(round(x / step) * step, 6) for x in ll)


class Towns:
    """Groups exact points into towns and maps any of those points to its town."""

    def __init__(self, points, geocode):
        """geocode(lat, lng) returns {name, lat, lng} for the town there, or None."""
        cells = Counter(_snap(p, GEOCODE_GRID) for p in points)
        with ThreadPoolExecutor(8) as pool:
            found = dict(zip(cells, pool.map(lambda cell: geocode(*cell), cells)))

        # Towns holding the most distinct places absorb their neighbours. Visit
        # counts are not used, as those would favour the exact area of the home.
        weight = Counter()
        for cell, n in cells.items():
            if town := found[cell]:
                weight[(town["name"], town["lat"], town["lng"])] += n
        self.towns = []
        for (name, lat, lng), _ in sorted(weight.items(), key=lambda t: (-t[1], t[0])):
            self._add(name, (round(lat, 3), round(lng, 3)), MERGE_KM)

        # Points whose named town is too far away get a town on a coarse grid.
        for p in sorted(points):
            if self.towns and km(p, self.nearest(p)["ll"]) <= MERGE_KM:
                continue
            town = found[_snap(p, GEOCODE_GRID)]
            self._add(town["name"] if town else None, _snap(p, FALLBACK_GRID), 0)

        used = {id(self.nearest(p)) for p in points}
        self.towns = [t for t in self.towns if id(t) in used]

    def _add(self, name, ll, min_gap):
        if all(km(ll, t["ll"]) > min_gap for t in self.towns):
            self.towns.append({"name": name, "ll": ll, "visits": 0, "years": set()})

    def nearest(self, ll):
        return min(self.towns, key=lambda t: km(ll, t["ll"]))


def _latlng(loc):
    # Legacy Takeout files store negative E7 values wrapped to unsigned 32 bits.
    lat, lng = loc["latitudeE7"], loc["longitudeE7"]
    if lat > 900_000_000:
        lat -= 2 ** 32
    if lng > 1_800_000_000:
        lng -= 2 ** 32
    return lat / 1e7, lng / 1e7


def _e7(ll):
    return {"latitudeE7": round(ll[0] * 1e7), "longitudeE7": round(ll[1] * 1e7)}


def _month(item, which):
    stamp = item.get(which + "Time") or item.get("duration", {}).get(which + "Timestamp")
    return stamp[:7] if stamp else None


def _simplify(path, tolerance):
    """Douglas-Peucker on [lng, lat] points, in degrees."""
    if len(path) < 3:
        return path
    keep = {0, len(path) - 1}
    stack = [(0, len(path) - 1)]
    while stack:
        i, j = stack.pop()
        (ax, ay), (bx, by) = path[i], path[j]
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        worst, at = tolerance, None
        for k in range(i + 1, j):
            px, py = path[k][0] - ax, path[k][1] - ay
            t = max(0, min(1, (px * dx + py * dy) / length2)) if length2 else 0
            d = math.hypot(px - t * dx, py - t * dy)
            if d > worst:
                worst, at = d, k
        if at is not None:
            keep.add(at)
            stack += [(i, at), (at, j)]
    return [path[k] for k in sorted(keep)]


def _public_route(geometry, start, end, frequent):
    """Town centre to town centre, with the parts inside the cut areas left out."""
    centres = [t["ll"] for t in (start, end, *frequent)]
    outside = [p for p in geometry or []
               if all(km((p[1], p[0]), c) > CUT_KM for c in centres)]
    ends = [[t["ll"][1], t["ll"][0]] for t in (start, end)]
    if start is end and not outside:
        return None
    path = _simplify([ends[0], *outside, ends[1]], ROUTE_TOLERANCE)
    return [ends[0], *([round(x, ROUTE_DECIMALS) for x in p] for p in path[1:-1]), ends[1]]


def _describe(item, start, end):
    step = DISTANCE_STEP_M
    return {
        "startLocation": _e7(start["ll"]),
        "endLocation": _e7(end["ll"]),
        "startPlace": start["name"],
        "endPlace": end["name"],
        "distance": round(item["distance"] / step) * step if item.get("distance") else 0,
        "activityType": item.get("activityType"),
        "startTime": _month(item, "start"),
        "endTime": _month(item, "end"),
    }


def _order(item):
    """Sort key without the day, so file order does not reveal it."""
    return (item["startTime"] or "", item["startPlace"] or "", item["endPlace"] or "",
            item["distance"])


def build_public(places, flights, road_trips, geocode):
    """Return (places, flights, road_trips) that are safe to publish."""
    place_points = [tuple(reversed(p["geometry"]["coordinates"])) for p in places]
    trip_ends = [_latlng(t[k]) for t in (*flights, *road_trips)
                 for k in ("startLocation", "endLocation")]
    if not place_points and not trip_ends:
        return [], [], []
    towns = Towns(place_points + trip_ends, geocode)

    for ll, p in zip(place_points, places):
        town = towns.nearest(ll)
        props = p.get("properties", {})
        town["visits"] += props.get("count", 1)
        town["years"].update(props.get("years", []))
    home = max(towns.towns, key=lambda t: t["visits"])
    frequent = [t for t in towns.towns if t is home or t["visits"] >= FREQUENT_VISITS]

    public_places = [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [t["ll"][1], t["ll"][0]]},
            "properties": {
                "size": 1 + sum(t["visits"] >= n for n in SIZE_VISITS),
                "years": sorted(t["years"]),
            },
        }
        for t in sorted(towns.towns, key=lambda t: t["ll"]) if t["visits"]
    ]

    def ends(item):
        return (towns.nearest(_latlng(item["startLocation"])),
                towns.nearest(_latlng(item["endLocation"])))

    public_flights = [_describe(f, *ends(f)) for f in flights]

    # Repeats of a town pair share the line of their median-length trip. Round
    # trips keep their own line, since the same town says nothing about the route.
    routes = defaultdict(list)
    for i, t in enumerate(road_trips):
        a, b = ends(t)
        away = min(km(a["ll"], home["ll"]), km(b["ll"], home["ll"])) > BIG_TRIP_KM
        if t["distance"] < BIG_TRIP_KM * 1000 and not away:
            continue
        key = (a["ll"], i) if a is b else tuple(sorted((a["ll"], b["ll"])))
        routes[key].append((t, a, b))
    public_trips = []
    for group in routes.values():
        group.sort(key=lambda g: g[0]["distance"])
        model, a, b = group[len(group) // 2]
        line = _public_route(model.get("geometry"), a, b, frequent)
        if line is None:
            continue
        for t, start, end in group:
            public_trips.append({
                **_describe(t, start, end),
                "geometry": line if start is a else line[::-1],
            })
    return (public_places, sorted(public_flights, key=_order), sorted(public_trips, key=_order))
