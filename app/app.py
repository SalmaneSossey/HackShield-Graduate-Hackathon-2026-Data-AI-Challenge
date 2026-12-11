"""VeriClaim demo app.  Run:  streamlit run app/app.py

Analyse a claim end to end (one-click scenarios, degraded cases, or your own files), browse the
review queue, and read the evaluation. The arbiter only ever receives the EvidenceStore.
"""

import base64
import html
import io
import json
import shutil
import sys
import tempfile
import time
from datetime import date, datetime, timezone
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from vericlaim.decision import FRAUD_THRESHOLD, SIGNAL_WEIGHTS, CitationError, decide  # noqa: E402
from vericlaim.evidence import DATA_ROOT, VeriClaimError, read_json  # noqa: E402
from vericlaim.ingest import CLAIMS, POLICIES, ingest  # noqa: E402
from vericlaim.synth import scanned_pdf  # noqa: E402

st.set_page_config(page_title="VeriClaim · Argonath", page_icon="🛡️", layout="wide", initial_sidebar_state="collapsed")

# ----------------------------------------------------------------------------- style

st.markdown("""
<style>
@import url("https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500&display=swap");
:root{--ink:#0b0b0c;--muted:#6b7280;--line:#ececec;--soft:#f7f7f8;--accent:#f26522;--accent-soft:#fff3ec;
--ok:#0f7b45;--ok-bg:#e8f6ee;--warn:#9a5b00;--warn-bg:#fff6e0;--bad:#c0261a;--bad-bg:#fdecea}
html,body,[class*="css"],.stApp,.stMarkdown,.stMarkdown p,.stTextInput,.stSelectbox,button,label,input,textarea{font-family:Inter,system-ui,sans-serif!important}
#MainMenu,footer,header[data-testid="stHeader"]{visibility:hidden;height:0}
.block-container{padding-top:1.6rem;max-width:1180px}
h1,h2,h3{letter-spacing:-0.02em;color:var(--ink)}
.nav{display:flex;align-items:center;justify-content:space-between;margin-bottom:6px}
.logo{font-weight:800;font-size:20px;letter-spacing:-0.03em}.logo span{color:var(--accent)}
.tag{font-size:12px;color:var(--muted);border:1px solid var(--line);border-radius:999px;padding:4px 10px;background:#fff}
.hero{padding:28px 0 8px}.hero h1{font-size:44px;line-height:1.05;font-weight:800;margin:0 0 10px}
.hero p{font-size:18px;color:var(--muted);max-width:760px;margin:0}
.kpis{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin:22px 0 8px}
.kpi{background:#fff;border:1px solid var(--line);border-radius:14px;padding:14px 16px}
.kpi b{display:block;font-size:24px;font-weight:800;letter-spacing:-0.02em}.kpi span{font-size:12.5px;color:var(--muted)}
.card{background:#fff;border:1px solid var(--line);border-radius:16px;padding:20px 22px;margin:10px 0}
.card h4{margin:0 0 10px;font-size:15px;font-weight:700}
.section{margin:26px 0 8px}.section h4{margin:0;font-size:17px;font-weight:700;color:var(--ink)!important}.section span{font-size:13px;color:var(--muted)}
.pill{display:inline-block;padding:3px 10px;border-radius:999px;font-size:12.5px;font-weight:600;margin-right:6px}
.ok{background:var(--ok-bg);color:var(--ok)}.warn{background:var(--warn-bg);color:var(--warn)}.bad{background:var(--bad-bg);color:var(--bad)}
.neutral{background:var(--soft);color:var(--ink);border:1px solid var(--line)}
.decision{display:flex;gap:28px;align-items:flex-start;flex-wrap:wrap}
.decision .big{font-size:34px;font-weight:800;letter-spacing:-0.03em;line-height:1.1}
.decision .label{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.06em;margin-bottom:4px}
.meter{position:relative;height:8px;background:var(--soft);border:1px solid var(--line);border-radius:6px;margin-top:8px;width:220px}
.meter i{position:absolute;left:0;top:0;bottom:0;border-radius:6px}.meter s{position:absolute;top:-5px;bottom:-5px;width:2px;background:var(--ink)}
.steps{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin:8px 0 4px}
.step{border:1px solid var(--line);border-radius:12px;padding:12px;background:#fff}
.step .n{font-size:11px;color:var(--muted);font-weight:600;letter-spacing:.06em}.step b{display:block;font-size:14px;margin:2px 0}
.step small{color:var(--muted);font-size:12px}
.chip{display:inline-block;font:12px "JetBrains Mono",monospace;background:var(--accent-soft);color:#a8400c;padding:2px 7px;border-radius:6px;margin:3px 4px 0 0}
.chip.clause{background:#eef0ff;color:#3340a8}
.finding{border-left:3px solid var(--accent);padding:2px 0 2px 14px;margin:14px 0}.finding code{font-size:12px;color:var(--muted)}
.mono{font-family:"JetBrains Mono",monospace;font-size:12px;color:var(--muted);word-break:break-all}
.transcript{background:var(--soft);border-radius:10px;padding:10px 12px;margin:6px 0;font-size:14px}
.stTabs [data-baseweb="tab-list"]{gap:6px;border-bottom:1px solid var(--line)}
.stTabs [data-baseweb="tab"]{font-weight:600;padding:10px 14px}
.stTabs [aria-selected="true"]{color:var(--accent)!important}
div.stButton>button,div.stDownloadButton>button,div.stFormSubmitButton>button{border-radius:10px;font-weight:600;border:1px solid var(--ink);background:var(--ink);color:#fff}
div.stButton>button:hover{background:#262626;color:#fff;border-color:#262626}
@media (max-width:900px){.kpis{grid-template-columns:repeat(2,1fr)}.steps{grid-template-columns:1fr 1fr}.hero h1{font-size:32px}}
</style>""", unsafe_allow_html=True)


