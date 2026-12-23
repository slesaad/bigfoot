import json
import unittest

import public_data as pub

HOME = (34.73, -86.59)       # town centre
HOUSE = (34.8123456, -86.7234567)  # ~15 km from the centre
FAR = (36.16, -86.78)        # ~160 km north
WEST = (38.57, -109.55)      # >1000 km away
WEST2 = (38.57, -108.65)     # ~80 km from WEST


def geocoder(*towns):
    """Fake geocoder: names the closest of `towns` [(name, lat, lng)]."""
    def lookup(lat, lng):
        name, tlat, tlng = min(towns, key=lambda t: pub.km((lat, lng), t[1:]))
        return {"name": name, "lat": tlat, "lng": tlng}
    return lookup


GEOCODE = geocoder(("Home", *HOME), ("Far", *FAR), ("West", *WEST), ("West2", *WEST2))


def place(ll, count=1, years=(2023,)):
    return {"type": "Feature",
            "geometry": {"type": "Point", "coordinates": [ll[1], ll[0]]},
            "properties": {"count": count, "years": list(years)}}


def e7(ll):
    return {"latitudeE7": round(ll[0] * 1e7), "longitudeE7": round(ll[1] * 1e7)}


def straight(a, b, n=200):
    return [[a[1] + (b[1] - a[1]) * i / n, a[0] + (b[0] - a[0]) * i / n]
            for i in range(n + 1)]


def trip(a, b, km_, start="2023-08-14T10:11:12.000-05:00", geometry=None):
    return {"startLocation": e7(a), "endLocation": e7(b), "distance": km_ * 1000 + 321,
            "activityType": "IN_PASSENGER_VEHICLE", "startTime": start, "endTime": start,
            "geometry": geometry or straight(a, b), "routeKey": "k",
            "waypointPath": {"waypoints": []}}


PLACES = [place(HOUSE, 900, (2022, 2023)), place((34.7, -86.6), 3, (2021,)),
          place(FAR, 2), place(WEST), place(WEST2)]


def build(trips=(), flights=(), places=PLACES, geocode=GEOCODE):
    return pub.build_public(places, list(flights), list(trips), geocode)


class Towns(unittest.TestCase):
    def test_places_in_one_town_become_one_dot_at_its_centre(self):
        places, _, _ = build()
        self.assertEqual(len(places), 4)
        home = [p for p in places if p["geometry"]["coordinates"] == [-86.59, 34.73]]
        self.assertEqual(home[0]["properties"]["years"], [2021, 2022, 2023])

    def test_visit_counts_are_replaced_by_a_size_class(self):
        for p in build()[0]:
            self.assertEqual(set(p["properties"]), {"size", "years"})
            self.assertIn(p["properties"]["size"], (1, 2, 3))

    def test_nearby_towns_merge(self):
        near = (HOME[0], HOME[1] - 0.15)
        geo = geocoder(("Home", *HOME), ("Suburb", *near))
        places, _, _ = build(places=[place(HOME), place((34.6, -86.5)), place(near)], geocode=geo)
        self.assertEqual(len(places), 1)

    def test_point_far_from_its_named_town_uses_a_coarse_grid_point(self):
        remote = (31.2345678, -100.7654321)
        places, _, _ = build(places=[place(remote)], geocode=lambda *_: None)
        self.assertEqual(places[0]["geometry"]["coordinates"], [-100.8, 31.2])

    def test_every_point_is_within_the_merge_radius_of_its_town(self):
        pts = [(34 + i * 0.037, -86 - i * 0.051) for i in range(80)]
        towns = pub.Towns(pts, lambda *_: {"name": "One", "lat": 34.0, "lng": -86.0})
        for p in pts:
            self.assertLessEqual(pub.km(p, towns.nearest(p)["ll"]), pub.MERGE_KM)

    def test_exact_points_are_not_sent_to_the_geocoder(self):
        seen = []
        build(geocode=lambda lat, lng: seen.append((lat, lng)))
        self.assertTrue(seen)
        for lat, lng in seen:
            self.assertAlmostEqual(lat / 0.05, round(lat / 0.05), places=6)
            self.assertAlmostEqual(lng / 0.05, round(lng / 0.05), places=6)


