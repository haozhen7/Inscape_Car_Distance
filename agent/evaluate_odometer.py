"""Evaluate the agent on labelled trip pairs with a supplied vision adapter."""

import argparse
from decimal import Decimal
from importlib import import_module
import json
from mimetypes import guess_type
from pathlib import Path

from agent.odometer import (
    OdometerPairError,
    ReadingReview,
    TripPhoto,
    VisionModel,
    calculate_distance_km,
    read_odometer,
)


def evaluate_pairs(manifest_path: Path, vision_model: VisionModel) -> dict:
    cases = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        raise ValueError("The manifest must contain a nonempty list of cases.")
    case_ids = [case["case_id"] for case in cases]
    if len(set(case_ids)) != len(case_ids):
        raise ValueError("Case IDs must be unique.")

    results = []
    for case in cases:
        case_id = case["case_id"]
        readings = {}
        photo_results = {}
        for stage in ("start", "end"):
            entry = case[stage]
            path = (manifest_path.parent / entry["path"]).resolve()
            media_type, _ = guess_type(path.name)
            if not media_type or not media_type.startswith("image/"):
                raise ValueError(f"{case_id} {stage}: unsupported image type for {path.name}")
            photo = TripPhoto(str(path), case_id, stage, path.read_bytes(), media_type)
            reading = read_odometer(photo, vision_model)
            readings[stage] = reading
            actual = (
                {"issue": reading.reason}
                if isinstance(reading, ReadingReview)
                else {"value": format(reading.value, "f"), "unit": reading.unit}
            )
            photo_results[stage] = {
                "actual": actual,
                "match": _matches(actual, entry["expected"], "value"),
            }

        invalid_stages = [
            stage for stage, reading in readings.items() if isinstance(reading, ReadingReview)
        ]
        if invalid_stages:
            invalid_output = any(
                readings[stage].reason == "invalid_model_output" for stage in invalid_stages
            )
            trip_result = {"issue": "invalid_model_output" if invalid_output else "review_required"}
        else:
            try:
                distance = calculate_distance_km(readings["start"], readings["end"])
                trip_result = {"distance_km": format(distance, "f")}
            except OdometerPairError as error:
                trip_result = {"issue": str(error)}

        trip_match = _matches(trip_result, case["expected_trip"], "distance_km")
        results.append({
            "case_id": case_id,
            "photos": photo_results,
            "trip": {"actual": trip_result, "match": trip_match},
            "match": trip_match and all(result["match"] for result in photo_results.values()),
        })

    return {
        "cases": len(results),
        "case_matches": sum(case["match"] for case in results),
        "photos": 2 * len(results),
        "photo_matches": sum(photo["match"] for case in results for photo in case["photos"].values()),
        "trip_outcome_matches": sum(case["trip"]["match"] for case in results),
        "results": results,
    }


def _matches(actual: dict, expected: dict, numeric_field: str) -> bool:
    if numeric_field in actual and numeric_field in expected:
        expected = {
            **expected,
            numeric_field: Decimal(expected[numeric_field]),
        }
        actual = {
            **actual,
            numeric_field: Decimal(actual[numeric_field]),
        }
    return actual == expected


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--vision-adapter", required=True, metavar="MODULE:FUNCTION")
    args = parser.parse_args()
    try:
        module, separator, name = args.vision_adapter.partition(":")
        if not separator or not module or not name:
            raise ValueError("Use MODULE:FUNCTION for the vision adapter.")
        vision_model = getattr(import_module(module), name)
        if not callable(vision_model):
            raise ValueError("The vision adapter must be callable.")
        report = evaluate_pairs(args.manifest, vision_model)
    except (OSError, ValueError, KeyError, TypeError, ImportError, AttributeError, ArithmeticError) as error:
        parser.exit(2, f"Evaluation error: {error}\n")

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(report["case_matches"] != report["cases"])


if __name__ == "__main__":
    raise SystemExit(main())
