"""Fit and evaluate a kilometre candidate classifier on local Apple Vision text."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

MODEL = Path(__file__).with_name("km_model.json")
DISTANCE = re.compile(r"([0-9]+(?:[.,][0-9]+)?)\s*km\b(?!\s*/)", re.I)


def candidates(lines):
    for line in lines:
        text = line["text"]
        for match in DISTANCE.finditer(text):
            number = match[1]
            prefix = text[:match.start()].strip().lower()
            explicit = prefix.endswith(("total", "odo", "odometer"))
            # Distinguish a labelled total from a second trip value on the same line.
            yield float(number.replace(",", ".")), (
                1, int(explicit), int(not prefix), min(len(number.split(".")[0]), 6) / 6,
                int(number.isdigit()), line["x"], line["y"], int(match.start() > 0 and "km" in prefix),
            )


def probability(weights, features):
    score = sum(w * x for w, x in zip(weights, features))
    return 1 / (1 + math.exp(-score))


def fit(samples):
    rows = [(features, int(value == expected)) for lines, expected in samples
            for value, features in candidates(lines) if expected is not None]
    if len({label for _, label in rows}) != 2:
        raise ValueError("Both ODO and non-ODO candidates are needed")
    weights = [0.0] * len(rows[0][0])
    for _ in range(600):
        gradient = [0.0] * len(weights)
        for features, label in rows:
            error = label - probability(weights, features)
            for index, feature in enumerate(features):
                gradient[index] += error * feature
        for index, delta in enumerate(gradient):
            weights[index] += (delta - 0.05 * weights[index]) / len(rows)
    return weights


def predict(lines, weights):
    options = list(candidates(lines))
    labelled = {value for value, features in options if features[1]}
    if labelled:
        return labelled.pop() if len(labelled) == 1 else None
    accepted = {value for value, features in options
                if features[2] and features[4] and probability(weights, features) >= 0.65}
    if len(accepted) != 1:
        return None
    return accepted.pop()


def recognize(paths, executable, *, timeout=None):
    output = subprocess.check_output([executable, *paths], text=True, timeout=timeout)
    results = [json.loads(line) for line in output.splitlines()]
    if len(results) != len(paths):
        raise RuntimeError("Incomplete OCR batch")
    return results


def analyze(image, media_type, instructions, schema):
    """VisionModel adapter for the existing read_odometer and evaluation APIs."""
    with TemporaryDirectory() as directory:
        path = Path(directory) / ("photo.png" if media_type == "image/png" else "photo.jpg")
        path.write_bytes(image)
        lines, = recognize([path], Path(__file__).with_name("recognize"), timeout=30)
    value = predict(lines, json.loads(MODEL.read_text()))
    if value is None:
        return {"value": None, "unit": None, "issue": "unreadable_odometer"}
    return {"value": str(value).removesuffix(".0"), "unit": "km", "issue": None}


def train(paths, labels, observations):
    unique = {}
    for path, lines in zip(paths, observations, strict=True):
        key = path.name.split(".")[0]
        digest = hashlib.sha256(path.read_bytes()).digest()
        unique.setdefault(digest, (key, lines, labels[key]))
    results = {}
    for digest, (key, lines, expected) in unique.items():
        weights = fit([(other, label) for identifier, (_, other, label) in unique.items()
                       if identifier != digest])
        results[key] = predict(lines, weights)
    scored = [key for key in results if labels[key] is not None]
    correct = sum(results[key] == labels[key] for key in scored)
    weights = fit([(lines, label) for _, lines, label in unique.values()])
    MODEL.write_text(json.dumps(weights) + "\n")
    return {"held_out_km": results, "matches": correct, "readable": len(scored),
            "accuracy_pct": round(correct * 100 / len(scored), 2),
            "trained_predictions": {key: predict(lines, weights) for key, lines, _ in unique.values()}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("photos", type=Path, nargs="+")
    parser.add_argument("--labels", type=Path, default=MODEL.with_name("dashboard_labels.json"))
    args = parser.parse_args()
    observations = recognize(args.photos, MODEL.with_name("recognize"))
    print(json.dumps(train(args.photos, json.loads(args.labels.read_text()), observations), indent=2))
