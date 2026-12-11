"""Photo reader: turn each claim photo into one EvidenceStore record.

* Raster photos (jpg, png, ...) go through a YOLOv8s damage detector trained on VehiDE
  (training/vehide_yolo). Each detection keeps its class, confidence and pixel box.
* SVG files are the hackathon's synthetic illustrations, not photographs. They carry their
  own <title>/<desc> annotation, which is read instead of running the detector out of domain.

Failures never raise: a missing file, an unreadable image or an unavailable model becomes a
record with a non-"ok" status, which the decision rules send to human review.
"""

import hashlib
import os
import re
import xml.etree.ElementTree as ElementTree
from pathlib import Path

from .evidence import ROOT, evidence
from .zones import _plain, zones_in

RASTER_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
IMAGE_SUFFIXES = RASTER_SUFFIXES | {".svg"}
DEFAULT_MODEL = ROOT / "models" / "vehide-yolov8s.pt"
MODEL_NAME = "yolov8s-vehide"
DETECTION_CONFIDENCE = 0.35
MAX_DETECTIONS = 10
# Box mAP50 per class on the official VehiDE validation split (2,324 photos), see
# results/vehide-detector-metrics.json. Classes at or above 0.45 count as reliable.
CLASS_MAP50 = {
    "scratch": 0.286, "dent": 0.251, "crack": 0.292, "broken_light": 0.525,
    "missing_part": 0.637, "puncture": 0.484, "broken_glass": 0.785,
}
RELIABLE_MAP50 = 0.45
DETECTOR_RECALL = 0.469
# Matched on accent-free lower case. Word stems cover inflections (damaged, cracked, rayée, cabossé...).
NO_DAMAGE = re.compile(r"\b(?:sans (?:aucun )?dommages?|aucun dommage|pas de dommage|intacte?s?|no (?:visible )?damage"
                       r"|undamaged|not damaged)\b")
DAMAGE = re.compile(r"\b(?:dommage\w*|endommag\w*|damag\w*|dent(?:s|ed)?|bosse\w*|caboss\w*|ray(?:e|ee|es|ees|ure\w*)"
                    r"|scratch\w*|scrap\w*|choc|impact\w*|enfonc\w*|cass\w*|broke\w*|crack\w*|fissur\w*|crumpl\w*"
                    r"|smash\w*|crush\w*|bent|deform\w*|tordu\w*|zone rouge)\b")

_model_cache = {}


def model_path():
    return Path(os.environ.get("VERICLAIM_DAMAGE_MODEL", DEFAULT_MODEL))


def model_available():
    return _load_model(model_path()) is not None


def _load_model(path):
    if path not in _model_cache:
        os.environ.setdefault("YOLO_VERBOSE", "False")   # keep CLI stdout pure JSON
        try:
            from ultralytics import YOLO
        except ImportError:
            _model_cache[path] = None
        else:
            _model_cache[path] = YOLO(str(path)) if path.is_file() else None
    return _model_cache[path]


def _slug(path):
    return re.sub(r"[^a-z0-9]+", "-", Path(path).stem.casefold()).strip("-") or "photo"


def _record(evidence_id, ref, claim, status, confidence=0.0, **attributes):
    return evidence(evidence_id, "image", ref, claim, confidence=confidence, status=status, **attributes)


