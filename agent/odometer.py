"""Read a trip photo with a host-provided vision model and compare odometers."""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from pathlib import Path
import re
from typing import Callable, Literal

Stage = Literal["start", "end"]
Unit = Literal["km", "mi"]
VisionModel = Callable[[bytes, str, str, dict], object]

ODOMETER_VALUE = r"(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,3})?"
UNITS = ("km", "mi")
READING_ISSUES = (
    "odometer_not_found",
    "ambiguous_odometer",
    "unreadable_odometer",
    "unreadable_unit",
)
VISION_INSTRUCTIONS = Path(__file__).with_name("odometer_prompt.md").read_text(
    encoding="utf-8"
)


@dataclass(frozen=True)
class TripPhoto:
    photo_id: str
    trip_context_id: str
    stage: Stage
    image: bytes
    media_type: str


@dataclass(frozen=True)
class OdometerReading:
    photo_id: str
    trip_context_id: str
    stage: Stage
    value: Decimal
    unit: Unit


@dataclass(frozen=True)
class ReadingReview:
    reason: str


def read_odometer(
    photo: TripPhoto, vision_model: VisionModel
) -> OdometerReading | ReadingReview:
    """Pass the image to the model and validate the returned reading."""
    output_schema = {
        "type": "object",
        "properties": {
            "value": {"type": ["string", "null"], "pattern": f"^{ODOMETER_VALUE}$"},
            "unit": {"enum": [*UNITS, None]},
            "issue": {"enum": [*READING_ISSUES, None]},
        },
        "required": ["value", "unit", "issue"],
        "additionalProperties": False,
    }
    result = vision_model(photo.image, photo.media_type, VISION_INSTRUCTIONS, output_schema)
    if not isinstance(result, dict) or result.keys() != {"value", "unit", "issue"}:
        return ReadingReview("invalid_model_output")

    value = result["value"]
    unit = result["unit"]
    issue = result["issue"]
    if issue in READING_ISSUES and value is None and unit is None:
        return ReadingReview(issue)
    if (
        issue is not None
        or unit not in UNITS
        or not isinstance(value, str)
        or re.fullmatch(ODOMETER_VALUE, value) is None
    ):
        return ReadingReview("invalid_model_output")

    return OdometerReading(
        photo_id=photo.photo_id,
        trip_context_id=photo.trip_context_id,
        stage=photo.stage,
        value=Decimal(value),
        unit=unit,
    )


class OdometerPairError(ValueError):
    """The exception message is a machine-readable reason for rejecting the pair."""


def calculate_distance_km(start: OdometerReading, end: OdometerReading) -> Decimal:
    if start.stage != "start" or end.stage != "end":
        raise OdometerPairError("photo_stage_mismatch")
    if start.trip_context_id != end.trip_context_id:
        raise OdometerPairError("trip_context_mismatch")
    if start.photo_id == end.photo_id:
        raise OdometerPairError("duplicate_photo")
    if start.unit != end.unit:
        raise OdometerPairError("unit_mismatch")

    return calculate_odometer_delta_km(start.value, end.value, start.unit)


def calculate_odometer_delta_km(start: Decimal, end: Decimal, unit: Unit) -> Decimal:
    """Apply the same distance rules to OCR and administrator-confirmed readings."""
    if unit not in UNITS:
        raise OdometerPairError("invalid_unit")
    if not start.is_finite() or not end.is_finite() or min(start, end) < 0:
        raise OdometerPairError("invalid_odometer")
    if end < start:
        raise OdometerPairError("odometer_decreased")

    with localcontext() as context:
        context.prec = 28
        distance = end - start
        return distance * Decimal("1.609344") if unit == "mi" else distance
