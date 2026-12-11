"""VeriClaim demo server.  Run:  python app/server.py   then open http://localhost:8700

A small JSON API around the real pipeline plus the single-page front end in app/web.
The arbiter still receives only the serialised EvidenceStore; the server additionally
returns the raw files' previews for the human-facing screen.
"""

import base64
import json
import mimetypes
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from vericlaim.decision import FRAUD_THRESHOLD, SIGNAL_WEIGHTS, CitationError, decide  # noqa: E402
from vericlaim.documents import DocumentError, read_lines  # noqa: E402
from vericlaim.evidence import DATA_ROOT, VeriClaimError, read_json  # noqa: E402
from vericlaim.ingest import CLAIMS, POLICIES, ingest  # noqa: E402
from vericlaim.synth import scanned_pdf  # noqa: E402

WEB = Path(__file__).resolve().parent / "web"
HOLDOUT_V2 = ROOT / "data" / "holdout-v2"
DEMO = ROOT / "data" / "demo"
# Real VehiDE photos are not redistributed; put a few .jpg files here to unlock the real-photo scenarios.
PHOTO_DIRS = [Path(os.environ.get("VERICLAIM_DEMO_PHOTOS", ROOT / "data" / "demo-photos")),
              ROOT / "training" / "vehide_yolo" / "output_v5" / "samples"]
WORKSPACES = {}
MAX_WORKSPACES = 40
LOCK = threading.Lock()


# ----------------------------------------------------------------------------- scenarios

def _claims(root):
    return read_json(root / CLAIMS)


def _write_claims(root, claims):
    (root / CLAIMS).write_text(json.dumps(claims, ensure_ascii=False), encoding="utf-8")


def _edit(root, claim_id, attachments=None, **incident):
    claims = _claims(root)
    for claim in claims:
        if claim["claim_id"] == claim_id:
            if attachments is not None:
                claim["attachments"] = attachments
            claim["incident"].update(incident)
    _write_claims(root, claims)


def _scanned(root):
    lines = (root / "sample-claim" / "repair-estimate.txt").read_text(encoding="utf-8").splitlines()
    scanned_pdf(lines, root / "sample-claim" / "repair-estimate-scan.pdf")
    _edit(root, "CLM-SYN-001", ["../sample-claim/damage-left-side.svg", "../sample-claim/repair-estimate-scan.pdf"])


def _rear(root):
    _edit(root, "CLM-SYN-001", description="Rear impact while reversing.")


def _no_estimate(root):
    (root / "sample-claim" / "repair-estimate.txt").unlink()


def _corrupt(root):
    (root / "sample-claim" / "photo.jpg").write_bytes(b"\xff\xd8 not a jpeg")
    _edit(root, "CLM-SYN-001", ["../sample-claim/photo.jpg", "../sample-claim/repair-estimate.txt"])


