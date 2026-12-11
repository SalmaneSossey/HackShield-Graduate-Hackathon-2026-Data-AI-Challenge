"""Repair-document reader: text, PDF text layer, then OCR for scanned pages.

The reader returns numbered lines with a per-line source reference, so every extracted field
cites the exact page and line it came from. Field extraction is deterministic (labelled lines),
which keeps it auditable; a field it cannot read is reported as missing or malformed rather than
guessed, and the decision rules route such claims to human review.
"""

import re
from datetime import date

from .zones import _plain, zones_in

MIN_TEXT_CHARS = 20          # a PDF page with less text than this is treated as a scan
OCR_MIN_CONFIDENCE = 0.5
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}

# Labels in priority order. A higher-priority label wins even if its value is unreadable,
# so a broken "Montant total TTC" never silently falls back to a pre-tax total.
AMOUNT_LABELS = ("montant total ttc", "total ttc", "net a payer", "montant ttc", "total amount due",
                 "amount due", "total incl. vat", "total including vat", "grand total", "total")
DATE_LABELS = ("date du devis", "date devis", "date d'emission", "estimate date", "quote date", "date")
ZONE_LABELS = ("zone", "zones", "zone endommagee", "zones endommagees", "localisation", "damage area",
               "damaged area", "parties", "pieces")
EXCLUDED = re.compile(r"\b(?:ht|hors taxes?|excl\.?|tva|vat)\b")
AMOUNT = re.compile(r"(?<![\d.,])(\d{1,3}(?:[   .,]\d{3})+|\d+)(?:[.,](\d{1,2}))?(?![\d])\s*(?:€|eur\b|euros?\b)?",
                    re.IGNORECASE)
