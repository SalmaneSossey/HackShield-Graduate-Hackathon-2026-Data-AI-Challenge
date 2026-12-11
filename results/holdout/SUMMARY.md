# Holdout evaluation

Two sealed packs, each written (claims, policies, estimates, photos, labels) before its first run,
with the decision code frozen and run once. Labels come from the contract clauses and the documented
routing policy. Fixes made after seeing v1's errors were measured on v2, which was written afterwards.

| Pack | Code | Decisions / routes | Wrong automatic | Fraud route (TP/FP/FN) | Citations resolved |
| --- | --- | ---: | ---: | --- | ---: |
| **v1, sealed** (24 claims) | `e9e18f2` | **21 / 24** | 0 / 8 | 4 / 0 / 0 | 153 / 153 |
| v1 after fixes (no longer blind) | `cebed91` | 24 / 24 | 0 / 8 | 4 / 0 / 0 | 176 / 176 |
| **v2, sealed** (16 claims, incl. 2 spoken statements) | `cebed91` | **16 / 16** | 0 / 7 | 3 / 0 / 0 | 117 / 117 |

```bash
python -m vericlaim evaluate --data-root data/holdout --out results/holdout --holdout
python -m vericlaim evaluate --data-root data/holdout-v2 --out results/holdout-v2 --holdout
```

Reports: [evaluation-sealed-v1.json](evaluation-sealed-v1.json) (the blind run),
[evaluation.json](evaluation.json) (v1 after fixes), [../holdout-v2/evaluation.json](../holdout-v2/evaluation.json).

## v1 errors and their fixes

All three v1 errors were safe: they over-routed to human review, none paid or refused a claim wrongly.

| Claim | Expected | Observed (sealed) | Cause | Fix (`cebed91`) |
| --- | --- | --- | --- | --- |
| HOL-002 | covered, €1,300 | human review | Photo annotation "damaged bumper ... cracked": the illustration reader knew `damage`, not `damaged` or `cracked`. | Damage vocabulary uses word stems in English and French (damag*, crack*, scratch*, endommag*, ray*, caboss*, fissur*, ...). |
| HOL-021 | not covered | human review | Same photo, same cause. | Same fix. |
| HOL-011 | not covered (C-02) | human review | "sans aucune collision" was not recognised; the no-collision pattern was English only. | French and English no-collision wording (sans collision, aucune collision, pas eu d'accident, no/without collision, ...). |

## v2 content

New wording and formats not seen before: French descriptions, "Net a payer" and "Total incl. VAT" totals,
`dd.mm.yyyy` dates, a scanned estimate read by OCR, duplicated totals, a theft-only policy, a policy not
yet in force, and two spoken French statements synthesised with Piper (one agrees with the claim, one denies
the collision). Mean latency 1.3 s per claim, p95 11.8 s (the audio claims; models load once per process).

## Limits

The claims and labels were written by the team that wrote the rules, so the packs measure generalisation to
new wording, formats and combinations, not to real claims. Fraud labels measure the review route on staged
contradictions, not confirmed fraud. Photos are synthetic illustrations; the detector on real photos is
measured on VehiDE ([../vehide-detector-metrics.json](../vehide-detector-metrics.json)), audio on public
speech test sets ([../audio-metrics.json](../audio-metrics.json)).
