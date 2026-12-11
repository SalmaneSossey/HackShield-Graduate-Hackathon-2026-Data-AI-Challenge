# VeriClaim · Team Argonath

VeriClaim is a local prototype for the AXA HackShield Data & AI challenge. It reads a claim form, a repair estimate (text, PDF or scan) and damage photos independently, records the sources in a validated EvidenceStore, and returns a coverage decision, fraud-risk assessment, and review route. The same rules apply to every claim ID.

## Run in a WSL checkout

Use Python 3.10. The commands below were tested with Python 3.10.12. In a new checkout, run `python3.10 -m venv .venv` before installing. In the existing WSL workspace, use the supplied `.venv`.

```bash
.venv/bin/python -m pip install -c requirements.lock -e .
.venv/bin/python -m pip check
.venv/bin/python -m vericlaim ingest --claim-id CLM-SYN-001
.venv/bin/python -m vericlaim run --claim-id CLM-SYN-001
.venv/bin/python -m vericlaim evaluate --out results
.venv/bin/python -m vericlaim review --out review   # reviewer screen: open review/index.html
.venv/bin/python -m unittest discover -s tests -v
```

Use `ingest` to inspect the EvidenceStore and `run` to see the audited decision. Both accept `--data-root` for copies of the fixture tree. `decide --store PATH` replays a serialized EvidenceStore. `evaluate` writes the JSON report and the normal-case decision and exits with a nonzero status if a check fails. The install uses the pinned Python packages in [requirements.lock](requirements.lock). Once installed, the CLI runs locally without credentials or network services.

## Evidence and rules

| Step | What happens |
| --- | --- |
| Ingest | The synthetic pack joins JSON claim forms to `policies.json` by policy ID. `CLM-DEMO-001` uses its embedded policy and typed attachment list. Both resolve attachments relative to the form file within the fixture data root. |
| Extract | The form supplies the incident type, date, description and declared amount. The repair reader takes text files, PDF text layers and, for scanned pages or photographed quotes, OCR; it reads the tax-inclusive amount, the date and the damaged area with a page and line reference. Each photo becomes one `ev-image-*` record from the VehiDE damage detector (classes, confidences, pixel boxes). Missing, unreadable, malformed, ambiguous and unanalysable inputs carry explicit statuses. |
| Index policy | The EvidenceStore contains policy facts and the five clauses from the supplied Markdown contract. Each clause has an evidence ID, clause ID, source line range and original wording. The decision rules select the applicable clauses from this index. |
| Decide | The arbiter receives the validated EvidenceStore. It checks for a conflict between the incident type and description, then checks evidence sufficiency, policy dates and coverage, and amount and chronology contradictions. An automatic mechanical exclusion requires an identified policy in force and evidence of mechanical failure without a collision. On covered claims it subtracts the policy deductible from the repair estimate, with a floor of €0. |
| Audit | Each finding has a short explanation and citations. A decision includes resolved source records. The audit checks IDs, checks findings against the rules and structured facts, and matches each cited clause against the complete supported wording, allowing changes in case, whitespace, and simple inline formatting. An invalid citation raises `citation_invalid` for human review. |

For example, `ev-form-estimate-amount` in claim 001 points to `data/synthetic-dataset/claims.json` at `/0/estimated_amount_eur`, while `ev-pdf-estimate-amount` points to `data/sample-claim/repair-estimate.txt` at line 5. In JSON output, paths are relative to the data root. `pdf` is the supplied schema's document source type and the fixture is UTF-8 text. The `ingest` stage reports extraction completeness through `consistency` and initializes the schema's `fraud` fields. The arbiter computes the decision's risk and contradictions from the stored facts.

For collision claims with complete evidence, an amount difference of at least €500 and at least 25% of the document amount adds 0.70 to the risk score. A repair estimate dated before the incident adds 0.70. A damage location that differs between the form, the repair estimate and the photos adds 0.35 per pair (keyword zones are coarse, so two independent mismatches are needed). The score is capped at 1.0 and the fraud-review threshold is 0.70; a score from 0.30 to 0.70 is `medium` and goes to human review. Cases with insufficient evidence have `fraud_risk: "unknown"` and `fraud_score: null`. The score is a rule-based triage signal. `confidence` is a prototype indicator of automatic determination (1.0) or abstention (0.0).

## Multimodal evidence

| Input | Reader | Evidence | When it fails |
| --- | --- | --- | --- |
| Claim form (JSON) | direct field mapping | `ev-form-*`, description zones | `missing` / `malformed` |
| Repair estimate `.txt` | labelled lines | `ev-pdf-estimate-*` with `#L<n>` | `missing` / `unreadable` / `malformed` |
| Repair estimate `.pdf` | pypdf text layer; a page with under 20 characters is rendered (pypdfium2) and OCR'd (RapidOCR) | same, with `#p<page>-L<n>` and `extraction` | `ocr_unavailable` / `unreadable` |
| Photo `.jpg/.png` | YOLOv8s trained on VehiDE (`training/vehide_yolo`, weights in `models/`) | `ev-image-*`: classes, confidences, boxes | `missing` / `unreadable` / `model_unavailable` |
| Illustration `.svg` (fixtures) | its own `<title>/<desc>` annotation, not the detector | `ev-image-*` with damage zones | `unreadable` |