DATES = (
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"), (1, 2, 3)),
    (re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b"), (3, 2, 1)),
)


class DocumentError(Exception):
    def __init__(self, status, detail):
        self.status = status
        super().__init__(detail)


# ----------------------------------------------------------------------------- text sources

def ocr_available():
    return _ocr_engine() is not None


def _ocr_engine():
    try:
        from rapidocr import RapidOCR
    except ImportError:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError:
            return None
    if not hasattr(_ocr_engine, "engine"):
        try:
            _ocr_engine.engine = RapidOCR(params={"Global.log_level": "warning"})
        except TypeError:          # rapidocr_onnxruntime has no params argument
            _ocr_engine.engine = RapidOCR()
    return _ocr_engine.engine


def _ocr_lines(image):
    """OCR a PIL image into text lines, grouping words that share a baseline."""
    engine = _ocr_engine()
    if engine is None:
        raise DocumentError("ocr_unavailable", "The document is a scan and no OCR engine is installed.")
    import numpy

    output = engine(numpy.asarray(image.convert("RGB")))
    if hasattr(output, "boxes"):           # rapidocr >= 2
        boxes, texts, scores = output.boxes, output.txts, output.scores
        items = list(zip(boxes if boxes is not None else [], texts or [], scores or []))
    else:                                  # rapidocr_onnxruntime returns (result, elapse)
        items = [(box, text, score) for box, text, score in (output[0] or [])]
    words = []
    for box, text, score in items:
        if float(score) < OCR_MIN_CONFIDENCE or not str(text).strip():
            continue
        ys = [point[1] for point in box]
        xs = [point[0] for point in box]
        words.append((min(ys), max(ys), min(xs), str(text).strip(), float(score)))
    words.sort()
    lines = []
    for top, bottom, left, text, score in words:
        middle = (top + bottom) / 2
        if lines and abs(middle - lines[-1]["middle"]) <= (bottom - top) * 0.6:
            lines[-1]["parts"].append((left, text))
            lines[-1]["scores"].append(score)
        else:
            lines.append({"middle": middle, "parts": [(left, text)], "scores": [score]})
    return [(" ".join(text for _, text in sorted(line["parts"])), min(line["scores"])) for line in lines]


def _pdf_lines(path, ref):
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError as exc:
        raise DocumentError("unsupported", "PDF support is not installed (pip install pypdf).") from exc
    try:
        pages = [page.extract_text() or "" for page in PdfReader(str(path)).pages]
    except (PdfReadError, OSError, ValueError, KeyError) as exc:
        raise DocumentError("unreadable", "The PDF repair document could not be parsed.") from exc
    if not pages:
        raise DocumentError("unreadable", "The PDF repair document has no pages.")
    lines, methods = [], set()
    for number, text in enumerate(pages, 1):
        if len(text.strip()) >= MIN_TEXT_CHARS:
            methods.add("pdf_text_layer")
            page_lines = [(line, 1.0) for line in text.splitlines()]
        else:
            methods.add("ocr")
            page_lines = _ocr_lines(_render_pdf_page(path, number - 1))
        lines.extend((f"{ref}#p{number}-L{index}", line, confidence)
                     for index, (line, confidence) in enumerate(page_lines, 1))
    return lines, "+".join(sorted(methods))


def _render_pdf_page(path, index):
    try:
        import pypdfium2
    except ImportError as exc:
        raise DocumentError("ocr_unavailable", "Scanned PDF pages need pypdfium2 to be rendered for OCR.") from exc
    try:
        return pypdfium2.PdfDocument(str(path))[index].render(scale=200 / 72).to_pil()
    except Exception as exc:  # noqa: BLE001 - renderer errors become a document status
        raise DocumentError("unreadable", "A scanned PDF page could not be rendered.") from exc


def _image_lines(path, ref):
    try:
        from PIL import Image, UnidentifiedImageError
    except ImportError as exc:
        raise DocumentError("ocr_unavailable", "Scanned documents need Pillow and an OCR engine.") from exc
    try:
        with Image.open(path) as image:
            image.load()
            page = image.copy()
    except (OSError, UnidentifiedImageError) as exc:
        raise DocumentError("unreadable", "The scanned repair document could not be decoded.") from exc
    return [(f"{ref}#L{index}", line, confidence) for index, (line, confidence) in enumerate(_ocr_lines(page), 1)], "ocr"


def read_lines(path, ref):
    """Return ([(line_ref, text, confidence)], method). Raises DocumentError."""
    suffix = path.suffix.lower()
    if not path.is_file():
        raise DocumentError("missing", "The referenced repair document is missing.")
    if suffix == ".pdf":
        return _pdf_lines(path, ref)
    if suffix in IMAGE_SUFFIXES:
        return _image_lines(path, ref)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise DocumentError("unreadable", "The referenced repair document could not be read.") from exc
    return [(f"{ref}#L{index}", line, 1.0) for index, line in enumerate(text.splitlines(), 1)], "text"


# ----------------------------------------------------------------------------- field parsing

def _split(line):
    """Split 'Label: value' (or 'Label value' when OCR lost the colon) into a plain label and value."""
    plain = _plain(line).strip()
    if ":" in plain:
        label, _, value = plain.partition(":")
        return label.strip(" .*-\t"), line.partition(":")[2].strip()
    return plain, ""


def _labelled(lines, labels, exclude=None):
    """Lines whose label is the highest-priority label present. Returns (label, [(ref, value, conf)])."""
    parsed = [(ref, *_split(text), confidence) for ref, text, confidence in lines]
    for wanted in labels:
        hits = []
        for ref, label, value, confidence in parsed:
            if exclude and exclude.search(label) and not exclude.search(wanted):
                continue
            if label == wanted:
                hits.append((ref, value, confidence))
            elif not value and label.startswith(wanted + " "):          # OCR dropped the colon
                hits.append((ref, next(text for r, text, _ in lines if r == ref)[len(wanted):].strip(" :"), confidence))
        if not hits:
            # Two-column layouts (scans, letterheads) put a labelled field after other text on the same
            # line, e.g. "Tel 0522 00 00 00   Date du devis: 18/11/2026". Accept "<label>:" mid-line.
            pattern = re.compile(rf"(?:^|\s){re.escape(wanted)}\s*:\s*(.+)$")
            for ref, text, confidence in lines:
                match = pattern.search(_plain(text))
                if match:
                    value = text[len(text) - len(match[1]):].strip()
                    hits.append((ref, value, confidence))
        if hits:
            return wanted, hits
    return None, []


def parse_amount(value):
    """Return whole euros or None. Cents are rounded to the nearest euro; source_text keeps the exact value."""
    match = AMOUNT.search(value or "")
    if not match:
        return None
    whole = int(re.sub(r"\D", "", match[1]))
    cents = int((match[2] or "0").ljust(2, "0"))
    return whole + (1 if cents >= 50 else 0)


def parse_date(value):
    for pattern, (year, month, day) in DATES:
        match = pattern.search(value or "")
        if match:
            try:
                return date(int(match[year]), int(match[month]), int(match[day])).isoformat()
            except ValueError:
                return None
    return None


def extract_fields(lines):
    """Return {name: dict(value, ref, text, confidence, status)} for amount, date and zone."""
    fields = {}
    for name, labels, parser, exclude in (
        ("amount", AMOUNT_LABELS, parse_amount, EXCLUDED),
        ("date", DATE_LABELS, parse_date, None),
        ("zone", ZONE_LABELS, lambda value: zones_in(value) or None, None),
    ):
        label, hits = _labelled(lines, labels, exclude)
        if not hits:
            fields[name] = {"status": "missing", "value": None, "ref": None}
            continue
        values = [(ref, parser(value), value, confidence) for ref, value, confidence in hits]
        distinct = {repr(value) for _, value, _, _ in values}
        ref, value, text, confidence = values[0]
        if len(hits) > 1 and (name != "zone" or len(distinct) > 1):
            fields[name] = {"status": "malformed", "value": None, "ref": None,
                            "detail": f"{len(hits)} lines labelled '{label}'"}
        elif value is None:
            fields[name] = {"status": "malformed", "value": None, "ref": ref}
        else:
            fields[name] = {"status": "ok", "value": value, "ref": ref, "text": text,
                            "confidence": round(confidence, 3), "label": label}
    return fields
