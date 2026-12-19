"""Upload a pair of dashboard photos and export a trip workbook."""

import argparse
from decimal import Decimal
from http.client import HTTPException
import json
from mimetypes import guess_type
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from agent.odometer import calculate_odometer_delta_km
from agent.workbook import ROW_LIMITS, write_workbook


ODOMETER_URL = "http://127.0.0.1:8000/ai/odometer"
PHOTO_FILENAMES = {"image/jpeg": "dashboard.jpg", "image/png": "dashboard.png"}


class OdometerAPIError(ValueError):
    """An upload or odometer reading could not be used."""


def upload_odometer(photo: bytes, media_type: str, *, odometer_url: str = ODOMETER_URL) -> Decimal:
    """Return the reading for one dashboard image for the current trip stage."""
    filename = PHOTO_FILENAMES.get(media_type)
    if not filename:
        raise OdometerAPIError("JPEG 또는 PNG 사진이 필요합니다")
    boundary = uuid4().hex
    header = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="photo"; filename="{filename}"\r\n'
        f"Content-Type: {media_type}\r\n\r\n"
    )
    body = header.encode() + photo + f"\r\n--{boundary}--\r\n".encode()
    request = Request(
        odometer_url, data=body, method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        try:
            response = urlopen(request, timeout=45)
        except HTTPError as error:
            response = error
        with response:
            status = response.status
            result = json.load(response, parse_float=Decimal)
    except (URLError, OSError, HTTPException) as error:
        raise OdometerAPIError("누적거리 API에 연결할 수 없습니다") from error
    except ValueError as error:
        raise OdometerAPIError("누적거리 API의 JSON 응답을 읽을 수 없습니다") from error

    if not isinstance(result, dict):
        raise OdometerAPIError("누적거리 API 응답 형식이 올바르지 않습니다")
    if status != 200 or result.get("success") is not True:
        reason = result.get("message")
        raise OdometerAPIError(reason if isinstance(reason, str) and reason else f"HTTP {status} 판독 실패")

    value = result.get("odometer_km")
    if type(value) not in (int, Decimal):
        raise OdometerAPIError("누적거리 API가 숫자형 odometer_km을 반환해야 합니다")
    reading = Decimal(value)
    if not reading.is_finite() or reading < 0:
        raise OdometerAPIError("누적거리는 0 이상의 유한한 값이어야 합니다")
    return reading


def export_trip_from_readings(
    template: Path, output: Path, form: str, header: dict, trip: dict,
    *, start_km: Decimal, end_km: Decimal,
) -> dict:
    """Fill the original form after both stage readings are confirmed."""
    distance = calculate_odometer_delta_km(start_km, end_km, "km")
    record = {
        **trip,
        "odometer_start": str(start_km),
        "odometer_end": str(end_km),
        "odometer_unit": "km",
        "distance_km": str(distance),
    }
    write_workbook(template, output, form, header, [record])
    return record


def export_photo_trip(
    start_photo: Path, end_photo: Path, template: Path, output: Path,
    form: str, header: dict, trip: dict, *, odometer_url: str = ODOMETER_URL,
) -> dict:
    """Send both photos in separate requests, then fill the workbook."""
    start_image = start_photo.read_bytes()
    end_image = end_photo.read_bytes()
    if start_image == end_image:
        raise OdometerAPIError("출발과 도착에 같은 사진이 지정되었습니다")

    readings = []
    for label, path, image in (("출발", start_photo, start_image), ("도착", end_photo, end_image)):
        media_type, _ = guess_type(path.name)
        try:
            readings.append(upload_odometer(image, media_type or "", odometer_url=odometer_url))
        except OdometerAPIError as error:
            raise OdometerAPIError(f"{label} 사진 판독 실패 ({error})") from error

    start_km, end_km = readings
    return export_trip_from_readings(
        template, output, form, header, trip, start_km=start_km, end_km=end_km,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("form", choices=ROW_LIMITS)
    parser.add_argument("template", type=Path)
    parser.add_argument("metadata", type=Path, help='JSON with "header" and "trip"')
    parser.add_argument("start_photo", type=Path)
    parser.add_argument("end_photo", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--odometer-url", default=ODOMETER_URL)
    args = parser.parse_args()
    try:
        data = json.loads(args.metadata.read_text(encoding="utf-8"))
        result = export_photo_trip(
            args.start_photo, args.end_photo, args.template, args.output,
            args.form, data["header"], data["trip"], odometer_url=args.odometer_url,
        )
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
