from io import BytesIO
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from agent.odometer import READING_ISSUES
from agent.odometer_api import DEFAULT_CNN_MODEL, OdometerHandler, main


class InMemoryHandler(OdometerHandler):
    def setup(self):
        self.rfile, self.wfile = self.request

    def finish(self):
        pass

    def log_message(self, format, *args):
        pass


def post(reader, field="photo"):
    body = (
        f'--test\r\nContent-Disposition: form-data; name="{field}"; filename="photo.jpg"\r\n'
        "Content-Type: image/jpeg\r\n\r\n"
    ).encode() + b"\xff\xd8\xffimage\r\n--test--\r\n"
    request = (
        "POST /ai/odometer HTTP/1.1\r\nHost: localhost\r\n"
        "Content-Type: multipart/form-data; boundary=test\r\n"
        f"Content-Length: {len(body)}\r\n\r\n"
    ).encode() + body
    response = BytesIO()
    server = SimpleNamespace(vision_model=reader)
    InMemoryHandler((BytesIO(request), response), ("127.0.0.1", 0), server)
    headers, payload = response.getvalue().split(b"\r\n\r\n", 1)
    return int(headers.split()[1]), json.loads(payload)


class OdometerAPITest(unittest.TestCase):
    def test_success_returns_number_and_null_message(self):
        reader = Mock()
        for value, expected in (("25086", 25086), ("25086.5", 25086.5), ("0", 0)):
            with self.subTest(value=value):
                reader.return_value = {"value": value, "unit": "km", "issue": None}
                status, result = post(reader)
                self.assertEqual(status, 200)
                self.assertEqual(result, {"success": True, "odometer_km": expected, "message": None})
                self.assertIs(type(result["odometer_km"]), type(expected))
        self.assertEqual(reader.call_args.args[:2], (b"\xff\xd8\xffimage", "image/jpeg"))

    def test_uncertain_readings_show_retake_guidance(self):
        for reason in READING_ISSUES:
            with self.subTest(reason=reason):
                reader = Mock(return_value={"value": None, "unit": None, "issue": reason})
                status, result = post(reader)
                self.assertEqual(status, 200)
                self.assertFalse(result["success"])
                self.assertIsNone(result["odometer_km"])
                self.assertIn("ODO 숫자와 km 단위가 선명하게 보이도록 다시 촬영해 주세요", result["message"])

    def test_invalid_model_output_is_an_upstream_failure(self):
        reader = Mock(return_value={"value": 57426})
        self.assertEqual(post(reader), (502, {
            "success": False, "odometer_km": None, "message": "invalid_model_output",
        }))

    @patch("agent.odometer_api.ThreadingHTTPServer")
    @patch("agent.odometer_api.CNNReader")
    @patch("sys.argv", ["odometer_api"])
    def test_server_starts_with_the_default_cnn(self, reader, server):
        with patch("builtins.print"):
            main()
        reader.assert_called_once_with(DEFAULT_CNN_MODEL)
        self.assertIs(server.return_value.__enter__.return_value.vision_model, reader.return_value.analyze)

    def test_missing_photo_does_not_call_ocr(self):
        reader = Mock()
        self.assertEqual(post(reader, "other"), (400, {
            "success": False, "odometer_km": None, "message": "one_photo_required",
        }))
        reader.assert_not_called()

    def test_missing_ocr_executable_returns_service_error(self):
        self.assertEqual(post(Mock(side_effect=FileNotFoundError)), (503, {
            "success": False, "odometer_km": None, "message": "ocr_unavailable",
        }))
