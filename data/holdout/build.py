"""Generate the sealed holdout pack: 24 claims, 4 policies, quotes (text, PDF, scan) and photos.

Labels in LABELS were written from the contract clauses and the documented routing policy
before the pipeline was run on these cases (code frozen at commit e9e18f2). They are never
used to tune rules. Run from the repository root:  python data/holdout/build.py
"""
import json
from pathlib import Path

from vericlaim.synth import scanned_pdf, text_pdf

ROOT = Path(__file__).resolve().parent
FILES = ROOT / "files"
PACK = ROOT / "synthetic-dataset"

POLICIES = [
    {"policy_id": "HOL-POL-001", "coverage": ["collision_damage"], "effective_from": "2026-01-01",
     "effective_to": "2026-12-31", "deductible_eur": 500},
    {"policy_id": "HOL-POL-002", "coverage": ["theft", "glass"], "effective_from": "2026-01-01",
     "effective_to": "2026-12-31", "deductible_eur": 300},
    {"policy_id": "HOL-POL-003", "coverage": ["collision_damage", "glass"], "effective_from": "2026-06-01",
     "effective_to": "2027-05-31", "deductible_eur": 0},
    {"policy_id": "HOL-POL-004", "coverage": ["collision_damage"], "effective_from": "2025-01-01",
     "effective_to": "2025-12-31", "deductible_eur": 400},
]

SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="700" viewBox="0 0 1200 700">
  <title>{title}</title>
  <desc>{desc}</desc>
  <rect width="1200" height="700" fill="#f2f4f7"/>
  <rect x="220" y="300" width="760" height="200" rx="60" fill="#dfe6ee" stroke="#33404f" stroke-width="10"/>
  <circle cx="380" cy="510" r="60" fill="#33404f"/><circle cx="820" cy="510" r="60" fill="#33404f"/>
  {mark}
  <text x="60" y="80" font-family="sans-serif" font-size="40" fill="#33404f">{title}</text>