def esc(value):
    return html.escape(str(value))


# ----------------------------------------------------------------------------- scenarios

HOLDOUT_V2 = ROOT / "data" / "holdout-v2"


def _set_attachments(root, claim_id, attachments, **incident):
    path = root / CLAIMS
    claims = read_json(path)
    for claim in claims:
        if claim["claim_id"] == claim_id:
            claim["attachments"] = attachments
            claim["incident"].update(incident)
    path.write_text(json.dumps(claims), encoding="utf-8")


def _remove_estimate(root):
    (root / "sample-claim" / "repair-estimate.txt").unlink()


def _corrupt_photo(root):
    (root / "sample-claim" / "photo.jpg").write_bytes(b"\xff\xd8 not a jpeg")
    _set_attachments(root, "CLM-SYN-001", ["../sample-claim/photo.jpg", "../sample-claim/repair-estimate.txt"])


def _scanned(root):
    lines = (root / "sample-claim" / "repair-estimate.txt").read_text(encoding="utf-8").splitlines()
    scanned_pdf(lines, root / "sample-claim" / "repair-estimate-scan.pdf")
    _set_attachments(root, "CLM-SYN-001", ["../sample-claim/damage-left-side.svg", "../sample-claim/repair-estimate-scan.pdf"])


def _rear_story(root):
    _set_attachments(root, "CLM-SYN-001", ["../sample-claim/damage-left-side.svg", "../sample-claim/repair-estimate.txt"],
                     description="Rear impact while reversing.")


SCENARIOS = {
    "✅  Clean collision": ("CLM-SYN-001", DATA_ROOT, None, "Official case 1: covered automatically, €1,550 after the deductible."),
    "📄  Missing repair estimate": ("CLM-SYN-002", DATA_ROOT, None, "Official case 2: no estimate, and the front photo shows no damage."),
    "🚩  Contradictions": ("CLM-SYN-003", DATA_ROOT, None, "Official case 3: amount and date contradict the estimate."),
    "⚙️  Mechanical failure": ("CLM-SYN-004", DATA_ROOT, None, "Official case 4: excluded by clause C-02."),
    "🧾  Scanned estimate (OCR)": ("CLM-SYN-001", DATA_ROOT, _scanned, "Case 1 with its estimate as an image-only PDF, read by OCR."),
    "🧭  Location conflict": ("CLM-SYN-001", DATA_ROOT, _rear_story, "Form says rear; estimate and photo say front left."),
    "🎙️  Spoken statement agrees": ("HV2-13", HOLDOUT_V2, None, "French voice statement, language detected automatically."),
    "🎙️  Statement denies collision": ("HV2-14", HOLDOUT_V2, None, "The spoken statement contradicts the form."),
    "💥  Degraded: estimate removed": ("CLM-SYN-001", DATA_ROOT, _remove_estimate, "Case 1 with the estimate deleted: human review, not fraud."),
    "💥  Degraded: corrupt photo": ("CLM-SYN-001", DATA_ROOT, _corrupt_photo, "Case 1 with an undecodable photo: human review."),
}