class RoadTrips(unittest.TestCase):
    def test_short_trips_near_home_are_dropped(self):
        self.assertEqual(build([trip(HOUSE, FAR, 120)])[2], [])

    def test_long_trips_are_kept(self):
        self.assertEqual(len(build([trip(HOUSE, FAR, 170)])[2]), 1)

    def test_short_trips_far_from_home_are_kept(self):
        self.assertEqual(len(build([trip(WEST, WEST2, 90)])[2]), 1)

    def test_only_month_town_and_coarse_distance_are_published(self):
        t = build([trip(HOUSE, FAR, 173)])[2][0]
        self.assertEqual(set(t), {"startLocation", "endLocation", "startPlace", "endPlace",
                                  "startTime", "endTime", "distance", "activityType", "geometry"})
        self.assertEqual((t["startTime"], t["endTime"]), ("2023-08", "2023-08"))
        self.assertEqual(t["startLocation"], e7(HOME))
        self.assertEqual((t["startPlace"], t["endPlace"]), ("Home", "Far"))
        self.assertEqual(t["distance"], 170_000)

    def test_route_near_an_end_town_is_removed(self):
        geom = build([trip(HOUSE, FAR, 170)])[2][0]["geometry"]
        self.assertEqual(geom[0], [HOME[1], HOME[0]])
        self.assertEqual(geom[-1], [FAR[1], FAR[0]])
        for lng, lat in geom[1:-1]:
            self.assertGreater(pub.km((lat, lng), HOME), pub.CUT_KM - 1)
            self.assertGreater(pub.km((lat, lng), FAR), pub.CUT_KM - 1)

    def test_route_passing_the_home_area_mid_trip_is_removed_there(self):
        south = (33.0, -86.7)
        geo = geocoder(("Home", *HOME), ("Far", *FAR), ("South", *south))
        path = straight(south, HOUSE) + straight(HOUSE, FAR)
        t = build([trip(south, FAR, 350, geometry=path)],
                  places=PLACES[:3] + [place(south)], geocode=geo)[2][0]
        for lng, lat in t["geometry"]:
            self.assertGreater(pub.km((lat, lng), HOME), pub.CUT_KM - 1)

    def test_repeat_trips_share_one_line_in_either_direction(self):
        bend = straight(FAR, (35.5, -87.2)) + straight((35.5, -87.2), HOUSE)
        a, b = build([trip(HOUSE, FAR, 170), trip(FAR, HOUSE, 190, "2024-01-01T00:30:00Z", bend)])[2]
        self.assertEqual(a["geometry"], b["geometry"][::-1])

    def test_trip_that_never_leaves_its_town_area_is_dropped(self):
        near = (WEST[0] + 0.1, WEST[1])
        self.assertEqual(build([trip(WEST, near, 60)])[2], [])


class Flights(unittest.TestCase):
    def test_flights_are_town_to_town_with_month_only(self):
        f = trip(HOUSE, WEST, 2000)
        f["activityType"] = "FLYING"
        del f["geometry"]
        out = build(flights=[f])[1]
        self.assertEqual(out, [{
            "startLocation": e7(HOME), "endLocation": e7(WEST),
            "startPlace": "Home", "endPlace": "West", "distance": 2_000_000,
            "activityType": "FLYING", "startTime": "2023-08", "endTime": "2023-08"}])

    def test_legacy_wrapped_longitudes_are_read(self):
        f = trip(HOUSE, WEST, 2000)
        for k in ("startLocation", "endLocation"):
            f[k]["longitudeE7"] += 2 ** 32
        self.assertEqual(build(flights=[f])[1][0]["startLocation"], e7(HOME))

    def test_legacy_timestamps_are_read(self):
        f = trip(HOUSE, WEST, 2000)
        del f["startTime"], f["endTime"]
        f["duration"] = {"startTimestamp": "2019-03-04T00:00:00Z", "endTimestamp": "2019-03-05T00:00:00Z"}
        self.assertEqual(build(flights=[f])[1][0]["startTime"], "2019-03")


class Leaks(unittest.TestCase):
    def test_exact_values_never_appear_in_the_output(self):
        text = json.dumps(build([trip(HOUSE, FAR, 170)], [trip(HOUSE, WEST, 2000)]))
        for secret in ("34.81", "86.72", "3481", "8672", "2023-08-", "routeKey", "waypoint", "count"):
            self.assertNotIn(secret, text)


if __name__ == "__main__":
    unittest.main()