Cross-checks, all computed by the arbiter from the EvidenceStore alone:

- **Photo vs declaration.** No photo shows damage → `photo_damage_unconfirmed`, human review (C-01, C-03). An absence is weak evidence (detector recall 0.47), so it never denies a claim.
- **Location.** Form description, estimate area and photo damage zones (front/rear/left/right/side, French or English) must be compatible; each mismatch is a cited fraud signal (C-01, C-04).
- **Amount and chronology.** Form vs estimate amount, estimate date vs incident date (unchanged).
- **Unavailable input.** Any non-`ok` photo or document status routes to human review; nothing is decided on a missing model or failed OCR.

Damage detector on the official VehiDE validation split (2,324 photos, never used for training): mAP50 0.466, precision 0.55, recall 0.47. Reliable classes: broken glass 0.78, missing part 0.64, broken light 0.52; weak: dent 0.25, scratch 0.29, crack 0.29. Details in [results/vehide-detector-metrics.json](results/vehide-detector-metrics.json). CPU inference is about 0.5 s per photo after a 1 s model load; OCR about 1 s per page.

Install the optional readers with `pip install -e ".[multimodal]"` (pinned versions in [requirements-multimodal.txt](requirements-multimodal.txt)). Without them the pipeline still runs and every check passes: photos and scans get `model_unavailable` / `ocr_unavailable` and go to review.

`vericlaim review --out review` writes one page per claim and an index: decision, findings with clickable citations, fraud signals against the threshold, photos with detector boxes, every evidence record with its source reference, and the cited clause wording. Claims routed to review carry a form that saves the reviewer's outcome and note as JSON.

## Short demo

Run this from the repository root. The perturbation and replay use a temporary fixture copy.

```bash
demo_dir=$(mktemp -d)
cp -R data "$demo_dir/data"
.venv/bin/python -m vericlaim ingest --claim-id CLM-SYN-001 --data-root "$demo_dir/data" > "$demo_dir/store.json"
.venv/bin/python -m vericlaim run --claim-id CLM-SYN-001 --data-root "$demo_dir/data" > "$demo_dir/normal.json"
mv "$demo_dir/data/sample-claim/repair-estimate.txt" "$demo_dir/repair-estimate.txt"
.venv/bin/python -m vericlaim run --claim-id CLM-SYN-001 --data-root "$demo_dir/data" > "$demo_dir/missing.json"
mv "$demo_dir/data" "$demo_dir/raw-inputs"
.venv/bin/python -m vericlaim decide --store "$demo_dir/store.json" > "$demo_dir/replay.json"
cmp "$demo_dir/normal.json" "$demo_dir/replay.json"
.venv/bin/python - "$demo_dir/normal.json" "$demo_dir/missing.json" <<'PY'
import json
import sys
from pathlib import Path

for filename in sys.argv[1:]:
    decision = json.loads(Path(filename).read_text())
    print(decision['decision'], decision['route'], decision['fraud_risk'], decision['clause_ids'])
    print(decision['explanation'])
PY
```

The first output is `covered / automatic` with `C-01` and `C-05`. Follow the €1,550 amount through the €1,850 repair estimate in `store.json` and the €300 deductible. The second output is `undetermined / human_review` with `C-03` and unknown fraud risk. Its evidence points to the form attachment entry whose repair file is missing. `cmp` succeeds when the saved EvidenceStore produces the same decision after the copied input root is moved. The automated isolation check also blocks file reads during arbitration.

## Results for the report

| Claim | Decision | Route | Risk | Clauses |
| --- | --- | --- | --- | --- |
| `CLM-SYN-001` | Covered, €1,550 eligible | Automatic | Low, 0.00 | `C-01`, `C-05` |
| `CLM-SYN-002` | Undetermined (front photo shows no damage) | Human review | Unknown | `C-03`, `C-01` |
| `CLM-SYN-003` | Undetermined | Fraud review | High, 1.00 | `C-01`, `C-04` |
| `CLM-SYN-004` | Excluded | Automatic | Low, 0.00 | `C-02` |

The four public development cases returned 4/4 correct coverage decisions and 4/4 correct routes. Two were automatic with 0/2 errors, one went to human review, and one went to fraud review. The audit resolved 35/35 citations and supported 8/8 findings, with 24/24 extracted-field checks matching the fixture labels. The fraud-review route recorded 1 true positive, 3 true negatives, and zero false positives or negatives against the routing labels. All 31 tests passed. The evaluation report records expected and observed outcomes for all 22 behavior checks, including 8 multimodal ones: text PDF, scanned PDF via OCR, photo without damage, location conflict, single medium signal, missing photo, unavailable model and corrupt photo.