</svg>"""
MARK = '<rect x="{x}" y="320" width="160" height="110" fill="#d64545" opacity="0.8"/>'
PHOTOS = {
    "photo-front-damage.svg": ("Front view, crumpled bumper", "The front bumper and hood show a deep dent.", 230),
    "photo-rear-damage.svg": ("Rear view, damaged bumper", "The rear bumper is cracked and pushed in.", 810),
    "photo-left-damage.svg": ("Left side view, scraped door", "A long scratch runs along the left door.", 520),
    "photo-intact.svg": ("Front view", "Clean front view, no damage visible on the bumper or hood.", None),
}


def quote(name, lines, kind="txt"):
    path = FILES / name
    if kind == "txt":
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    elif kind == "pdf":
        path.write_bytes(text_pdf(lines))
    else:
        scanned_pdf(lines, path)
    return f"../files/{name}"


def fr(ref, ttc, date, zone, ht=None):
    lines = ["GARAGE SYNTHETIQUE - DEVIS DE REPARATION", f"Reference: {ref}", f"Zone endommagee: {zone}"]
    if ht:
        lines.append(f"Total HT: {ht}")
    return lines + [f"Total TTC: {ttc}", f"Date du devis: {date}"]


def claim(cid, policy, date, kind, description, amount, attachments):
    return {"claim_id": cid, "policy_id": policy,
            "incident": {"date": date, "type": kind, "description": description},
            "estimated_amount_eur": amount, "attachments": attachments, "reported_by": "policyholder"}


def label(cid, decision, route, risk, clauses, eligible=None, note=""):
    row = {"claim_id": cid, "coverage_decision": decision, "route": route, "fraud_risk": risk,
           "required_citations": clauses, "rationale": note}
    if eligible is not None:
        row["eligible_amount_eur"] = eligible
    return row


def main():
    FILES.mkdir(exist_ok=True)
    for name, (title, desc, x) in PHOTOS.items():
        (FILES / name).write_text(SVG.format(title=title, desc=desc, mark=MARK.format(x=x) if x else ""), encoding="utf-8")
    front, rear, left, intact = (f"../files/{n}" for n in PHOTOS)
    claims, labels = [], []

    def add(c, l):
        claims.append(c)
        labels.append(l)

    add(claim("HOL-001", "HOL-POL-001", "2026-10-10", "collision", "Front-end collision at a roundabout.", 2400,
              [front, quote("q01.txt", fr("D-01", "2 400,00 €", "12/10/2026", "pare-chocs avant et capot", "2 000,00 €"))]),
        label("HOL-001", "covered", "automatic", "low", ["C-01", "C-05"], 1900, "In force, collision covered, TTC 2,400 minus 500."))
    add(claim("HOL-002", "HOL-POL-003", "2026-08-02", "collision", "Rear bumper hit while parked.", 1300,
              [rear, quote("q02.pdf", ["DEVIS", "Montant total TTC: 1 300 EUR", "Date du devis: 2026-08-03",
                                       "Zone: pare-chocs arriere"], "pdf")]),
        label("HOL-002", "covered", "automatic", "low", ["C-01", "C-05"], 1300, "Text PDF; zero deductible."))
    add(claim("HOL-003", "HOL-POL-001", "2026-09-14", "collision", "Left door scraped against a pillar.", 980,
              [left, quote("q03.pdf", fr("D-03", "980,00 EUR", "15/09/2026", "portiere avant gauche"), "scan")]),
        label("HOL-003", "covered", "automatic", "low", ["C-01", "C-05"], 480, "Scanned PDF read by OCR."))
    add(claim("HOL-004", "HOL-POL-001", "2026-10-30", "collision", "Low-speed frontal impact in traffic.", 3150,
              [front, quote("q04.txt", ["BODYSHOP ESTIMATE", "Damage area: front bumper and hood",
                                        "Amount due: €3,150.00", "Quote date: 2026-11-02"])]),
        label("HOL-004", "covered", "automatic", "low", ["C-01", "C-05"], 2650, "English labels and amount format."))
    add(claim("HOL-005", "HOL-POL-001", "2026-07-07", "collision", "Side impact at a junction.", 2100, [left]),
        label("HOL-005", "undetermined", "human_review", "unknown", ["C-03"], note="No repair document (C-03)."))
    add(claim("HOL-006", "HOL-POL-001", "2026-07-19", "collision", "Front wing dented by a reversing van.", 1450,
              [front, quote("q06.txt", ["DEVIS", "Somme a regler 1450", "Date du devis: 2026-07-20"])]),
        label("HOL-006", "undetermined", "human_review", "unknown", ["C-03"], note="Amount not identifiable (unlabelled)."))
    add(claim("HOL-007", "HOL-POL-001", "2026-05-20", "collision", "Front impact on a parking barrier.", 6800,
              [front, quote("q07.txt", fr("D-07", "1 600,00 €", "21/05/2026", "pare-chocs avant"))]),
        label("HOL-007", "undetermined", "fraud_review", "high", ["C-01", "C-04"], note="Form 6,800 vs estimate 1,600 (C-04)."))
    add(claim("HOL-008", "HOL-POL-001", "2026-09-30", "collision", "Rear-end collision on the highway.", 2700,
              [rear, quote("q08.txt", fr("D-08", "2 700,00 €", "12/09/2026", "pare-chocs arriere"))]),
        label("HOL-008", "undetermined", "fraud_review", "high", ["C-01", "C-04"], note="Estimate dated before the incident."))
    add(claim("HOL-009", "HOL-POL-002", "2026-04-11", "collision", "Front collision with another car.", 1900,
              [front, quote("q09.txt", fr("D-09", "1 900,00 €", "12/04/2026", "avant"))]),
        label("HOL-009", "not_covered", "automatic", "low", ["C-01"], note="Policy has no collision_damage."))
    add(claim("HOL-010", "HOL-POL-004", "2026-03-03", "collision", "Front bumper hit in a car park.", 1200,
              [front, quote("q10.txt", fr("D-10", "1 200,00 €", "04/03/2026", "pare-chocs avant"))]),
        label("HOL-010", "not_covered", "automatic", "low", ["C-01"], note="Policy expired 2025-12-31."))
    add(claim("HOL-011", "HOL-POL-001", "2026-06-06", "mechanical_failure", "Panne de boite de vitesses, sans aucune collision.", 2500,
              [quote("q11.txt", fr("D-11", "2 500,00 €", "07/06/2026", "boite de vitesses"))]),
        label("HOL-011", "not_covered", "automatic", "low", ["C-02"], note="French wording of a mechanical failure (C-02)."))
    add(claim("HOL-012", "HOL-POL-001", "2026-06-20", "mechanical_failure", "Engine overheating, no collision occurred.", 1800,
              [quote("q12.txt", fr("D-12", "1 800,00 €", "21/06/2026", "moteur"))]),
        label("HOL-012", "not_covered", "automatic", "low", ["C-02"], note="Mechanical failure without collision (C-02)."))
    add(claim("HOL-013", "HOL-POL-001", "2026-08-08", "collision", "Rear impact while waiting at a red light.", 2200,
              [front, quote("q13.txt", fr("D-13", "2 200,00 €", "09/08/2026", "pare-chocs avant"))]),
        label("HOL-013", "undetermined", "fraud_review", "high", ["C-01", "C-04"], note="Rear declared, front estimate and photo."))
    add(claim("HOL-014", "HOL-POL-001", "2026-08-15", "collision", "Rear bumper hit by a scooter.", 1700,
              [front, quote("q14.txt", fr("D-14", "1 700,00 €", "16/08/2026", "pare-chocs arriere"))]),
        label("HOL-014", "undetermined", "fraud_review", "high", ["C-01", "C-04"], note="Photo shows front damage only."))
    add(claim("HOL-015", "HOL-POL-001", "2026-09-01", "collision", "Front bumper dented in a car park.", 1100,
              [intact, quote("q15.txt", fr("D-15", "1 100,00 €", "02/09/2026", "pare-chocs avant"))]),
        label("HOL-015", "undetermined", "human_review", "low", ["C-03"], note="Photo shows no damage (C-03)."))
    add(claim("HOL-016", "HOL-POL-001", "2026-09-05", "collision", "Front collision with a bollard.", 1300,
              ["../files/photo-not-supplied.jpg", quote("q16.txt", fr("D-16", "1 300,00 €", "06/09/2026", "avant"))]),
        label("HOL-016", "undetermined", "human_review", "low", ["C-03"], note="Listed photo file is missing."))
    add(claim("HOL-017", "HOL-POL-002", "2026-02-14", "theft", "Vehicle stolen overnight from the street.", 14000, []),
        label("HOL-017", "undetermined", "human_review", "unknown", ["C-03"], note="No theft clause in the contract."))
    add(claim("HOL-018", "HOL-POL-003", "2026-07-01", "glass", "Windscreen cracked by a stone.", 450,
              [quote("q18.txt", fr("D-18", "450,00 €", "02/07/2026", "pare-brise"))]),
        label("HOL-018", "undetermined", "human_review", "unknown", ["C-03"], note="No glass clause in the contract."))
    add(claim("HOL-019", "HOL-POL-001", "2026-10-02", "collision", "Light scrape on the front bumper.", 350,
              [front, quote("q19.txt", fr("D-19", "350,00 €", "03/10/2026", "pare-chocs avant"))]),
        label("HOL-019", "covered", "automatic", "low", ["C-01", "C-05"], 0, "Deductible exceeds repair: €0."))
    add(claim("HOL-020", "HOL-POL-999", "2026-10-12", "collision", "Front collision at low speed.", 1600,
              [front, quote("q20.txt", fr("D-20", "1 600,00 €", "13/10/2026", "avant"))]),
        label("HOL-020", "undetermined", "human_review", "low", ["C-01"], note="Unknown policy, cannot verify."))
    add(claim("HOL-021", "HOL-POL-003", "2026-05-15", "collision", "Rear collision in slow traffic.", 1900,
              [rear, quote("q21.txt", fr("D-21", "1 900,00 €", "16/05/2026", "arriere"))]),
        label("HOL-021", "not_covered", "automatic", "low", ["C-01"], note="Incident before policy start 2026-06-01."))
    add(claim("HOL-022", "HOL-POL-001", "2026-11-03", "collision", "Front impact against a wall.", 2000,
              [front, quote("q22a.txt", fr("D-22A", "2 000,00 €", "04/11/2026", "avant")),
               quote("q22b.txt", fr("D-22B", "2 600,00 €", "05/11/2026", "avant"))]),
        label("HOL-022", "undetermined", "human_review", "unknown", ["C-03"], note="Two competing estimates."))
    add(claim("HOL-023", "HOL-POL-001", "2026-11-10", "collision", "Front bumper and grille hit at a stop sign.", 1500,
              [front, quote("q23.txt", fr("D-23", "1 650,00 €", "11/11/2026", "pare-chocs avant et calandre"))]),
        label("HOL-023", "covered", "automatic", "low", ["C-01", "C-05"], 1150, "Small form/estimate gap is not material."))
    add(claim("HOL-024", "HOL-POL-001", "2026-11-20", "collision", "Gearbox failure, no collision involved.", 2300,
              [quote("q24.txt", fr("D-24", "2 300,00 €", "21/11/2026", "boite de vitesses"))]),
        label("HOL-024", "undetermined", "human_review", "unknown", ["C-01"], note="Type says collision, description denies it."))

    PACK.mkdir(exist_ok=True)
    (PACK / "claims.json").write_text(json.dumps(claims, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (PACK / "policies.json").write_text(json.dumps(POLICIES, indent=2) + "\n", encoding="utf-8")
    (PACK / "expected-results.json").write_text(json.dumps(labels, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(len(claims), "claims written")


if __name__ == "__main__":
    main()