def _read_svg(path, evidence_id, ref, digest):
    try:
        root = ElementTree.fromstring(path.read_bytes())
    except (OSError, ElementTree.ParseError):
        return _record(evidence_id, ref, f"Photo {path.name} could not be read.", "unreadable", sha256=digest)
    texts = [element.text.strip() for element in root.iter()
             if element.tag.rsplit("}", 1)[-1] in ("title", "desc") and element.text and element.text.strip()]
    annotation = " ".join(texts)
    plain = _plain(annotation)
    if not annotation:
        return _record(evidence_id, ref, f"Illustration {path.name} has no annotation to read.", "unreadable",
                       reader="svg-annotation", sha256=digest)
    damaged = None if not plain else (False if NO_DAMAGE.search(plain) else bool(DAMAGE.search(plain)) or None)
    zones = zones_in(annotation)
    if damaged is None:
        return _record(evidence_id, f"{ref}#desc", f"Illustration {path.name} does not state whether damage is visible.",
                       "unreadable", reader="svg-annotation", annotation=annotation, sha256=digest)
    summary = "shows damage" if damaged else "shows no notable damage"
    return _record(
        evidence_id, f"{ref}#desc", f"Illustration {path.name} {summary}: “{annotation}”", "ok", confidence=0.8,
        reader="svg-annotation", annotation=annotation, damage_detected=damaged,
        damage_zones=zones if damaged else [], view_zones=zones, detections=[], sha256=digest,
    )


def _read_raster(path, evidence_id, ref, digest):
    weights = model_path()
    model = _load_model(weights)
    if model is None:
        return _record(evidence_id, ref, f"Photo {path.name} was not analysed: the damage model is unavailable.",
                       "model_unavailable", reader=MODEL_NAME, sha256=digest)
    try:
        result = model.predict(str(path), conf=0.25, imgsz=1024, verbose=False, device="cpu")[0]
    except Exception:  # noqa: BLE001 - any decoder or model failure is reported, never raised
        return _record(evidence_id, ref, f"Photo {path.name} could not be decoded.", "unreadable",
                       reader=MODEL_NAME, sha256=digest)
    height, width = result.orig_shape
    detections = []
    for box, score, label in zip(result.boxes.xyxy.tolist(), result.boxes.conf.tolist(), result.boxes.cls.tolist()):
        name = result.names[int(label)]
        x1, y1, x2, y2 = (round(value) for value in box)
        detections.append({
            "class": name, "confidence": round(score, 3), "box_xyxy": [x1, y1, x2, y2],
            "source_ref": f"{ref}#box={x1},{y1},{x2},{y2}",
            "reliable_class": CLASS_MAP50.get(name, 0) >= RELIABLE_MAP50,
            "area_ratio": round((x2 - x1) * (y2 - y1) / (width * height), 4),
        })
    detections.sort(key=lambda item: item["confidence"], reverse=True)
    detections = detections[:MAX_DETECTIONS]
    kept = [item for item in detections if item["confidence"] >= DETECTION_CONFIDENCE]
    if kept:
        listed = ", ".join(f"{item['class']} ({item['confidence']:.2f})" for item in kept[:5])
        claim = f"Photo {path.name}: the detector found {listed}."
        confidence = kept[0]["confidence"]
    else:
        claim = (f"Photo {path.name}: the detector found no damage above {DETECTION_CONFIDENCE:.2f}. "
                 f"Its recall is {DETECTOR_RECALL:.2f}, so an absence is weak evidence.")
        confidence = round(1 - DETECTOR_RECALL, 2)
    return _record(
        evidence_id, ref, claim, "ok", confidence=confidence, reader=MODEL_NAME, damage_detected=bool(kept),
        damage_classes=sorted({item["class"] for item in kept}), damage_zones=[], view_zones=[],
        detections=detections, image_size=[width, height], sha256=digest,
    )


def read_photos(photos):
    """photos: list of (resolved Path, source_ref). Returns one evidence record per photo."""
    records, used = [], set()
    for path, ref in photos:
        evidence_id = f"ev-image-{_slug(path)}"
        suffix = 2
        while evidence_id in used:
            evidence_id = f"ev-image-{_slug(path)}-{suffix}"
            suffix += 1
        used.add(evidence_id)
        if not path.is_file():
            records.append(_record(evidence_id, ref, f"Photo {path.name} is missing.", "missing"))
            continue
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            records.append(_record(evidence_id, ref, f"Photo {path.name} could not be read.", "unreadable"))
            continue
        reader = _read_svg if path.suffix.lower() == ".svg" else _read_raster
        records.append(reader(path, evidence_id, ref, digest))
    return records
