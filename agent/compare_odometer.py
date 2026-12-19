"""Compare full-frame and CNN-region OCR with the same leave-one-out folds."""

import argparse
import hashlib
import json
from pathlib import Path

from agent.cnn_ocr import CNNReader, RECOGNIZER
from agent.local_ocr import MODEL, fit, predict, recognize


def compare(paths: list[Path], labels: dict, model: Path) -> dict:
    unique = {}
    for path in paths:
        image = path.read_bytes()
        unique.setdefault(hashlib.sha256(image).digest(), (path, image))
    samples = list(unique.values())
    keys = [path.name.split(".", 1)[0] for path, _ in samples]
    expected = [labels[key] for key in keys]
    baseline = recognize([path for path, _ in samples], RECOGNIZER, timeout=60)
    detector = CNNReader(model)
    predictions = []
    for index, ((_, image), key) in enumerate(zip(samples, keys, strict=True)):
        weights = fit([sample for i, sample in enumerate(zip(baseline, expected, strict=True)) if i != index])
        cropped = detector.read_regions(image)
        predictions.append({
            "photo_id": key,
            "expected_km": expected[index],
            "full_frame_km": predict(baseline[index], weights),
            "cnn_regions_km": predict(cropped, weights),
        })

    scored = [row for row in predictions if row["expected_km"] is not None]
    unknown = [row for row in predictions if row["expected_km"] is None]
    summary = {}
    for mode in ("full_frame", "cnn_regions"):
        field = f"{mode}_km"
        matches = sum(row[field] == row["expected_km"] for row in scored)
        summary[mode] = {
            "matches": matches,
            "scored": len(scored),
            "accuracy_pct": round(100 * matches / len(scored), 2) if scored else None,
            "recognized_photos": sum(row[field] is not None for row in predictions),
            "held_for_review_without_reference": sum(row[field] is None for row in unknown),
        }
    return {
        "photos": len(paths),
        "unique_photos": len(samples),
        "method": "leave-one-out; same classifier weights in each fold; no full-frame fallback for CNN",
        "model_sha256": hashlib.sha256(model.read_bytes()).hexdigest(),
        "summary": summary,
        "results": predictions,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cnn-model", required=True, type=Path)
    parser.add_argument("--labels", type=Path, default=MODEL.with_name("dashboard_labels.json"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("photos", type=Path, nargs="+")
    args = parser.parse_args()
    report = compare(args.photos, json.loads(args.labels.read_text()), args.cnn_model)
    rendered = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
