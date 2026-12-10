# VeriClaim · Team Argonath

VeriClaim is a local prototype for the AXA HackShield Data & AI challenge. It reads a synthetic auto claim form and a repair estimate independently, records the sources in a validated EvidenceStore, and returns a coverage decision, fraud-risk assessment, and review route. The same rules apply to every claim ID.

## Run in a WSL checkout

Use Python 3.10. The commands below were tested with Python 3.10.12. In a new checkout, run `python3.10 -m venv .venv` before installing. In the existing WSL workspace, use the supplied `.venv`.

```bash
.venv/bin/python -m pip install -c requirements.lock -e .
.venv/bin/python -m pip check
.venv/bin/python -m vericlaim ingest --claim-id CLM-SYN-001
.venv/bin/python -m vericlaim run --claim-id CLM-SYN-001
.venv/bin/python -m vericlaim evaluate --out results
.venv/bin/python -m unittest discover -s tests -v
```

Use `ingest` to inspect the EvidenceStore and `run` to see the audited decision. Both accept `--data-root` for copies of the fixture tree. `decide --store PATH` replays a serialized EvidenceStore. `evaluate` writes the JSON report and the normal-case decision and exits with a nonzero status if a check fails. The install uses the pinned Python packages in [requirements.lock](requirements.lock). Once installed, the CLI runs locally without credentials or network services.

## Evidence and rules

| Step | What happens |
| --- | --- |
| Ingest | The synthetic pack joins JSON claim forms to `policies.json` by policy ID. `CLM-DEMO-001` uses its embedded policy and typed attachment list. Both resolve attachments relative to the form file within the fixture data root. |
| Extract | The form supplies the incident type, date, description and declared amount. The repair parser reads amount and date from the text document. Missing, unreadable, malformed, ambiguous and unsupported repair documents carry explicit statuses. |
| Index policy | The EvidenceStore contains policy facts and the five clauses from the supplied Markdown contract. Each clause has an evidence ID, clause ID, source line range and original wording. The decision rules select the applicable clauses from this index. |
| Decide | The arbiter receives the validated EvidenceStore. It checks for a conflict between the incident type and description, then checks evidence sufficiency, policy dates and coverage, and amount and chronology contradictions. An automatic mechanical exclusion requires an identified policy in force and evidence of mechanical failure without a collision. On covered claims it subtracts the policy deductible from the repair estimate, with a floor of €0. |
| Audit | Each finding has a short explanation and citations. A decision includes resolved source records. The audit checks IDs, checks findings against the rules and structured facts, and matches each cited clause against the complete supported wording, allowing changes in case, whitespace, and simple inline formatting. An invalid citation raises `citation_invalid` for human review. |

For example, `ev-form-estimate-amount` in claim 001 points to `data/synthetic-dataset/claims.json` at `/0/estimated_amount_eur`, while `ev-pdf-estimate-amount` points to `data/sample-claim/repair-estimate.txt` at line 5. In JSON output, paths are relative to the data root. `pdf` is the supplied schema's document source type and the fixture is UTF-8 text. The `ingest` stage reports extraction completeness through `consistency` and initializes the schema's `fraud` fields. The arbiter computes the decision's risk and contradictions from the stored facts.

For collision claims with complete evidence, an amount difference of at least €500 and at least 25% of the document amount adds 0.70 to the risk score. A repair estimate dated before the incident adds 0.70. The score is capped at 1.0 and the fraud-review threshold is 0.70. Cases with insufficient evidence have `fraud_risk: "unknown"` and `fraud_score: null`. The score is a rule-based triage signal. `confidence` is a prototype indicator of automatic determination (1.0) or abstention (0.0).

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
| `CLM-SYN-002` | Undetermined | Human review | Unknown | `C-03` |
| `CLM-SYN-003` | Undetermined | Fraud review | High, 1.00 | `C-01`, `C-04` |
| `CLM-SYN-004` | Excluded | Automatic | Low, 0.00 | `C-02` |

The four public development cases returned 4/4 correct coverage decisions and 4/4 correct routes. Two were automatic with 0/2 errors, one went to human review, and one went to fraud review. The audit resolved 30/30 citations and supported 7/7 findings, with 24/24 extracted-field checks matching the fixture labels. The fraud-review route recorded 1 true positive, 3 true negatives, and zero false positives or negatives against the routing labels. All 18 unit tests passed. The evaluation report records expected and observed outcomes for all 14 behavior checks, including the eight local-plan checks and three pre-push regressions.

Use the saved report for per-case wall and CPU timings, mean and nearest-rank p95 latency, and the fixture and test details. Latency measures in-process ingestion, policy loading, decision and validation. The estimated API cost is €0 per claim. [Evaluation JSON](results/evaluation.json) · [Generated decision](results/example-decision.json)

## Scope and references

- The evaluation uses four visible development cases and their perturbations. Independent holdout accuracy and confirmed-fraud metrics are unavailable. The fraud labels measure review routing.
- The parser covers the supplied text layout, ISO dates, and whole-euro amounts. Image analysis, OCR, audio, and external models are outside this baseline. The amount and date checks do not verify physical damage.
- The standalone `CLM-DEMO-001` form extracts both estimates and goes to human review because its embedded policy summary omits the effective dates.
- The citation audit checks the rule and source conventions of this supplied policy. It requires human review when the supporting wording changes incompatibly. The fixture inputs are synthetic. [Synthetic pack](data/synthetic-dataset/README.md) · [Data guidance](DATASETS.md)
- Challenge documentation. [Brief](BRIEF.md) · [Architecture](ARCHITECTURE.md) · [EvidenceStore schema](contracts/evidence-store.schema.json) · [Evaluation](EVALUATION.md) · [Evaluator guide](EVALUATOR_GUIDE.md) · [Expected results](RESULTS_EXPECTATIONS.md) · [Submission checklist](SUBMISSION.md)