def _demo_photos():
    for folder in PHOTO_DIRS:
        if folder.is_dir():
            photos = sorted(p for p in folder.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
            if photos:
                return photos
    return []


PREFERRED = ["10112020_081841image901187", "06012020_093420image325836", "03012020_144239image397111"]


def _pick_photo(index):
    photos = _demo_photos()
    by_stem = {p.stem: p for p in photos}
    ordered = [by_stem[s] for s in PREFERRED if s in by_stem] + [p for p in photos if p.stem not in PREFERRED]
    return ordered[index % len(ordered)]


def _real(index, description, quote, statement=None):
    def mutate(root):
        photo = _pick_photo(index)
        shutil.copy(photo, root / "sample-claim" / f"photo-{index}.jpg")
        scanned_pdf(quote, root / "sample-claim" / f"quote-{index}.pdf")
        attachments = [f"../sample-claim/photo-{index}.jpg", f"../sample-claim/quote-{index}.pdf"]
        if statement:
            shutil.copy(HOLDOUT_V2 / "files" / statement, root / "sample-claim" / statement)
            attachments.append(f"../sample-claim/{statement}")
        claims = _claims(root)
        claims.append({"claim_id": f"CLM-PHOTO-{index + 1:03d}", "policy_id": "POL-SYN-AUTO-001",
                       "incident": {"date": "2026-11-17", "type": "collision", "description": description},
                       "estimated_amount_eur": 1850, "attachments": attachments, "reported_by": "policyholder"})
        _write_claims(root, claims)
    return mutate


QUOTE = ["GARAGE DU CENTRE - DEVIS DE REPARATION", "Reference: DEV-2026-118", "Zone: {zone}",
         "Total HT: 1 541,67 EUR", "Montant total TTC: 1 850,00 EUR", "Date du devis: 18/11/2026"]

SCENARIOS = [
    {"id": "real-glass", "title": "Real photo, scanned quote", "note": "Real damage photo (VehiDE dataset, Apache 2.0) through our detector; quote read by OCR.",
     "modalities": ["photo", "scan", "form"], "claim": "CLM-PHOTO-001", "source": DATA_ROOT, "real": True,
     "mutate": _real(0, "Rear window smashed and rear panel dented in a car park.", [l.format(zone="lunette arriere et hayon") for l in QUOTE])},
    {"id": "real-voice", "title": "Real photo, quote and French voice", "note": "Real photo (VehiDE, Apache 2.0), scanned quote and a spoken French statement.",
     "modalities": ["photo", "scan", "voice", "form"], "claim": "CLM-PHOTO-002", "source": HOLDOUT_V2, "real": True,
     "mutate": None},
    {"id": "clean", "title": "Clean collision", "note": "Official case 1: covered automatically, €1,550 after the deductible.",
     "modalities": ["form", "text", "photo"], "claim": "CLM-SYN-001", "source": DATA_ROOT},
    {"id": "missing", "title": "Missing estimate", "note": "Official case 2: no estimate, and the front photo shows no damage.",
     "modalities": ["form", "photo"], "claim": "CLM-SYN-002", "source": DATA_ROOT},
    {"id": "fraud", "title": "Contradictions, fraud review", "note": "Official case 3: amount and date contradict the estimate.",
     "modalities": ["form", "text", "photo"], "claim": "CLM-SYN-003", "source": DATA_ROOT},
    {"id": "mechanical", "title": "Mechanical failure", "note": "Official case 4: excluded by clause C-02.",
     "modalities": ["form", "text"], "claim": "CLM-SYN-004", "source": DATA_ROOT},
    {"id": "voice-en", "title": "English voice, typed PDF", "note": "Spoken English statement and a garage estimate as a real PDF.",
     "modalities": ["voice", "pdf", "photo", "form"], "claim": "DEMO-EN-01", "source": DEMO},
    {"id": "voice-fr", "title": "French voice, scanned estimate", "note": "French statement with the same scanned estimate.",
     "modalities": ["voice", "scan", "photo", "form"], "claim": "DEMO-FR-01", "source": DEMO},
    {"id": "scan", "title": "Scanned estimate", "note": "Case 1 with an image-only PDF read by OCR.",
     "modalities": ["form", "scan", "photo"], "claim": "CLM-SYN-001", "source": DATA_ROOT, "mutate": _scanned},
    {"id": "location", "title": "Location conflict", "note": "The form says rear; estimate and photo say front left.",
     "modalities": ["form", "text", "photo"], "claim": "CLM-SYN-001", "source": DATA_ROOT, "mutate": _rear},
    {"id": "no-estimate", "title": "Estimate removed", "note": "Degraded input: human review, not fraud.",
     "modalities": ["form", "photo"], "claim": "CLM-SYN-001", "source": DATA_ROOT, "mutate": _no_estimate},
    {"id": "corrupt", "title": "Corrupt photo, human review", "note": "Degraded input: undecodable photo, human review.",
     "modalities": ["form", "text", "photo"], "claim": "CLM-SYN-001", "source": DATA_ROOT, "mutate": _corrupt},
]


def _real_voice(root):
    photo = _pick_photo(1)
    shutil.copy(photo, root / "files" / "photo-real.jpg")
    scanned_pdf([l.format(zone="pare-chocs arriere et hayon") for l in QUOTE], root / "files" / "quote-real.pdf")
    claims = _claims(root)
    claims.append({"claim_id": "CLM-PHOTO-002", "policy_id": "HV2-POL-A",
                   "incident": {"date": "2026-11-17", "type": "collision", "description": "Rear-end collision at a red light."},
                   "estimated_amount_eur": 1850,
                   "attachments": ["../files/photo-real.jpg", "../files/quote-real.pdf", "../files/v13.wav"],
                   "reported_by": "policyholder"})
    _write_claims(root, claims)


SCENARIOS[1]["mutate"] = _real_voice


SHOWN = ["real-glass", "real-voice", "voice-en", "fraud", "corrupt"]   # the curated set shown in the demo


def available_scenarios():
    has_photos = bool(_demo_photos())
    by_id = {s["id"]: s for s in SCENARIOS}
    return [by_id[i] for i in SHOWN if has_photos or not by_id[i].get("real")]


# ----------------------------------------------------------------------------- pipeline

def _workspace(source, mutate):
    token = uuid.uuid4().hex[:12]
    root = Path(tempfile.mkdtemp(prefix="vericlaim-web-")) / "data"
    shutil.copytree(source, root)
    if mutate:
        mutate(root)
    WORKSPACES[token] = root
    while len(WORKSPACES) > MAX_WORKSPACES:          # keep disk use bounded on a public server
        old = WORKSPACES.pop(next(iter(WORKSPACES)))
        shutil.rmtree(old.parent, ignore_errors=True)
    return token, root


def _media_url(token, ref):
    return f"/media/{token}/{ref.split('#')[0]}"


def _document_preview(token, root, store):
    documents = []
    for item in store["evidences"]:
        if item["evidence_id"] != "ev-pdf-estimate-document":
            continue
        ref = item["source_ref"].split("#")[0]
        path = root / ref
        preview = {"ref": ref, "status": item["attributes"].get("status"), "method": item["attributes"].get("extraction"),
                   "lines": [], "image": None, "kind": path.suffix.lower().lstrip(".")}
        if path.is_file() and not ref.startswith("synthetic-dataset/claims.json"):
            try:
                lines, _ = read_lines(path, ref)
                preview["lines"] = [{"ref": r, "text": t, "confidence": round(c, 3)} for r, t, c in lines]
            except DocumentError:
                pass
            if path.suffix.lower() == ".pdf":
                try:
                    import pypdfium2
                    image = pypdfium2.PdfDocument(str(path))[0].render(scale=1.4).to_pil()
                    out = path.with_suffix(".preview.png")
                    image.save(out)
                    preview["image"] = _media_url(token, out.relative_to(root).as_posix())
                except Exception:  # noqa: BLE001 - preview only
                    pass
        documents.append(preview)
    return documents


def run_claim(claim_id, token, root):
    timings = {}
    start = time.perf_counter()
    store = ingest(claim_id, root)
    timings["specialists_ms"] = round((time.perf_counter() - start) * 1000, 1)
    serialised = json.dumps(store)                     # the arbiter gets this copy and nothing else
    start = time.perf_counter()
    error = None
    try:
        decision = decide(json.loads(serialised))
    except (CitationError, VeriClaimError) as exc:
        decision, error = None, {"code": exc.code, "message": str(exc)}
    timings["arbiter_ms"] = round((time.perf_counter() - start) * 1000, 2)
    claim = next((c for c in _claims(root) if c["claim_id"] == claim_id), None)
    policy = None
    if claim and claim.get("policy_id"):
        policy = next((p for p in read_json(root / POLICIES) if p["policy_id"] == claim["policy_id"]), None)
    media = {item["evidence_id"]: _media_url(token, item["source_ref"])
             for item in store["evidences"] if item["source_type"] in ("image", "audio") and item.get("source_ref")}
    outputs = None
    if decision:
        from vericlaim.outputs import build_outputs
        start = time.perf_counter()
        outputs = build_outputs(decision, store)
        timings["outputs_ms"] = round((time.perf_counter() - start) * 1000, 1)
    return {"claim": claim, "policy": policy, "store": store, "decision": decision, "error": error, "timings": timings, "outputs": outputs,
            "media": media, "documents": _document_preview(token, root, store), "threshold": FRAUD_THRESHOLD}


def run_scenario(scenario_id):
    scenario = next(s for s in available_scenarios() if s["id"] == scenario_id)
    token, root = _workspace(scenario["source"], scenario.get("mutate"))
    return run_claim(scenario["claim"], token, root)


SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def run_own(payload):
    token, root = _workspace(DATA_ROOT, None)
    uploads = root / "uploads"
    uploads.mkdir()
    attachments = []
    for upload in payload.get("files", [])[:12]:
        name = SAFE_NAME.sub("_", Path(upload["name"]).name)[:80] or "file"
        (uploads / name).write_bytes(base64.b64decode(upload["data"]))
        attachments.append({"type": {"estimate": "document", "photo": "image", "voice": "audio"}[upload["kind"]],
                            "path": f"../uploads/{name}"})
    form = payload.get("form", {})
    claims = _claims(root)
    claims.append({"claim_id": "CLM-YOURS-001", "policy_id": form.get("policy_id", "POL-SYN-AUTO-001"),
                   "incident": {"date": form.get("date", "2026-11-17"), "type": form.get("type", "collision"),
                                "description": form.get("description", "")},
                   "estimated_amount_eur": int(form.get("amount") or 0), "attachments": attachments, "reported_by": "policyholder"})
    _write_claims(root, claims)
    return run_claim("CLM-YOURS-001", token, root)


def _load(path):
    path = ROOT / path
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def metrics():
    def summary(report):
        if not report:
            return None
        m = report["metrics"]
        f = m["fraud_review_classification"]["confusion_matrix"]
        return {"decisions": [m["decision_accuracy"]["numerator"], m["decision_accuracy"]["denominator"]],
                "wrong_automatic": [m["automatic_error_rate"]["numerator"], m["automatic_error_rate"]["denominator"]],
                "fraud": f, "citations": [m["citation_resolution"]["numerator"], m["citation_resolution"]["denominator"]],
                "review_rate": m["review_rate"]["rate"]}
    dev = _load("results/evaluation.json")
    return {"sets": {"Official cases": summary(dev), "Holdout v1 (blind)": summary(_load("results/holdout/evaluation-sealed-v1.json")),
                     "Holdout v2 (blind)": summary(_load("results/holdout-v2/evaluation.json"))},
            "checks": [{"id": c["id"], "passed": c["passed"]} for c in (dev or {}).get("perturbations", [])],
            "detector": _load("results/vehide-detector-metrics.json"), "audio": (_load("results/audio-metrics.json") or {}).get("languages"),
            "weights": SIGNAL_WEIGHTS, "threshold": FRAUD_THRESHOLD,
            "policies": read_json(DATA_ROOT / POLICIES)}


# ----------------------------------------------------------------------------- http

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        if path in ("/", "/index.html"):
            return self._send(200, (WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/api/scenarios":
            return self._send(200, [{k: v for k, v in s.items() if k not in ("mutate", "source")} for s in available_scenarios()])
        if path == "/api/metrics":
            return self._send(200, metrics())
        if path.startswith("/media/"):
            parts = path.split("/", 3)
            root = WORKSPACES.get(parts[2]) if len(parts) == 4 else None
            if root:
                target = (root / parts[3]).resolve()
                if target.is_relative_to(root.resolve()) and target.is_file():
                    kind = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                    return self._send(200, target.read_bytes(), kind)
        self._send(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        if length > 60_000_000:
            return self._send(413, {"error": "upload too large"})
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
            with LOCK:                                   # models are not thread-safe; one claim at a time
                if self.path == "/api/run":
                    return self._send(200, run_scenario(payload["scenario"]))
                if self.path == "/api/own":
                    return self._send(200, run_own(payload))
        except (VeriClaimError, KeyError, StopIteration, ValueError) as exc:
            return self._send(400, {"error": str(exc)})
        self._send(404, {"error": "not found"})


def main():
    port = int(os.environ.get("PORT", 8700))
    server = ThreadingHTTPServer((os.environ.get("HOST", "127.0.0.1"), port), Handler)
    print(f"VeriClaim demo on http://localhost:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
