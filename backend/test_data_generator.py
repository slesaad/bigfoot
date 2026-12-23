import unittest

from data_generator import generate_new_format

TIMES = {"startTime": "2024-01-02T10:00:00.000-06:00", "endTime": "2024-01-02T12:00:00.000-06:00"}


def export(point, activity_type, distance):
    """A Timeline export; `point` builds a location in the phone's own format."""
    def activity(kind, end):
        return {**TIMES, "activity": {
            "start": point(34.73, -86.59), "end": point(*end),
            "distanceMeters": distance, "topCandidate": {"type": activity_type(kind)}}}
    return {"semanticSegments": [
        {**TIMES, "visit": {"topCandidate": {"placeLocation": point(34.73, -86.59)}}},
        activity("IN_PASSENGER_VEHICLE", (36.16, -86.78)),
        activity("FLYING", (40.0, -100.0)),
    ]}


ANDROID = export(lambda lat, lng: {"latLng": f"{lat}°, {lng}°"}, lambda t: t, 170000.5)
IPHONE = export(lambda lat, lng: f"geo:{lat},{lng}", lambda t: t.lower().replace("_", " "), "170000.5")


class PhoneFormats(unittest.TestCase):
    def test_android_export(self):
        places, flights, trips = generate_new_format(ANDROID)
        self.assertEqual((len(places), len(flights), len(trips)), (1, 1, 1))
        self.assertEqual(trips[0]["endLocation"], {"latitudeE7": 361600000, "longitudeE7": -867800000})
        self.assertEqual(trips[0]["distance"], 170000)

    def test_iphone_export_gives_the_same_result_as_android(self):
        self.assertEqual(generate_new_format(IPHONE), generate_new_format(ANDROID))


if __name__ == "__main__":
    unittest.main()
