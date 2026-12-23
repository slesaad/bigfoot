import json
import os
import tempfile
import unittest

import add_export as ae


def at(day, hour=0):
    return f"2024-01-{day:02}T{hour:02}:00:00.000-06:00"


def visit(start, end, place="A", ll=(34.0, -86.0)):
    return {"startTime": start, "endTime": end, "visit": {"topCandidate": {
        "placeId": place, "placeLocation": {"latLng": f"{ll[0]}°, {ll[1]}°"}}}}


def drive(start, end):
    return {"startTime": start, "endTime": end, "activity": {
        "start": {"latLng": "34.0°, -86.0°"}, "end": {"latLng": "35.0°, -86.0°"},
        "distanceMeters": 120000, "topCandidate": {"type": "IN_PASSENGER_VEHICLE"}}}


def path(start, end):
    return {"startTime": start, "endTime": end, "timelinePath": [{"point": "34.0°, -86.0°", "time": start}]}


def place_id(segment):
    return segment["visit"]["topCandidate"]["placeId"]


OLD = [visit(at(1), at(2)), drive(at(2), at(3))]


class AddSegments(unittest.TestCase):
    def test_full_export_adds_only_newer_segments(self):
        new = visit(at(3), at(4))
        self.assertEqual(ae.add_segments(OLD, OLD + [new]), OLD + [new])

    def test_partial_export_is_appended(self):
        new = visit(at(3), at(4))
        self.assertEqual(ae.add_segments(OLD, [new]), OLD + [new])

    def test_same_export_twice_changes_nothing(self):
        self.assertEqual(ae.add_segments(OLD, OLD), OLD)

    def test_older_segments_in_the_export_never_replace_current_ones(self):
        other = visit(at(1), at(2), "wrong", (10.0, 10.0))
        self.assertEqual(ae.add_segments(OLD, [other]), OLD)

    def test_segment_cut_off_by_the_last_export_is_completed(self):
        cut, full = visit(at(3), at(4)), visit(at(3), at(6))
        self.assertEqual(ae.add_segments(OLD + [cut], OLD + [full]), OLD + [full])

    def test_completing_a_path_keeps_the_drive_it_belongs_to(self):
        a, p = drive(at(3), at(4)), path(at(3), at(4))
        longer = path(at(3), at(5))
        self.assertCountEqual(ae.add_segments(OLD + [a, p], [longer]), OLD + [a, longer])

    def test_times_are_compared_across_utc_offsets(self):
        # 05:00Z is 23:00 the day before in UTC-6, so this ends before OLD does.
        early = visit("2024-01-03T04:00:00Z", "2024-01-03T05:00:00Z")
        self.assertEqual(ae.add_segments(OLD, [early]), OLD)

    def test_place_close_to_a_known_one_takes_its_id(self):
        near = visit(at(3), at(4), "B", (34.0005, -86.0))
        self.assertEqual(place_id(ae.add_segments(OLD, [near])[-1]), "A")

    def test_place_further_away_keeps_its_id(self):
        far = visit(at(3), at(4), "B", (34.002, -86.0))
        self.assertEqual(place_id(ae.add_segments(OLD, [far])[-1]), "B")

    def test_inputs_are_not_modified(self):
        near = visit(at(3), at(4), "B", (34.0005, -86.0))
        ae.add_segments(OLD, [near])
        self.assertEqual(place_id(near), "B")


class Gaps(unittest.TestCase):
    def test_gap_between_exports_is_reported(self):
        gaps = ae.find_gaps(OLD + [visit(at(8), at(9))], since=at(2))
        self.assertEqual([(a.day, b.day) for a, b in gaps], [(3, 8)])

    def test_continuous_and_overlapping_segments_have_no_gap(self):
        self.assertEqual(ae.find_gaps([visit(at(1), at(9)), drive(at(2), at(3)), visit(at(9), at(10))], since=at(1)), [])


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.current = os.path.join(self.dir, "Timeline-new.json")
        self.export = os.path.join(self.dir, "export.json")
        self.backups = os.path.join(self.dir, "private")
        self.write(self.current, OLD)

    def write(self, name, segments):
        with open(name, "w", encoding="utf-8") as f:
            json.dump({"semanticSegments": segments}, f, ensure_ascii=False)

    def read(self, name):
        with open(name, encoding="utf-8") as f:
            return json.load(f)["semanticSegments"]

    def run_it(self):
        ae.add_export(self.current, self.export, self.backups, log=lambda *_: None)

    def test_adds_and_keeps_a_backup_only_the_owner_can_read(self):
        new = visit(at(3), at(4))
        self.write(self.export, [new])
        self.run_it()
        self.assertEqual(self.read(self.current), OLD + [new])
        backup, = os.listdir(self.backups)
        self.assertEqual(self.read(os.path.join(self.backups, backup)), OLD)
        for f in (self.current, os.path.join(self.backups, backup)):
            self.assertEqual(os.stat(f).st_mode & 0o777, 0o600)

    def test_nothing_new_writes_nothing(self):
        self.write(self.export, OLD)
        before = os.stat(self.current).st_mtime_ns
        self.run_it()
        self.assertEqual(os.stat(self.current).st_mtime_ns, before)
        self.assertFalse(os.path.exists(self.backups))

    def test_wrong_file_is_refused_and_current_file_kept(self):
        with open(self.export, "w") as f:
            f.write("[]")
        with self.assertRaises(SystemExit):
            self.run_it()
        self.assertEqual(self.read(self.current), OLD)


if __name__ == "__main__":
    unittest.main()
