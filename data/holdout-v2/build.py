"""Second sealed holdout: 16 claims written after the v1 fixes, code frozen at commit cebed91.

Labels were written from the contract and the documented routing policy before the first run.
Spoken statements are synthesised in French with Piper (fr_FR-siwis-medium) when available.
Run from the repository root:  python data/holdout-v2/build.py [PIPER_VOICE.onnx]
"""
import json
import subprocess
import sys
from pathlib import Path

from vericlaim.synth import scanned_pdf, text_pdf

ROOT = Path(__file__).resolve().parent
FILES = ROOT / "files"
PACK = ROOT / "synthetic-dataset"
POLICIES = [
    {"policy_id": "HV2-POL-A", "coverage": ["collision_damage"], "effective_from": "2026-01-01", "effective_to": "2026-12-31", "deductible_eur": 250},
    {"policy_id": "HV2-POL-B", "coverage": ["collision_damage", "glass"], "effective_from": "2026-03-01", "effective_to": "2027-02-28", "deductible_eur": 600},
    {"policy_id": "HV2-POL-C", "coverage": ["theft"], "effective_from": "2026-01-01", "effective_to": "2026-12-31", "deductible_eur": 0},
]
SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="600" viewBox="0 0 1000 600">
  <title>{title}</title><desc>{desc}</desc>
  <rect width="1000" height="600" fill="#eef1f4"/><rect x="150" y="250" width="700" height="180" rx="50" fill="#d8dee6" stroke="#2b3542" stroke-width="8"/>
  {mark}<text x="40" y="60" font-family="sans-serif" font-size="32">{title}</text></svg>"""
PHOTOS = {
    "front-dent.svg": ("Vue avant", "Pare-chocs avant enfoncé et capot cabossé.", 160),
    "rear-right-scratch.svg": ("Rear three-quarter view", "Scratched rear right wing, paint scraped off.", 700),
    "rear-smashed.svg": ("Rear view", "Rear bumper smashed and tailgate deformed.", 720),
    "intact.svg": ("Front view", "No visible damage, the car is intact.", None),
    "front-windscreen.svg": ("Vue de face", "Capot tordu et pare-brise fissuré.", 300),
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


def speech(name, text, voice):
    path = FILES / name
    if voice:
        subprocess.run([str(Path(sys.executable).with_name("piper")), "-m", voice, "-f", str(path)], input=text.encode(), check=True,
                       capture_output=True)
    return f"../files/{name}"


def claim(cid, policy, date, kind, description, amount, attachments):
    return {"claim_id": cid, "policy_id": policy, "incident": {"date": date, "type": kind, "description": description},
            "estimated_amount_eur": amount, "attachments": attachments, "reported_by": "policyholder"}


def label(cid, decision, route, risk, clauses, eligible=None, note=""):
    row = {"claim_id": cid, "coverage_decision": decision, "route": route, "fraud_risk": risk,
           "required_citations": clauses, "rationale": note}
    if eligible is not None:
        row["eligible_amount_eur"] = eligible
    return row


def main():
    voice = sys.argv[1] if len(sys.argv) > 1 else None
    FILES.mkdir(exist_ok=True)
    mark = '<rect x="{x}" y="270" width="150" height="100" fill="#c83c3c" opacity="0.8"/>'
    for name, (title, desc, x) in PHOTOS.items():
        (FILES / name).write_text(SVG.format(title=title, desc=desc, mark=mark.format(x=x) if x else ""), encoding="utf-8")
    front, rear_right, rear_smashed, intact, windscreen = (f"../files/{n}" for n in PHOTOS)
    rows = []

    def add(c, l):
        rows.append((c, l))

    add(claim("HV2-01", "HV2-POL-A", "2026-05-12", "collision", "Choc à l'avant contre un poteau en manœuvrant.", 1780,
              [front, quote("v01.txt", ["DEVIS N 5521", "Zone: pare-chocs avant, capot", "Total HT: 1 483,33 €", "Total TTC: 1 780,00 €", "Date du devis: 13/05/2026"])]),
        label("HV2-01", "covered", "automatic", "low", ["C-01", "C-05"], 1530, "French wording, TTC 1,780 minus 250."))
    add(claim("HV2-02", "HV2-POL-A", "2026-08-04", "collision", "Scraped the right rear wing on a gate.", 2050,
              [rear_right, quote("v02.txt", ["ESTIMATE", "Damage area: rear right wing", "Total incl. VAT: €2,050.00", "Date: 05.08.2026"])]),
        label("HV2-02", "covered", "automatic", "low", ["C-01", "C-05"], 1800, "dd.mm.yyyy date, incl. VAT label."))
    add(claim("HV2-03", "HV2-POL-B", "2026-04-04", "collision", "Collision frontale avec un camion de livraison.", 3400,
              [windscreen, quote("v03.pdf", ["CARROSSERIE DU SUD", "Zone: capot et pare-brise", "Net a payer: 3 400,00 EUR", "Date du devis: 06/04/2026"], "scan")]),
        label("HV2-03", "covered", "automatic", "low", ["C-01", "C-05"], 2800, "Scanned quote, 'Net a payer'."))
    add(claim("HV2-04", "HV2-POL-A", "2026-06-18", "mechanical_failure", "Le moteur a cassé sur l'autoroute, pas eu d'accident.", 2900,
              [quote("v04.txt", ["DEVIS", "Zone: moteur", "Total TTC: 2 900,00 €", "Date du devis: 19/06/2026"])]),
        label("HV2-04", "not_covered", "automatic", "low", ["C-02"], note="Mechanical failure, French wording (C-02)."))
    add(claim("HV2-05", "HV2-POL-A", "2026-06-25", "collision", "Panne électrique, aucune collision.", 900,
              [quote("v05.txt", ["DEVIS", "Total TTC: 900,00 €", "Date du devis: 26/06/2026"])]),
        label("HV2-05", "undetermined", "human_review", "unknown", ["C-01"], note="Type collision, description denies it."))
    add(claim("HV2-06", "HV2-POL-B", "2026-02-10", "collision", "Front bumper hit at a junction.", 1500,
              [front, quote("v06.txt", ["DEVIS", "Zone: pare-chocs avant", "Total TTC: 1 500,00 €", "Date du devis: 11/02/2026"])]),
        label("HV2-06", "not_covered", "automatic", "low", ["C-01"], note="Before policy start 2026-03-01."))
    add(claim("HV2-07", "HV2-POL-C", "2026-07-07", "collision", "Front collision in a car park.", 1300,
              [front, quote("v07.txt", ["DEVIS", "Zone: avant", "Total TTC: 1 300,00 €", "Date du devis: 08/07/2026"])]),
        label("HV2-07", "not_covered", "automatic", "low", ["C-01"], note="Theft-only policy."))
    add(claim("HV2-08", "HV2-POL-A", "2026-09-09", "collision", "Front impact at low speed.", 4100,
              [front, quote("v08.txt", ["DEVIS", "Zone: pare-chocs avant", "Total TTC: 1 200,00 €", "Date du devis: 10/09/2026"])]),
        label("HV2-08", "undetermined", "fraud_review", "high", ["C-01", "C-04"], note="Form 4,100 vs estimate 1,200."))
    add(claim("HV2-09", "HV2-POL-A", "2026-10-20", "collision", "Front collision with a cyclist's trailer.", 1600,
              [front, quote("v09.txt", ["DEVIS", "Zone: avant", "Total TTC: 1 600,00 €", "Date du devis: 02/10/2026"])]),
        label("HV2-09", "undetermined", "fraud_review", "high", ["C-01", "C-04"], note="Estimate predates the incident."))
    add(claim("HV2-10", "HV2-POL-A", "2026-10-25", "collision", "Front bumper hit by a reversing car.", 1900,
              [rear_smashed, quote("v10.txt", ["DEVIS", "Zone: pare-chocs avant", "Total TTC: 1 900,00 €", "Date du devis: 26/10/2026"])]),
        label("HV2-10", "undetermined", "fraud_review", "high", ["C-01", "C-04"], note="Photo shows rear damage only."))
    add(claim("HV2-11", "HV2-POL-A", "2026-11-02", "collision", "Dent on the front bumper after a parking knock.", 700,
              [intact, quote("v11.txt", ["DEVIS", "Zone: pare-chocs avant", "Total TTC: 700,00 €", "Date du devis: 03/11/2026"])]),
        label("HV2-11", "undetermined", "human_review", "low", ["C-03"], note="Photo shows no damage."))
    add(claim("HV2-12", "HV2-POL-A", "2026-11-05", "collision", "Side collision at a roundabout.", 2200, []),
        label("HV2-12", "undetermined", "human_review", "unknown", ["C-03"], note="No evidence attached."))
    add(claim("HV2-13", "HV2-POL-A", "2026-09-12", "collision", "Rear-end collision at a red light.", 2300,
              [rear_smashed, quote("v13.txt", ["DEVIS", "Zone: pare-chocs arriere et hayon", "Total TTC: 2 300,00 €", "Date du devis: 14/09/2026"]),
               speech("v13.wav", "Bonjour. Au feu rouge, une voiture a percuté l'arrière de mon véhicule. Le pare-chocs arrière est enfoncé.", voice)]),
        label("HV2-13", "covered", "automatic", "low", ["C-01", "C-05"], 2050, "Spoken French statement agrees."))
    add(claim("HV2-14", "HV2-POL-A", "2026-09-20", "collision", "Front collision with a wall.", 1400,
              [front, quote("v14.txt", ["DEVIS", "Zone: pare-chocs avant", "Total TTC: 1 400,00 €", "Date du devis: 21/09/2026"]),
               speech("v14.wav", "En fait, il n'y a eu aucune collision. La voiture est tombée en panne et le moteur a lâché.", voice)]),
        label("HV2-14", "undetermined", "human_review", "medium", ["C-04"], note="Spoken statement denies the collision."))
    add(claim("HV2-15", "HV2-POL-A", "2026-10-01", "collision", "Front collision in traffic.", 1500,
              [front, quote("v15.txt", ["DEVIS", "Zone: avant", "Total TTC: 1 500,00 €", "Total TTC: 1 950,00 €", "Date du devis: 02/10/2026"])]),
        label("HV2-15", "undetermined", "human_review", "unknown", ["C-03"], note="Two different TTC totals."))
    add(claim("HV2-16", "HV2-POL-B", "2026-08-30", "glass", "Pare-brise fissuré par un gravillon.", 520,
              [windscreen, quote("v16.txt", ["DEVIS", "Zone: pare-brise", "Total TTC: 520,00 €", "Date du devis: 31/08/2026"])]),
        label("HV2-16", "undetermined", "human_review", "unknown", ["C-03"], note="No glass clause in the contract."))

    PACK.mkdir(exist_ok=True)
    (PACK / "claims.json").write_text(json.dumps([c for c, _ in rows], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (PACK / "policies.json").write_text(json.dumps(POLICIES, indent=2) + "\n", encoding="utf-8")
    (PACK / "expected-results.json").write_text(json.dumps([l for _, l in rows], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(len(rows), "claims written")


if __name__ == "__main__":
    main()
