# VeriClaim · Team Argonath

Explainable auto-insurance claim decisions, every fact traced to its source.
AXA HackShield Graduate Hackathon 2026, Data & AI challenge.

**Live demo:** https://vericlaim-argonath.vercel.app · **Report:** [results/report](results/report/Argonath_VeriClaim_AXA_Research_Report.pdf)

![Inspection bench](docs/screenshots/demo-real-photo.png)

VeriClaim reads a claim file (form, repair estimate as text, PDF or scan, damage photos, a voice statement in French, English, Darija or Amazigh) and returns **covered**, **not covered**, **human review** or **fraud review**, with cited evidence, contract clauses, an explainable fraud score and a draft letter. Models only extract evidence; deterministic rules decide from that evidence alone, and an audit rejects any decision with an invalid citation.

## Results

| | |
| --- | --- |
| Official synthetic cases | 4 / 4 |
| Blind holdout v1 / v2 | 21 / 24 and 16 / 16, 0 wrong automatic decisions |
| Fraud-review route (blind) | 7 TP, 0 FP, 0 FN |
| Invalid citations | 0 |
| Behaviour checks | 26 / 26 |
| Damage detector (VehiDE val) | mAP50 0.466 overall, 0.78 on broken glass |
| Speech language ID | French 100%, English 100%, Amazigh 96%, Darija 88% |
| Cost | €0 per claim, CPU only |

Protocols and per-case results: [results/holdout/SUMMARY.md](results/holdout/SUMMARY.md) · [results/evaluation.json](results/evaluation.json)

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -c requirements.lock -e .                 # rules, PDF text, tests, evaluation
python -m vericlaim run --claim-id CLM-SYN-001        # decision, citations, letter
python -m vericlaim evaluate --out results            # metrics on the official cases
python -m unittest discover -s tests                  # 37 tests
python app/server.py                                  # demo on http://localhost:8700
```

Optional readers: `pip install -e ".[multimodal]"` (photo detector, OCR) and `pip install -e ".[audio]"` (speech, needs ffmpeg). Without them, photos, scans and recordings are routed to human review. Python 3.10+.

## How it works

```
claim file ─▶ specialists (OCR · YOLOv8s · speech) ─▶ EvidenceStore ─▶ blind arbiter ─▶ citation audit ─▶ decision + letter
               AI reads                               every fact cited   rules only        invalid → human
```

| Path | Contents |
| --- | --- |
| `vericlaim/` | ingestion, readers (`documents`, `vision`, `audio`), `decision` (arbiter + audit), `outputs` (letter, clause retrieval, optional LLM) |
| `app/` | demo server and single-page inspection bench |
| `data/` | official cases, two blind holdouts, demo pack |
| `models/`, `training/` | trained damage detector and its Kaggle notebook |
| `results/` | evaluation reports, metrics, report PDF |

## More

- Technical details, rules, fraud weights, limits and defence answers: [docs/TECHNICAL.md](docs/TECHNICAL.md)
- Challenge documents: [BRIEF.md](BRIEF.md) · [EVALUATION.md](EVALUATION.md) · [EvidenceStore schema](contracts/evidence-store.schema.json)

Team Argonath: Abderrahmane Naitelhaj · Salmane Sossey. Synthetic claim data; damage photos (including the screenshot above) from the VehiDE dataset, Apache 2.0.
