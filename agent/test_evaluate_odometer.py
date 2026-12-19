import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from agent.evaluate_odometer import evaluate_pairs


class OdometerEvaluationTest(unittest.TestCase):
    def test_scores_reading_accuracy_and_trip_outcome_separately(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            outputs = {
                "start.jpg": {"value": "12450", "unit": "km", "issue": None},
                "end.jpg": {"value": "12520", "unit": "km", "issue": None},
                "earlier.jpg": {"value": "12400", "unit": "km", "issue": None},
                "blurred.jpg": {"value": None, "unit": None, "issue": "unreadable_odometer"},
                "trip-only.jpg": {"value": None, "unit": None, "issue": "odometer_not_found"},
            }
            for name in outputs:
                (root / name).write_bytes(name.encode())

            def vision(image, _media_type, _instructions, _schema):
                return outputs[image.decode()]

            departure = {"path": "start.jpg", "expected": {"value": "12450.0", "unit": "km"}}
            scenarios = (
                ("normal", "end.jpg", {"value": "12520", "unit": "km"}, {"distance_km": "70"}),
                ("reverse", "earlier.jpg", {"value": "12400", "unit": "km"}, {"issue": "odometer_decreased"}),
                ("blur", "blurred.jpg", {"issue": "unreadable_odometer"}, {"issue": "review_required"}),
                ("trip", "trip-only.jpg", {"issue": "odometer_not_found"}, {"issue": "review_required"}),
                ("wrong", "blurred.jpg", {"issue": "odometer_not_found"}, {"issue": "review_required"}),
            )
            manifest = root / "cases.json"
            manifest.write_text(json.dumps([
                {
                    "case_id": name,
                    "start": departure,
                    "end": {"path": path, "expected": expected},
                    "expected_trip": expected_trip,
                }
                for name, path, expected, expected_trip in scenarios
            ]), encoding="utf-8")

            report = evaluate_pairs(manifest, vision)

        self.assertEqual(report["photos"], 10)
        self.assertEqual(report["photo_matches"], 9)
        self.assertEqual(report["trip_outcome_matches"], 5)
        self.assertEqual(report["case_matches"], 4)
        self.assertFalse(report["results"][-1]["match"])
