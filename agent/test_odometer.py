from dataclasses import replace
from decimal import Decimal
import unittest
from unittest.mock import Mock

from agent.odometer import (
    OdometerPairError,
    OdometerReading,
    ReadingReview,
    TripPhoto,
    calculate_distance_km,
    calculate_odometer_delta_km,
    read_odometer,
)


class OdometerTest(unittest.TestCase):
    def setUp(self):
        self.start_photo = TripPhoto("start-photo", "trip-1", "start", b"image", "image/jpeg")
        self.end_photo = TripPhoto("end-photo", "trip-1", "end", b"image", "image/jpeg")

    def test_reads_photo_and_preserves_its_trip_and_stage(self):
        vision = Mock(return_value={"value": "24531.4", "unit": "km", "issue": None})

        self.assertEqual(
            read_odometer(self.start_photo, vision),
            OdometerReading("start-photo", "trip-1", "start", Decimal("24531.4"), "km"),
        )
        image, media_type, instructions, schema = vision.call_args.args
        self.assertEqual((image, media_type), (b"image", "image/jpeg"))
        self.assertIn("Trip A/B", instructions)
        self.assertEqual(set(schema["required"]), {"value", "unit", "issue"})

    def test_rejects_unreadable_or_invalid_output(self):
        cases = (
            ({"value": None, "unit": None, "issue": "odometer_not_found"}, "odometer_not_found"),
            ({"value": None, "unit": None, "issue": "unreadable_unit"}, "unreadable_unit"),
            ({"value": "24531", "unit": "km", "issue": "ambiguous_odometer"}, "invalid_model_output"),
            ({"value": 24531, "unit": "km", "issue": None}, "invalid_model_output"),
            ({"value": "-1", "unit": "km", "issue": None}, "invalid_model_output"),
            ({"value": "24531", "unit": None, "issue": None}, "invalid_model_output"),
        )
        for result, reason in cases:
            with self.subTest(result=result):
                vision = Mock(return_value=result)
                self.assertEqual(read_odometer(self.start_photo, vision), ReadingReview(reason))

    def test_calculates_distance_from_two_photo_readings(self):
        vision = Mock(side_effect=[
            {"value": "24531.4", "unit": "km", "issue": None},
            {"value": "24573.5", "unit": "km", "issue": None},
        ])
        start = read_odometer(self.start_photo, vision)
        end = read_odometer(self.end_photo, vision)

        self.assertEqual(calculate_distance_km(start, end), Decimal("42.1"))
        self.assertEqual(calculate_distance_km(
            replace(start, unit="mi"), replace(end, unit="mi", value=Decimal("24532.4"))
        ), Decimal("1.609344"))
        self.assertEqual(calculate_distance_km(start, replace(end, value=start.value)), Decimal("0"))

    def test_rejects_incompatible_photo_pairs(self):
        start = OdometerReading("start-photo", "trip-1", "start", Decimal("24531"), "km")
        end = OdometerReading("end-photo", "trip-1", "end", Decimal("24573"), "km")
        cases = (
            (replace(end, stage="start"), "photo_stage_mismatch"),
            (replace(end, trip_context_id="trip-2"), "trip_context_mismatch"),
            (replace(end, photo_id=start.photo_id), "duplicate_photo"),
            (replace(end, unit="mi"), "unit_mismatch"),
            (replace(end, value=Decimal("24530")), "odometer_decreased"),
        )
        for reading, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(OdometerPairError, reason):
                calculate_distance_km(start, reading)

    def test_admin_correction_reuses_distance_validation(self):
        self.assertEqual(
            calculate_odometer_delta_km(Decimal("12450"), Decimal("12520"), "km"),
            Decimal("70"),
        )
        for start, end, reason in (
            ("12450", "12400", "odometer_decreased"),
            ("-10", "12520", "invalid_odometer"),
            ("NaN", "12520", "invalid_odometer"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(OdometerPairError, reason):
                calculate_odometer_delta_km(Decimal(start), Decimal(end), "km")
