"""Re-read dashboard text regions proposed by a pretrained PP-OCRv3 CNN."""

from io import BytesIO
import json
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

from agent.local_ocr import MODEL, predict, recognize

RECOGNIZER = Path(__file__).with_name("recognize")
DEFAULT_CNN_MODEL = Path(__file__).with_name("models") / "text_detection_en_ppocrv3_2023may.onnx"


class CNNReader:
    def __init__(self, model: Path):
        import cv2
        import numpy
        from PIL import Image, ImageOps

        self.cv, self.np = cv2, numpy
        self.image, self.image_ops = Image, ImageOps
        try:
            self.detector = cv2.dnn_TextDetectionModel_DB(str(model))
        except cv2.error as error:
            raise RuntimeError(f"Could not open PP-OCRv3 model at {model}") from error
        self.detector.setBinaryThreshold(0.3)
        self.detector.setPolygonThreshold(0.5)
        self.detector.setUnclipRatio(2.0)
        self.detector.setMaxCandidates(200)
        self.detector.setInputMean((123.675, 116.28, 103.53))
        self.detector.setInputScale(tuple(1 / (255 * std) for std in (0.229, 0.224, 0.225)))
        self.lock = Lock()
        self.weights = json.loads(MODEL.read_text())

    def read_regions(self, image: bytes) -> list[dict]:
        """Return crop OCR lines in the original photo's normalized coordinates."""
        with self.image.open(BytesIO(image)) as source:
            photo = self.image_ops.exif_transpose(source).convert("RGB")
        width, height = photo.size
        ratio = 1280 / max(width, height)
        input_size = tuple(32 * ceil(dimension * ratio / 32) for dimension in photo.size)
        # Match the OpenCV Zoo detector's BGR preprocessing. Its output boxes
        # are in the coordinates of the image passed to detect().
        pixels = self.cv.cvtColor(self.np.asarray(photo), self.cv.COLOR_RGB2BGR)
        with self.lock:
            self.detector.setInputSize(input_size)
            polygons, _ = self.detector.detect(pixels)

        regions = []
        with TemporaryDirectory() as directory:
            paths = []
            for polygon in polygons:
                left, top, box_width, box_height = self.cv.boundingRect(polygon)
                if box_width < 1.5 * box_height:
                    continue
                pad_x = ceil(box_height * 0.65)
                pad_y = ceil(box_height * 0.25)
                x0, y0 = max(0, left - pad_x), max(0, top - pad_y)
                x1 = min(width, left + box_width + pad_x)
                y1 = min(height, top + box_height + pad_y)
                if x1 <= x0 or y1 <= y0:
                    continue
                crop = photo.crop((x0, y0, x1, y1))
                if crop.height < 96:
                    crop = crop.resize((round(96 * crop.width / crop.height), 96), self.image.Resampling.LANCZOS)
                path = Path(directory) / f"{len(paths)}.png"
                crop.save(path)
                paths.append(path)
                regions.append((x0, y0, x1 - x0, y1 - y0))
            readings = recognize(paths, RECOGNIZER, timeout=25) if paths else []

        return [
            {
                **line,
                "x": (x + line["x"] * crop_width) / width,
                "y": (y + line["y"] * crop_height) / height,
                "height": line["height"] * crop_height / height,
            }
            for lines, (x, y, crop_width, crop_height) in zip(readings, regions, strict=True)
            for line in lines
        ]

    def analyze(self, image, media_type, instructions, schema):
        try:
            lines = self.read_regions(image)
        except (self.cv.error, self.image.DecompressionBombError) as error:
            raise RuntimeError("CNN text detection failed") from error
        value = predict(lines, self.weights)
        if value is None:
            return {"value": None, "unit": None, "issue": "unreadable_odometer"}
        return {"value": str(value).removesuffix(".0"), "unit": "km", "issue": None}
