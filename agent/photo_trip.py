"""Build an explicitly paired trip preview from two dashboard photos."""
from datetime import datetime
from pathlib import Path
from PIL import Image

from agent.odometer import TripPhoto, ReadingReview, read_odometer, calculate_distance_km


def capture_time(path: Path) -> datetime:
    with Image.open(path) as image:
        exif = image.getexif().get_ifd(34665)
    if not exif.get(36867) or not exif.get(36881):
        raise ValueError("촬영 날짜·시각과 시간대 확인 필요")
    return datetime.strptime(exif[36867] + exif[36881], "%Y:%m:%d %H:%M:%S%z")


def preview_trip(start: Path, end: Path, vision_model) -> dict:
    times = [capture_time(path) for path in (start, end)]
    if times[0] >= times[1]:
        raise ValueError("출발·도착 사진 순서 확인 필요")
    readings = []
    for stage, path in (("start", start), ("end", end)):
        with Image.open(path) as image:
            media_type = image.get_format_mimetype()
        photo = TripPhoto(str(path.resolve()), "preview", stage, path.read_bytes(), media_type)
        reading = read_odometer(photo, vision_model)
        if isinstance(reading, ReadingReview):
            raise ValueError(f"{stage}: {reading.reason}")
        readings.append(reading)
    distance = calculate_distance_km(*readings)
    return {
        "actual_start_at": times[0].isoformat(), "actual_end_at": times[1].isoformat(),
        "odometer_start": str(readings[0].value), "odometer_end": str(readings[1].value),
        "odometer_unit": readings[0].unit, "distance_km": str(distance),
    }