Use the saved report for per-case wall and CPU timings, mean and nearest-rank p95 latency, and the fixture and test details. Latency measures in-process ingestion, policy loading, decision and validation. The estimated API cost is €0 per claim. [Evaluation JSON](results/evaluation.json) · [Generated decision](results/example-decision.json)

## Recorded statements (audio): Darija, Amazigh, French, English

A recorded statement attached to a claim (`.wav`, `.mp3`, `.m4a`, `.ogg`, ...) becomes one `ev-audio-*` record. The language is **never given**: it is detected, and the detected language picks the transcription model.

| Step | Model |
| --- | --- |
| Language ID | `facebook/mms-lid-256` (French, English, Arabic/Hassaniya → Darija, Tachelhit, Central Atlas, Tarifit, Kabyle) |
| Darija vs Amazigh | MMS-LID alone confuses them, so both are transcribed and a router combines the LID log-odds with the two models' confidence (fitted on 75 tuning clips disjoint from the test clips, leave-one-out 88%) |
| French, English | `openai/whisper-small` |
| Darija | `boumehdi/wav2vec2-large-xlsr-moroccan-darija` |
| Amazigh | `facebook/mms-1b-all` with the Tachelhit (`shi`) or Kabyle (`kab`) adapter; Central Atlas and Tarifit have no adapter and use Tachelhit, marked as approximate |

A multilingual lexicon (French, English, Darija in Arabic and Latin script, Amazigh in Latin script) extracts the damage location, a collision mentioned or denied, theft, mechanical failure and a date. The arbiter compares them with the form: a statement that denies the collision, places the damage elsewhere or gives another date is a cited fraud signal (0.35 each, C-04). A missing, silent, undecodable or unidentifiable recording goes to human review.

End-to-end measurement on public test clips never used for tuning (`results/audio-metrics.json`, CPU):

| Language | Clips | Language ID | WER | CER | Mean latency |
| --- | ---: | ---: | ---: | ---: | ---: |
| Darija | 25 | 88% | 1.12 | 0.65 | 5.6 s |
| Amazigh | 25 | 96% | 0.73 | 0.27 | 2.2 s |
| French | 25 | 100% | 0.17 | 0.07 | 12.9 s |
| English | 25 | 100% | 0.03 | 0.01 | 7.4 s |

Darija WER is high partly because Darija has no standard spelling and several DVoice references are truncated (see the examples in the JSON); location and collision keywords survive better than exact words. Amazigh test clips are short phrases. Install with `pip install -e ".[audio]"` and ffmpeg; the four models (about 7 GB) download on first use. Reproduce: `python -m vericlaim.audio_eval MANIFEST.json --out results/audio-metrics.json`.

## Sealed holdouts

Two packs written before their first run, code frozen, run once ([details](results/holdout/SUMMARY.md)):

| Pack | Decisions / routes | Wrong automatic | Fraud route | Citations |
| --- | ---: | ---: | --- | ---: |
| v1, 24 claims (code `e9e18f2`) | **21 / 24** | 0 / 8 | 4 TP, 0 FP, 0 FN | 153 / 153 |
| v2, 16 claims incl. spoken statements (code `cebed91`, after fixing v1's errors) | **16 / 16** | 0 / 7 | 3 TP, 0 FP, 0 FN | 117 / 117 |

v1's three errors all over-routed to human review (photo wording "damaged/cracked", French "sans aucune collision"); they were fixed afterwards and the fixes were measured on v2, which was written after them.

```bash
python data/holdout/build.py && python data/holdout-v2/build.py VOICE.onnx     # regenerate the packs
python -m vericlaim evaluate --data-root data/holdout --out results/holdout --holdout
python -m vericlaim evaluate --data-root data/holdout-v2 --out results/holdout-v2 --holdout
```

## Scope and references

- Development used four visible cases and their perturbations; the sealed holdouts above were written by the same team, so it tests new wording and formats, not real claims. Confirmed-fraud metrics are unavailable. The fraud labels measure review routing.
- The repair reader relies on labelled lines (`Montant total TTC`, `Total TTC`, `Date du devis`, `Zone`, ...); an unlabelled layout is reported as missing, not guessed. Cents are rounded to whole euros and the exact text is kept.
- The detector gives damage type and position in the photo, not the side of the car, so location checks use the photo only when its zone is known. It was trained on VehiDE (Vietnamese street photos, Apache 2.0) and is not measured on real AXA claims.
- The standalone `CLM-DEMO-001` form extracts both estimates and goes to human review because its embedded policy summary omits the effective dates.
- The citation audit checks the rule and source conventions of this supplied policy. It requires human review when the supporting wording changes incompatibly. The fixture inputs are synthetic. [Synthetic pack](data/synthetic-dataset/README.md) · [Data guidance](DATASETS.md)
- Challenge documentation. [Brief](BRIEF.md) · [Architecture](ARCHITECTURE.md) · [EvidenceStore schema](contracts/evidence-store.schema.json) · [Evaluation](EVALUATION.md) · [Evaluator guide](EVALUATOR_GUIDE.md) · [Expected results](RESULTS_EXPECTATIONS.md) · [Submission checklist](SUBMISSION.md)
