"""Reviewer screen: a self-contained HTML page per claim, plus an index of all claims.

The page shows the audited decision, each finding with clickable citations, the fraud signals and
score against the threshold, the photos with detector boxes, every evidence record with its source
reference, and the cited clause wording. Claims routed to review carry a small form that exports the
reviewer's decision as JSON, so the human step leaves a trace too.

The arbiter never sees raw files; only this human-facing screen embeds the photos.
"""

import base64
import json
from html import escape
from pathlib import Path

from .decision import FRAUD_THRESHOLD, CitationError, decide
from .evidence import VeriClaimError, read_json
from .ingest import CLAIMS, ingest

MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
        ".bmp": "image/bmp", ".svg": "image/svg+xml"}
ROUTE_LABEL = {"automatic": "Automatic", "human_review": "Human review", "fraud_review": "Fraud review"}
DECISION_LABEL = {"covered": "Covered", "not_covered": "Not covered", "undetermined": "Undetermined"}

CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#1c2430;--muted:#5d6876;--line:#dde2e8;--accent:#00008f;
--ok:#1d7a46;--okbg:#e5f4ec;--warn:#9a5b00;--warnbg:#fdf1dc;--bad:#b42318;--badbg:#fde8e6;--chip:#eef0fb}
@media (prefers-color-scheme:dark){:root{--bg:#12151a;--card:#1b2028;--ink:#e6e9ee;--muted:#9aa4b2;--line:#2c333d;
--accent:#9fa8ff;--ok:#6fd39a;--okbg:#173325;--warn:#f0b75a;--warnbg:#3a2c12;--bad:#ff8a7a;--badbg:#3d1a17;--chip:#262c45}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:1100px;margin:0 auto;padding:24px 16px 64px}
h1{font-size:22px;margin:0}h2{font-size:16px;margin:0 0 12px}a{color:var(--accent)}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:18px;margin-top:16px}
.top{display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between}
.badges{display:flex;gap:8px;flex-wrap:wrap}.badge{padding:4px 10px;border-radius:999px;font-weight:600;font-size:13px}
.ok{background:var(--okbg);color:var(--ok)}.warn{background:var(--warnbg);color:var(--warn)}.bad{background:var(--badbg);color:var(--bad)}
.muted{color:var(--muted)}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px}
.stat b{display:block;font-size:20px}.stat span{color:var(--muted);font-size:13px}
.meter{position:relative;height:10px;background:var(--line);border-radius:5px;margin-top:8px}
.meter i{position:absolute;left:0;top:0;bottom:0;border-radius:5px}.meter s{position:absolute;top:-4px;bottom:-4px;width:2px;background:var(--ink)}
.finding{border-left:3px solid var(--accent);padding:4px 0 4px 12px;margin:12px 0}.finding code{font-size:12px;color:var(--muted)}
.chip{display:inline-block;font:12px ui-monospace,monospace;background:var(--chip);color:var(--accent);padding:2px 7px;border-radius:5px;margin:2px 4px 0 0;text-decoration:none}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:8px;border-top:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:600}td:first-child code{word-break:normal;white-space:nowrap}td code{font-size:12px;word-break:break-all}tr:target{background:var(--chip)}
.photos{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:14px}
figure{margin:0}figure svg{width:100%;height:auto;border-radius:8px;border:1px solid var(--line);background:#fff}
figcaption{font-size:13px;margin-top:6px}audio{width:100%;margin:8px 0}blockquote{margin:6px 0;padding:8px 12px;background:var(--chip);border-radius:6px}.clause{margin:10px 0}.clause b{font-family:ui-monospace,monospace}
.table-wrap{overflow-x:auto}form{display:grid;gap:10px;max-width:520px}select,textarea,button{font:inherit;padding:8px;border-radius:6px;border:1px solid var(--line);background:var(--card);color:var(--ink)}
button{background:var(--accent);color:#fff;border:0;font-weight:600;cursor:pointer}
"""

REVIEW_JS = """
document.getElementById('review').addEventListener('submit', function (event) {
  event.preventDefault();
  var data = new FormData(event.target);
  var record = {claim_id: CLAIM.claim_id, system_decision: CLAIM.decision, system_route: CLAIM.route,
    reviewer_decision: data.get('outcome'), note: data.get('note'), reviewed_at: new Date().toISOString(),
    cited_evidence: CLAIM.citations};
  var blob = new Blob([JSON.stringify(record, null, 2)], {type: 'application/json'});
  var link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = 'review-' + CLAIM.claim_id + '.json';
  link.click();
  document.getElementById('saved').textContent = 'Saved review-' + CLAIM.claim_id + '.json';
});
"""


def _tone(decision):
    if decision["route"] == "fraud_review":
        return "bad"
    if decision["route"] == "human_review":
        return "warn"
    return "ok"


def _chip(ref):
    target = f"#{escape(ref)}" if ref.startswith("ev-") else f"#clause-{escape(ref)}"
    return f'<a class="chip" href="{target}">{escape(ref)}</a>'


def _photo(data_root, item):
    attributes = item.get("attributes", {})
    path = data_root / item.get("source_ref", "").split("#")[0]
    mime = MIME.get(path.suffix.lower())
    status = attributes.get("status")
    if not mime or not path.is_file():
        return f'<figure><figcaption><b>{escape(item["evidence_id"])}</b> · {escape(status or "")}: {escape(item["claim"])}</figcaption></figure>'
    data = base64.b64encode(path.read_bytes()).decode()
    width, height = attributes.get("image_size") or (1200, 700)
    if path.suffix.lower() == ".svg":
        width, height = 1200, 700
    boxes = []
    for detection in attributes.get("detections", []):
        x1, y1, x2, y2 = detection["box_xyxy"]
        color = "#e5484d" if detection["confidence"] >= 0.35 else "#f5a524"
        stroke = max(2, width // 300)
        boxes.append(
            f'<rect x="{x1}" y="{y1}" width="{x2 - x1}" height="{y2 - y1}" fill="none" stroke="{color}" stroke-width="{stroke}"/>'
            f'<text x="{x1 + 4}" y="{max(y1 - 6, 18)}" fill="{color}" font-size="{max(14, width // 45)}" font-family="sans-serif" '
            f'font-weight="700">{escape(detection["class"])} {detection["confidence"]:.2f}</text>')
    tone = "ok" if status == "ok" else "warn"
    damage = attributes.get("damage_detected")
    label = "damage" if damage else "no damage found" if damage is False else status
    return (f'<figure id="photo-{escape(item["evidence_id"])}"><svg viewBox="0 0 {width} {height}" role="img" '
            f'aria-label="{escape(item["claim"])}"><image href="data:{mime};base64,{data}" width="{width}" height="{height}"/>'
            f'{"".join(boxes)}</svg><figcaption><span class="badge {tone}">{escape(str(label))}</span> '
            f'<a class="chip" href="#{escape(item["evidence_id"])}">{escape(item["evidence_id"])}</a><br>'
            f'{escape(item["claim"])}<br><span class="muted">Reader: {escape(str(attributes.get("reader", "-")))}</span>'
            f'</figcaption></figure>')


AUDIO_MIME = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".oga": "audio/ogg",
              ".opus": "audio/ogg", ".flac": "audio/flac", ".webm": "audio/webm", ".aac": "audio/aac"}


def _statement(data_root, item):
    attributes = item.get("attributes", {})
    path = data_root / item.get("source_ref", "").split("#")[0]
    status = attributes.get("status")
    player = ""
    mime = AUDIO_MIME.get(path.suffix.lower())
    if mime and path.is_file() and path.stat().st_size < 8_000_000:
        player = f'<audio controls preload="none" src="data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"></audio>'
    tone = "ok" if status == "ok" else "warn"
    meta = ""
    if status == "ok":
        meta = (f'<div class="muted">Language: {escape(attributes.get("language_label", ""))} '
                f'({attributes.get("language_confidence", 0):.2f}, {escape(attributes.get("language_method", ""))}) · '
                f'ASR: {escape(attributes.get("asr_model", ""))} · zones: {escape(", ".join(attributes.get("zones", [])) or "none")}</div>'
                f'<blockquote dir="auto">{escape(attributes.get("transcript", ""))}</blockquote>')
    return (f'<div class="finding" id="audio-{escape(item["evidence_id"])}"><span class="badge {tone}">{escape(str(status))}</span> '
            f'<a class="chip" href="#{escape(item["evidence_id"])}">{escape(item["evidence_id"])}</a>'
            f'<div>{player}</div>{meta}</div>')


def _evidence_rows(store, cited):
    rows = []
    for item in store["evidences"]:
        if item["source_type"] == "contract":
            continue
        status = item.get("attributes", {}).get("status", "ok")
        tone = "ok" if status == "ok" else "warn"
        star = " ★" if item["evidence_id"] in cited else ""
        rows.append(
            f'<tr id="{escape(item["evidence_id"])}"><td><code>{escape(item["evidence_id"])}</code>{star}</td>'
            f'<td>{escape(item["source_type"])}</td><td>{escape(item["claim"])}</td>'
            f'<td><code>{escape(item.get("source_ref", ""))}</code></td><td>{item["confidence"]:.2f}</td>'
            f'<td><span class="badge {tone}">{escape(status)}</span></td></tr>')
    return "".join(rows)


def render(store, decision, data_root):
    claim_id = escape(store["claim_id"])
    tone = _tone(decision)
    cited = set(decision["citations"])
    score = decision["fraud_score"]
    score_text = "not assessed" if score is None else f"{score:.2f}"
    width = 0 if score is None else min(100, score * 100)
    meter_color = "var(--bad)" if (score or 0) >= FRAUD_THRESHOLD else "var(--warn)" if (score or 0) > 0 else "var(--ok)"
    amount = decision["eligible_amount_eur"]
    findings = "".join(
        f'<div class="finding"><code>{escape(finding["rule"])}</code><div>{escape(finding["text"])}</div>'
        f'<div>{"".join(_chip(ref) for ref in finding["citations"])}</div></div>' for finding in decision["findings"])
    signals = "".join(
        f'<tr><td><code>{escape(signal["signal"])}</code></td><td>{signal["weight"]:.2f}</td>'
        f'<td>{"".join(_chip(ref) for ref in signal["citations"])}</td></tr>' for signal in decision["fraud_signals"])
    signals_html = (f'<div class="table-wrap"><table><tr><th>Signal</th><th>Weight</th><th>Evidence</th></tr>{signals}</table></div>'
                    if signals else '<p class="muted">No fraud signal fired.</p>')
    photos = [item for item in store["evidences"] if item["source_type"] == "image"]
    photos_html = ('<div class="photos">' + "".join(_photo(data_root, item) for item in photos) + "</div>"
                   if photos else '<p class="muted">No photo attached.</p>')
    statements = [item for item in store["evidences"] if item["source_type"] == "audio"]
    statements_html = ('<section class="card"><h2>Recorded statements</h2>' + "".join(_statement(data_root, item) for item in statements)
                       + "</section>") if statements else ""
    clauses = "".join(
        f'<div class="clause" id="clause-{escape(ref)}"><b>{escape(ref)}</b> · {escape(source["attributes"].get("title", ""))}'
        f'<div>{escape(source["claim"])}</div><code class="muted">{escape(source["source_ref"])}</code></div>'
        for ref, source in decision["sources"].items() if ref.startswith("C-"))
    review = ""
    if decision["needs_human_review"]:
        review = f"""<section class="card"><h2>Reviewer decision</h2>
<form id="review"><label>Outcome<br><select name="outcome">
<option value="covered">Covered</option><option value="not_covered">Not covered</option>
<option value="fraud_confirmed">Refer to fraud investigation</option><option value="request_information">Request more evidence</option>
</select></label><label>Note<br><textarea name="note" rows="3" required placeholder="What you checked and why"></textarea></label>
<button type="submit">Save review as JSON</button><span id="saved" class="muted"></span></form></section>
<script>var CLAIM = {json.dumps({key: decision[key] for key in ("claim_id", "decision", "route", "citations")})};
{REVIEW_JS}</script>"""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VeriClaim review · {claim_id}</title><style>{CSS}</style></head><body><main>
<p><a href="index.html">← All claims</a></p>
<div class="top"><h1>Claim {claim_id}</h1><div class="badges">
<span class="badge {tone}">{escape(DECISION_LABEL.get(decision["decision"], decision["decision"]))}</span>
<span class="badge {tone}">{escape(ROUTE_LABEL.get(decision["route"], decision["route"]))}</span></div></div>
<section class="card"><div class="grid">
<div class="stat"><span>Eligible amount</span><b>{"—" if amount is None else f"€{amount:,}"}</b></div>
<div class="stat"><span>Fraud risk</span><b>{escape(decision["fraud_risk"])} · {score_text}</b>
<div class="meter"><i style="width:{width}%;background:{meter_color}"></i><s style="left:{FRAUD_THRESHOLD * 100}%"></s></div>
<span>Review threshold {FRAUD_THRESHOLD:.2f}. A signal is not proof of fraud.</span></div>
<div class="stat"><span>Citations</span><b>{len(decision["citations"])}</b><span>all resolved by the audit</span></div>
<div class="stat"><span>Clauses</span><b>{escape(", ".join(decision["clause_ids"]))}</b></div></div>
<p>{escape(decision["explanation"])}</p></section>
<section class="card"><h2>Findings</h2>{findings}</section>
<section class="card"><h2>Fraud signals</h2>{signals_html}</section>
<section class="card"><h2>Photos</h2>{photos_html}</section>
{statements_html}
<section class="card"><h2>Evidence store</h2><p class="muted">★ cited by the decision. The arbiter saw only these records, never the raw files.</p>
<div class="table-wrap"><table><tr><th>ID</th><th>Source</th><th>Claim</th><th>Reference</th><th>Conf.</th><th>Status</th></tr>
{_evidence_rows(store, cited)}</table></div></section>
<section class="card"><h2>Cited clauses</h2>{clauses}</section>
{review}</main></body></html>"""


def _error_page(claim_id, exc):
    audit = getattr(exc, "audit", None)
    issues = "".join(f"<li>{escape(issue)}</li>" for issue in (audit or {}).get("issues", []))
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VeriClaim review · {escape(claim_id)}</title><style>{CSS}</style></head><body><main><p><a href="index.html">← All claims</a></p>
<h1>Claim {escape(claim_id)}</h1><section class="card"><span class="badge bad">{escape(exc.code)}</span>
<p>{escape(str(exc))}</p><p>The decision was rejected and routed to human review.</p><ul>{issues}</ul></section></main></body></html>"""


def build(out, data_root, claim_ids=None):
    """Write one page per claim and an index. Returns [(claim_id, decision or None)]."""
    out.mkdir(parents=True, exist_ok=True)
    if claim_ids is None:
        claim_ids = [row["claim_id"] for row in read_json(data_root / CLAIMS)]
    results = []
    for claim_id in claim_ids:
        try:
            store = ingest(claim_id, data_root)
            decision = decide(store)
            page = render(store, decision, data_root)
        except (CitationError, VeriClaimError) as exc:
            decision, page = None, _error_page(claim_id, exc)
        (out / f"{claim_id}.html").write_text(page, encoding="utf-8")
        results.append((claim_id, decision))
    rows = "".join(
        f'<tr><td><a href="{escape(claim_id)}.html">{escape(claim_id)}</a></td>'
        + (f'<td><span class="badge {_tone(d)}">{escape(DECISION_LABEL.get(d["decision"], d["decision"]))}</span></td>'
           f'<td>{escape(ROUTE_LABEL.get(d["route"], d["route"]))}</td><td>{escape(d["fraud_risk"])}</td>'
           f'<td>{"—" if d["eligible_amount_eur"] is None else "€" + format(d["eligible_amount_eur"], ",")}</td>'
           f'<td>{escape(", ".join(d["clause_ids"]))}</td>' if d else
           '<td><span class="badge bad">rejected</span></td><td>Human review</td><td>—</td><td>—</td><td>—</td>')
        + "</tr>" for claim_id, d in results)
    (out / "index.html").write_text(f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>VeriClaim review queue</title><style>{CSS}</style></head>
<body><main><h1>VeriClaim review queue</h1><p class="muted">{len(results)} claims. Open a claim to see its evidence, findings and citations.</p>
<section class="card"><div class="table-wrap"><table><tr><th>Claim</th><th>Decision</th><th>Route</th><th>Fraud risk</th><th>Eligible</th><th>Clauses</th></tr>
{rows}</table></div></section></main></body></html>""", encoding="utf-8")
    return results