def workspace(source, mutate):
    directory = Path(tempfile.mkdtemp(prefix="vericlaim-app-"))
    root = directory / "data"
    shutil.copytree(source, root)
    if source != DATA_ROOT:          # holdout packs reference the shared contract inside their own tree
        pass
    if mutate:
        mutate(root)
    return root


def run(claim_id, data_root):
    timings = {}
    start = time.perf_counter()
    store = ingest(claim_id, data_root)
    timings["Specialists → EvidenceStore"] = time.perf_counter() - start
    store_json = json.dumps(store)              # the arbiter gets a serialised copy, nothing else
    start = time.perf_counter()
    try:
        decision, error = decide(json.loads(store_json)), None
    except (CitationError, VeriClaimError) as exc:
        decision, error = None, exc
    timings["Blind arbiter + audit"] = time.perf_counter() - start
    return store, decision, error, timings


# ----------------------------------------------------------------------------- rendering

ROUTE = {"automatic": ("Automatic", "ok"), "human_review": ("Human review", "warn"), "fraud_review": ("Fraud review", "bad")}
DECISION = {"covered": "Covered", "not_covered": "Not covered", "undetermined": "Undetermined"}
SOURCE_LABEL = {"form": "Form", "pdf": "Document", "image": "Photo", "audio": "Statement", "contract": "Contract"}


def chip(ref):
    return f'<span class="chip{" clause" if ref.startswith("C-") else ""}">{esc(ref)}</span>'


def pipeline(store, decision, timings):
    groups = {}
    for item in store["evidences"]:
        groups.setdefault(item["source_type"], []).append(item.get("attributes", {}).get("status", "ok"))
    specialist = " · ".join(f"{SOURCE_LABEL.get(k, k)} {len(v)}" for k, v in groups.items() if k != "contract")
    issues = sum(status != "ok" for k, v in groups.items() if k != "contract" for status in v)
    audit = "passed" if decision else "rejected"
    steps = [
        ("01", "Intake", "claim validated", "ok"),
        ("02", "Specialists", specialist, "warn" if issues else "ok"),
        ("03", "EvidenceStore", f"{len(store['evidences'])} records · schema ✓", "ok"),
        ("04", "Blind arbiter", f"{timings['Blind arbiter + audit'] * 1000:.0f} ms · store only", "ok"),
        ("05", "Citation audit", audit, "ok" if decision else "bad"),
    ]
    st.markdown('<div class="steps">' + "".join(
        f'<div class="step"><div class="n">{n}</div><b>{t}</b><small>{esc(d)}</small><br>'
        f'<span class="pill {tone}" style="margin-top:6px">{"✓" if tone == "ok" else "!"}</span></div>'
        for n, t, d, tone in steps) + "</div>", unsafe_allow_html=True)
    total = sum(timings.values())
    shown = f"{total * 1000:.0f} ms" if total < 1 else f"{total:.1f} s"
    st.caption(f"End-to-end {shown} on CPU · {issues} input issue(s) flagged · cost €0 (no paid API)")


