from decimal import Decimal
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agent.trip_export import OdometerAPIError, export_photo_trip, upload_odometer


def response(body):
    result = BytesIO(body)
    result.status = 200
    return result


class TripExportTest(unittest.TestCase):
    @patch("agent.trip_export.write_workbook")
    @patch("agent.trip_export.urlopen")
    def test_separate_uploads_supply_values_to_existing_writer(self, urlopen, write_workbook):
        urlopen.side_effect = [
            response(b'{"success":true,"odometer_km":57426,"message":null}'),
            response(b'{"success":true,"odometer_km":57472.5,"message":null}'),
        ]
        with TemporaryDirectory() as directory:
            start = Path(directory) / "start.jpg"
            end = Path(directory) / "end.png"
            start.write_bytes(b"departure")
            end.write_bytes(b"arrival")

            template, output = Path("template.xlsx"), Path("record.xlsx")
            record = export_photo_trip(start, end, template, output, "corporate", {}, {})

        first, second = (call.args[0] for call in urlopen.call_args_list)
        for request in (first, second):
            self.assertEqual(request.get_method(), "POST")
            self.assertTrue(request.full_url.endswith("/ai/odometer"))
            self.assertIn(b'name="photo"', request.data)
        self.assertIn(b"Content-Type: image/jpeg\r\n\r\ndeparture", first.data)
        self.assertIn(b"Content-Type: image/png\r\n\r\narrival", second.data)
        self.assertEqual(record, {
            "odometer_start": "57426", "odometer_end": "57472.5",
            "odometer_unit": "km", "distance_km": "46.5",
        })
        write_workbook.assert_called_once_with(template, output, "corporate", {}, [record])

    @patch("agent.trip_export.write_workbook")
    @patch("agent.trip_export.urlopen")
    def test_unreadable_arrival_does_not_overwrite_workbook(self, urlopen, write_workbook):
        retake = "ODO 숫자와 km 단위가 선명하게 보이도록 다시 촬영해 주세요."
        urlopen.side_effect = [
            response(b'{"success":true,"odometer_km":57426,"message":null}'),
            response(json.dumps({"success": False, "odometer_km": None, "message": retake}).encode()),
        ]
        with TemporaryDirectory() as directory:
            start = Path(directory) / "start.jpg"
            end = Path(directory) / "end.jpg"
            start.write_bytes(b"departure")
            end.write_bytes(b"arrival")
            with self.assertRaisesRegex(OdometerAPIError, "도착.*다시 촬영해 주세요"):
                export_photo_trip(start, end, Path("template.xlsx"), Path("record.xlsx"), "corporate", {}, {})
        write_workbook.assert_not_called()

    @patch("agent.trip_export.urlopen")
    def test_odometer_numeric_contract(self, urlopen):
        urlopen.return_value = response(b'{"success":true,"odometer_km":0,"message":null}')
        self.assertEqual(upload_odometer(b"photo", "image/jpeg"), Decimal(0))
        urlopen.return_value = response(b'{"success":true,"odometer_km":true,"message":null}')
        with self.assertRaisesRegex(OdometerAPIError, "숫자형"):
            upload_odometer(b"photo", "image/jpeg")
