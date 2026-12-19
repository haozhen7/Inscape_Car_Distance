"""Serve the local odometer reader over HTTP."""

import argparse
from email import policy
from email.parser import BytesParser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from subprocess import SubprocessError

from agent.cnn_ocr import CNNReader, DEFAULT_CNN_MODEL
from agent.odometer import ReadingReview, TripPhoto, read_odometer

MAX_REQUEST_BYTES = 16 * 1024 * 1024
RETAKE_MESSAGE = (
    "누적 주행거리(ODO)를 확인하기 어렵습니다. "
    "빛 반사를 피해 ODO 숫자와 km 단위가 선명하게 보이도록 다시 촬영해 주세요."
)
PHOTO_SIGNATURES = {
    "image/jpeg": b"\xff\xd8\xff",
    "image/png": b"\x89PNG\r\n\x1a\n",
}


class UploadError(ValueError):
    def __init__(self, status: HTTPStatus, message: str):
        super().__init__(message)
        self.status = status


class OdometerHandler(BaseHTTPRequestHandler):
    timeout = 30

    def do_POST(self) -> None:
        if self.path.split("?", 1)[0] != "/ai/odometer":
            self._reply(HTTPStatus.NOT_FOUND, message="route_not_found")
            return

        try:
            image, media_type = self._read_photo()
        except UploadError as error:
            self._reply(error.status, message=str(error))
            return

        photo = TripPhoto("upload", "odometer-api", "start", image, media_type)
        try:
            reading = read_odometer(photo, self.server.vision_model)
        except (OSError, SubprocessError, RuntimeError, ValueError) as error:
            self.log_error("OCR failed (%s)", type(error).__name__)
            self._reply(HTTPStatus.SERVICE_UNAVAILABLE, message="ocr_unavailable")
            return

        if isinstance(reading, ReadingReview):
            if reading.reason == "invalid_model_output":
                self._reply(HTTPStatus.BAD_GATEWAY, message=reading.reason)
            else:
                self._reply(HTTPStatus.OK, message=RETAKE_MESSAGE)
            return

        value = reading.value
        odometer_km = int(value) if value == value.to_integral_value() else float(value)
        self._reply(HTTPStatus.OK, odometer_km=odometer_km)

    def _read_photo(self) -> tuple[bytes, str]:
        content_type = self.headers.get("Content-Type", "")
        if self.headers.get_content_type() != "multipart/form-data" or "\n" in content_type or "\r" in content_type:
            raise UploadError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "multipart_form_data_required")

        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError as error:
            raise UploadError(HTTPStatus.BAD_REQUEST, "invalid_content_length") from error
        if length <= 0 or self.headers.get("Transfer-Encoding"):
            raise UploadError(HTTPStatus.BAD_REQUEST, "invalid_content_length")
        if length > MAX_REQUEST_BYTES:
            raise UploadError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "photo_upload_too_large")

        try:
            body = self.rfile.read(length)
        except TimeoutError as error:
            raise UploadError(HTTPStatus.REQUEST_TIMEOUT, "photo_upload_timeout") from error
        if len(body) != length:
            raise UploadError(HTTPStatus.BAD_REQUEST, "incomplete_photo_upload")

        envelope = b"Content-Type: " + content_type.encode("latin-1") + b"\r\n\r\n" + body
        form = BytesParser(policy=policy.default).parsebytes(envelope)
        if not form.is_multipart() or form.defects:
            raise UploadError(HTTPStatus.BAD_REQUEST, "invalid_multipart_upload")

        photos = [part for part in form.iter_parts()
                  if part.get_param("name", header="content-disposition") == "photo"]
        if len(photos) != 1:
            raise UploadError(HTTPStatus.BAD_REQUEST, "one_photo_required")

        part = photos[0]
        media_type = part.get_content_type()
        signature = PHOTO_SIGNATURES.get(media_type)
        if signature is None:
            raise UploadError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "jpeg_or_png_required")
        image = part.get_payload(decode=True)
        if not image or not image.startswith(signature):
            raise UploadError(HTTPStatus.BAD_REQUEST, "invalid_photo")
        return image, media_type

    def _reply(self, status: HTTPStatus, *, odometer_km=None, message=None) -> None:
        result = {
            "success": message is None,
            "odometer_km": odometer_km,
            "message": message,
        }
        body = json.dumps(result, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--cnn-model", type=Path, default=DEFAULT_CNN_MODEL,
                        help="PP-OCRv3 text detector ONNX model")
    args = parser.parse_args()
    try:
        vision_model = CNNReader(args.cnn_model).analyze
    except (ImportError, RuntimeError, OSError) as error:
        parser.error(f"Could not load the CNN detector: {error}")
    with ThreadingHTTPServer((args.host, args.port), OdometerHandler) as server:
        server.vision_model = vision_model
        print(f"Listening on http://{args.host}:{server.server_port}/ai/odometer", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