def decision_card(decision):
    route, tone = ROUTE[decision["route"]]
    score = decision["fraud_score"]
    width = 0 if score is None else min(100, score * 100)
    color = "var(--bad)" if (score or 0) >= FRAUD_THRESHOLD else "var(--warn)" if (score or 0) > 0 else "var(--ok)"
    amount = decision["eligible_amount_eur"]
    st.markdown(f"""<div class="card"><div class="decision">
<div><div class="label">Decision</div><div class="big">{DECISION[decision['decision']]}</div>
<span class="pill {tone}">{route}</span></div>
<div><div class="label">Eligible amount</div><div class="big">{'—' if amount is None else f'€{amount:,}'}</div>
<span class="mono">{'' if not decision['calculation'] else f"€{decision['calculation']['repair_estimate_eur']:,} − €{decision['calculation']['deductible_eur']:,} deductible"}</span></div>
<div><div class="label">Fraud risk</div><div class="big">{esc(decision['fraud_risk'])}{'' if score is None else f' · {score:.2f}'}</div>
<div class="meter"><i style="width:{width}%;background:{color}"></i><s style="left:{FRAUD_THRESHOLD * 100}%"></s></div>
<span class="mono">review threshold {FRAUD_THRESHOLD:.2f} · a signal is never proof</span></div>
<div><div class="label">Clauses</div><div class="big">{esc(', '.join(decision['clause_ids']))}</div>
<span class="mono">{len(decision['citations'])} citations, all resolved</span></div>
</div><p style="margin:16px 0 0;color:#374151">{esc(decision['explanation'])}</p></div>""", unsafe_allow_html=True)


def findings(decision):
    body = "".join(f'<div class="finding"><code>{esc(f["rule"])}</code><div>{esc(f["text"])}</div>'
                   f'<div>{"".join(chip(ref) for ref in f["citations"])}</div></div>' for f in decision["findings"])
    signals = "".join(f'<tr><td><code>{esc(s["signal"])}</code></td><td>{s["weight"]:.2f}</td>'
                      f'<td>{"".join(chip(r) for r in s["citations"])}</td></tr>' for s in decision["fraud_signals"])
    signals = (f'<table style="width:100%;font-size:13px"><tr><th align=left>Signal</th><th align=left>Weight</th>'
               f'<th align=left>Evidence</th></tr>{signals}</table>' if signals else '<span class="mono">No fraud signal fired.</span>')
    left, right = st.columns([3, 2])
    left.markdown(f'<div class="card"><h4>Why — findings and citations</h4>{body}</div>', unsafe_allow_html=True)
    right.markdown(f'<div class="card"><h4>Fraud signals</h4>{signals}</div>', unsafe_allow_html=True)


def _boxed_photo(path, detections):
    from PIL import Image, ImageDraw

    image = Image.open(path).convert("RGB")
    draw = ImageDraw.Draw(image)
    for det in detections:
        x1, y1, x2, y2 = det["box_xyxy"]
        color = (242, 101, 34) if det["confidence"] >= 0.35 else (245, 165, 36)
        draw.rectangle([x1, y1, x2, y2], outline=color, width=max(3, image.width // 250))
        draw.text((x1 + 6, max(0, y1 - 22)), f"{det['class']} {det['confidence']:.2f}", fill=color)
    return image


def media(store, data_root):
    photos = [i for i in store["evidences"] if i["source_type"] == "image"]
    statements = [i for i in store["evidences"] if i["source_type"] == "audio"]
    if photos:
        st.markdown('<div class="section"><h4>Photos — what the vision specialist saw</h4></div>', unsafe_allow_html=True)
        columns = st.columns(3)
        for column, item in zip(columns * 3, photos):
            attributes = item["attributes"]
            path = data_root / item["source_ref"].split("#")[0]
            with column:
                if path.suffix.lower() == ".svg" and path.is_file():
                    data = base64.b64encode(path.read_bytes()).decode()
                    st.markdown(f'<img src="data:image/svg+xml;base64,{data}" style="width:100%;border-radius:12px;border:1px solid #ececec">',
                                unsafe_allow_html=True)
                elif path.is_file() and attributes.get("status") == "ok":
                    st.image(_boxed_photo(path, attributes.get("detections", [])), use_container_width=True)
                tone = "ok" if attributes.get("status") == "ok" else "warn"
                st.markdown(f'<span class="pill {tone}">{esc(attributes.get("status"))}</span>{chip(item["evidence_id"])}'
                            f'<div style="font-size:13px;margin-top:6px">{esc(item["claim"])}</div>', unsafe_allow_html=True)
    for item in statements:
        attributes = item["attributes"]
        path = data_root / item["source_ref"].split("#")[0]
        st.markdown('<div class="section"><h4>Recorded statement — language detected automatically</h4></div>', unsafe_allow_html=True)
        if path.is_file():
            st.audio(path.read_bytes())
        if attributes.get("status") == "ok":
            st.markdown(f'<span class="pill neutral">{esc(attributes.get("language_label"))} · {attributes.get("language_confidence", 0):.2f}</span>'
                        f'<span class="pill neutral">zones: {esc(", ".join(attributes.get("zones", [])) or "none")}</span>'
                        f'{"<span class=\'pill bad\'>denies collision</span>" if attributes.get("denies_collision") else ""}'
                        f'<div class="transcript" dir="auto">{esc(attributes.get("transcript"))}</div>'
                        f'<span class="mono">{esc(attributes.get("asr_model"))}</span>', unsafe_allow_html=True)
        else:
            st.markdown(f'<span class="pill warn">{esc(attributes.get("status"))}</span> {esc(item["claim"])}', unsafe_allow_html=True)


def evidence_table(store, decision):
    cited = set(decision["citations"]) if decision else set()
    rows = [{"cited": "★" if i["evidence_id"] in cited else "", "id": i["evidence_id"], "source": SOURCE_LABEL.get(i["source_type"], i["source_type"]),
             "status": i.get("attributes", {}).get("status", "ok"), "claim": i["claim"], "reference": i.get("source_ref", ""),
             "confidence": round(i["confidence"], 2)} for i in store["evidences"] if i["source_type"] != "contract"]
    st.markdown('<div class="section"><h4>EvidenceStore — the only input the arbiter receives</h4>'
                '<span>★ cited by the decision · every reference points to a file, line, page or pixel box</span></div>',
                unsafe_allow_html=True)
    st.dataframe(rows, use_container_width=True, hide_index=True)
    a, b = st.columns(2)
    a.download_button("Download EvidenceStore (JSON)", json.dumps(store, indent=2, ensure_ascii=False), f"{store['claim_id']}-store.json")
    if decision:
        b.download_button("Download decision (JSON)", json.dumps(decision, indent=2, ensure_ascii=False), f"{store['claim_id']}-decision.json")


def clauses(decision):
    body = "".join(f'<div style="margin:10px 0"><span class="chip clause">{esc(ref)}</span> <b>{esc(src["attributes"].get("title", ""))}</b>'
                   f'<div>{esc(src["claim"])}</div><span class="mono">{esc(src["source_ref"])}</span></div>'
                   for ref, src in decision["sources"].items() if ref.startswith("C-"))
    st.markdown(f'<div class="card"><h4>Contract clauses cited</h4>{body}</div>', unsafe_allow_html=True)


def reviewer(decision):
    if not decision["needs_human_review"]:
        return
    with st.form(f"review-{decision['claim_id']}"):
        st.markdown("#### Human in the loop — reviewer decision")
        outcome = st.selectbox("Outcome", ["Covered", "Not covered", "Refer to fraud investigation", "Request more evidence"])
        note = st.text_area("What did you check?", placeholder="e.g. called the garage, the estimate date was a typo")
        if st.form_submit_button("Record review", type="primary"):
            record = {"claim_id": decision["claim_id"], "system_decision": decision["decision"], "system_route": decision["route"],
                      "reviewer_outcome": outcome, "note": note, "reviewed_at": datetime.now(timezone.utc).isoformat()}
            st.session_state.setdefault("reviews", []).append(record)
            st.success("Review recorded. It is kept with the system decision for the audit trail.")
    if st.session_state.get("reviews"):
        st.download_button("Download review log (JSON)", json.dumps(st.session_state["reviews"], indent=2), "review-log.json")


def show(claim_id, data_root):
    with st.spinner("Specialists reading the file…"):
        store, decision, error, timings = run(claim_id, data_root)
    pipeline(store, decision, timings)
    if error:
        st.markdown(f'<div class="card"><span class="pill bad">{esc(error.code)}</span> {esc(error)}'
                    f'<p>The decision was rejected and routed to human review.</p></div>', unsafe_allow_html=True)
        evidence_table(store, None)
        return
    decision_card(decision)
    findings(decision)
    media(store, data_root)
    evidence_table(store, decision)
    clauses(decision)
    reviewer(decision)


# ----------------------------------------------------------------------------- pages

def header():
    st.markdown("""<div class="nav"><div class="logo">Veri<span>Claim</span></div>
<div><span class="tag">Team Argonath · AXA HackShield 2026</span></div></div>
<div class="hero"><h1>Explainable claim decisions,<br>traced to the evidence.</h1>
<p>Form, repair estimate, photos and voice statements in Darija, Amazigh, French or English go in. A covered / not covered / review
decision comes out, with every fact cited to its source and a fraud score you can read. AI reads; code decides.</p></div>
<div class="kpis">
<div class="kpi"><b>16 / 16</b><span>blind holdout v2 decisions</span></div>
<div class="kpi"><b>0</b><span>wrong automatic decisions on 40 blind claims</span></div>
<div class="kpi"><b>0%</b><span>decisions with an invalid citation</span></div>
<div class="kpi"><b>4 languages</b><span>auto-detected speech, incl. Darija &amp; Amazigh</span></div>
<div class="kpi"><b>€0</b><span>per claim · runs on a laptop CPU</span></div>
</div>""", unsafe_allow_html=True)


def analyse_page():
    mode = st.radio("Source", ["Try a scenario", "Submit your own claim"], horizontal=True, label_visibility="collapsed")
    if mode == "Try a scenario":
        names = list(SCENARIOS)
        choice = st.pills("Scenario", names, default=names[0], label_visibility="collapsed") or names[0]
        claim_id, source, mutate, blurb = SCENARIOS[choice]
        st.markdown(f'<span class="mono">{esc(claim_id)} — {esc(blurb)}</span>', unsafe_allow_html=True)
        key = f"ws::{choice}"
        if key not in st.session_state:
            st.session_state[key] = workspace(source, mutate)
        show(claim_id, st.session_state[key])
    else:
        own_claim()


def own_claim():
    policies = read_json(DATA_ROOT / POLICIES)
    with st.form("own"):
        a, b, c = st.columns(3)
        incident_date = a.date_input("Incident date", value=date(2026, 11, 17))
        kind = b.selectbox("Incident type", ["collision", "mechanical_failure", "theft", "glass"])
        amount = c.number_input("Declared amount (€)", min_value=0, value=1850, step=50)
        description = st.text_input("What happened?", "Lateral impact on the front left door while parking.")
        policy = st.selectbox("Policy", [p["policy_id"] for p in policies],
                              format_func=lambda pid: next(f"{p['policy_id']} · {', '.join(p['coverage'])} · deductible €{p['deductible_eur']}"
                                                           f" · {p['effective_from']} → {p['effective_to']}" for p in policies if p["policy_id"] == pid))
        estimate = st.file_uploader("Repair estimate (txt, PDF, scan)", type=["txt", "pdf", "png", "jpg", "jpeg"])
        photos = st.file_uploader("Damage photos", type=["jpg", "jpeg", "png", "webp", "svg"], accept_multiple_files=True)
        audio = st.file_uploader("Recorded statement (any language)", type=["wav", "mp3", "m4a", "ogg", "opus", "webm", "flac"])
        submitted = st.form_submit_button("Analyse claim", type="primary")
    if not submitted:
        st.caption("Tip: leave the estimate out, or upload a photo that shows no damage, to see how the system routes to a human.")
        return
    root = workspace(DATA_ROOT, None)
    uploads = root / "uploads"
    uploads.mkdir()
    attachments = []
    for upload, kind_name in [(estimate, "estimate"), *[(p, "photo") for p in photos], (audio, "audio")]:
        if upload is None:
            continue
        name = Path(upload.name).name.replace(" ", "_")
        (uploads / name).write_bytes(upload.getvalue())
        entry = {"type": {"estimate": "document", "photo": "image", "audio": "audio"}[kind_name], "path": f"../uploads/{name}"}
        attachments.append(entry)
    claims = read_json(root / CLAIMS)
    claims.append({"claim_id": "CLM-YOURS-001", "policy_id": policy,
                   "incident": {"date": incident_date.isoformat(), "type": kind, "description": description},
                   "estimated_amount_eur": int(amount), "attachments": attachments, "reported_by": "policyholder"})
    (root / CLAIMS).write_text(json.dumps(claims), encoding="utf-8")
    show("CLM-YOURS-001", root)


@st.cache_data(show_spinner="Deciding every claim in the queue…")
def queue_rows():
    rows = []
    for label, source in (("Official", DATA_ROOT), ("Holdout v1", ROOT / "data" / "holdout")):
        for claim in read_json(source / CLAIMS):
            try:
                d = decide(ingest(claim["claim_id"], source))
                rows.append({"set": label, "claim": claim["claim_id"], "route": ROUTE[d["route"]][0], "decision": DECISION[d["decision"]],
                             "fraud risk": d["fraud_risk"], "score": d["fraud_score"], "eligible €": d["eligible_amount_eur"],
                             "clauses": ", ".join(d["clause_ids"]), "why": d["findings"][-1]["text"][:140]})
            except VeriClaimError as exc:
                rows.append({"set": label, "claim": claim["claim_id"], "route": "Human review", "decision": "Rejected", "why": str(exc)})
    order = {"Fraud review": 0, "Human review": 1, "Automatic": 2}
    return sorted(rows, key=lambda r: order.get(r["route"], 3))


def queue_page():
    st.markdown('<div class="section"><h4>Review queue</h4><span>What a claims handler sees: fraud reviews first, '
                'then human reviews. Automatic decisions stay auditable.</span></div>', unsafe_allow_html=True)
    rows = queue_rows()
    counts = {r: sum(row["route"] == r for row in rows) for r in ("Fraud review", "Human review", "Automatic")}
    a, b, c = st.columns(3)
    a.metric("Fraud review", counts["Fraud review"]); b.metric("Human review", counts["Human review"]); c.metric("Automatic", counts["Automatic"])
    st.dataframe(rows, use_container_width=True, hide_index=True)


def _load(path):
    path = ROOT / path
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def evaluation_page():
    dev, v1, v1_fixed, v2 = (_load(p) for p in ("results/evaluation.json", "results/holdout/evaluation-sealed-v1.json",
                                                 "results/holdout/evaluation.json", "results/holdout-v2/evaluation.json"))
    def line(name, report, note):
        if not report:
            return None
        m = report["metrics"]
        f = m["fraud_review_classification"]["confusion_matrix"]
        return {"set": name, "decisions": f"{m['decision_accuracy']['numerator']}/{m['decision_accuracy']['denominator']}",
                "routes": f"{m['routing_accuracy']['numerator']}/{m['routing_accuracy']['denominator']}",
                "wrong automatic": f"{m['automatic_error_rate']['numerator']}/{m['automatic_error_rate']['denominator']}",
                "fraud TP/FP/FN": f"{f['tp']}/{f['fp']}/{f['fn']}", "citations": f"{m['citation_resolution']['numerator']}/{m['citation_resolution']['denominator']}",
                "review rate": f"{m['review_rate']['rate']:.0%}", "note": note}
    st.markdown('<div class="section"><h4>Decisions</h4><span>Blind holdouts were written before their first run, code frozen, run once.</span></div>', unsafe_allow_html=True)
    st.dataframe([r for r in (line("Official (dev)", dev, "4 public cases"), line("Holdout v1 · sealed", v1, "blind run"),
                              line("Holdout v1 · after fixes", v1_fixed, "no longer blind"),
                              line("Holdout v2 · sealed", v2, "written after the fixes")) if r], use_container_width=True, hide_index=True)
    if dev:
        checks = dev["perturbations"]
        st.markdown(f'<div class="card"><h4>Behaviour checks — {sum(c["passed"] for c in checks)}/{len(checks)} pass</h4>'
                    + "".join(f'<span class="pill {"ok" if c["passed"] else "bad"}">{esc(c["id"])}</span>' for c in checks) + "</div>",
                    unsafe_allow_html=True)
    a, b = st.columns(2)
    detector = _load("results/vehide-detector-metrics.json")
    if detector:
        with a:
            st.markdown(f'<div class="card"><h4>Damage detector · VehiDE val ({detector["val_images"]:,} photos)</h4>'
                        f'<span class="pill neutral">mAP50 {detector["mAP50"]:.3f}</span><span class="pill neutral">precision {detector["precision"]:.2f}</span>'
                        f'<span class="pill neutral">recall {detector["recall"]:.2f}</span></div>', unsafe_allow_html=True)
            st.bar_chart({k: round(v, 3) for k, v in sorted(detector["per_class_mAP50"].items(), key=lambda kv: -kv[1])}, horizontal=True, color="#f26522")
    comparison = _load("results/detector-comparison.json")
    audio = _load("results/audio-metrics.json")
    if audio:
        with b:
            st.markdown('<div class="section"><h4>Speech · language detected automatically</h4></div>', unsafe_allow_html=True)
            st.dataframe([{"language": k.capitalize(), "clips": v["clips"], "language ID": f"{v['language_id_accuracy']:.0%}",
                           "WER": v["wer"], "CER": v["cer"], "latency s": v["mean_latency_s"]} for k, v in audio["languages"].items()],
                         use_container_width=True, hide_index=True)
    if comparison:
        st.markdown('<div class="section"><h4>Detectors compared on the same 2,324 VehiDE photos</h4></div>', unsafe_allow_html=True)
        st.dataframe([{"model": k, "mAP50": round(v["mAP50"], 3), "mAP50-95": round(v["mAP50_95"], 3), "precision": round(v["precision"], 3),
                       "recall": round(v["recall"], 3), "GPU ms": round(v["inference_ms"], 1)} for k, v in comparison["results"].items()],
                     use_container_width=True, hide_index=True)
    st.markdown("""<div class="card"><h4>Limits we measured and those we did not</h4>
<ul><li>Holdouts were written by our team: they test new wording and formats, not real claims.</li>
<li>Fraud labels measure the review route on staged contradictions, not confirmed fraud.</li>
<li>Darija transcription is the weakest link (no standard spelling); keywords still drive the facts.</li>
<li>The detector is weak on dents and scratches and does not know the side of the car.</li></ul></div>""", unsafe_allow_html=True)


def how_page():
    st.markdown(f"""<div class="card"><h4>Architecture</h4>
<div class="steps">
<div class="step"><div class="n">INPUT</div><b>Claim file</b><small>form · estimate (txt/PDF/scan) · photos · voice</small></div>
<div class="step"><div class="n">AI READS</div><b>Specialists</b><small>OCR · YOLOv8s (VehiDE) · MMS-LID + Whisper / wav2vec2 Darija / MMS Amazigh</small></div>
<div class="step"><div class="n">CONTRACT</div><b>EvidenceStore</b><small>JSON-schema validated, every record cites file + line / page / box</small></div>
<div class="step"><div class="n">CODE DECIDES</div><b>Blind arbiter</b><small>deterministic rules, sees the store only, never raw files</small></div>
<div class="step"><div class="n">TRUST</div><b>Citation audit</b><small>replays every finding; invalid → rejected → human</small></div>
</div></div>
<div class="card"><h4>Fraud score — fixed, documented weights</h4>
{''.join(f'<span class="pill neutral">{esc(k)} · {v:.2f}</span>' for k, v in SIGNAL_WEIGHTS.items())}
<p class="mono">score = min(1, Σ weights) · ≥ {FRAUD_THRESHOLD:.2f} fraud review · 0.30–0.70 human review · a signal is never proof (C-04)</p></div>
<div class="card"><h4>Always sent to a human</h4><ul>
<li>missing, unreadable or ambiguous documents; photos or recordings that cannot be analysed</li>
<li>photos that show no damage; any fraud signal; theft and glass (no clause); unknown policies</li>
<li>a description that contradicts the incident type; any citation-audit failure</li></ul></div>""", unsafe_allow_html=True)


header()
tabs = st.tabs(["Analyse a claim", "Review queue", "Evaluation", "How it works"])
with tabs[0]:
    analyse_page()
with tabs[1]:
    queue_page()
with tabs[2]:
    evaluation_page()
with tabs[3]:
    how_page()
