"""Demo pack: realistic estimates (typed PDF and phone scan) and statements in English, Darija and French.

The statements in files/*.wav were synthesised with Piper voices (en_US-lessac, ar_JO-kareem reading
Darija text, fr_FR-siwis); the Darija accent is therefore approximate. Run from the repository root.
"""
import json
from pathlib import Path

from vericlaim.synth import estimate_pdf, estimate_scan

ROOT = Path(__file__).resolve().parent
FILES, PACK = ROOT / "files", ROOT / "synthetic-dataset"
GARAGE = {"name": "Garage Atlas Carrosserie", "address": "12 rue de la Liberte, Casablanca", "contact": "Tel 0522 00 00 00"}
REAR = [("Pare-chocs arriere", 1, "620,00 EUR"), ("Hayon - redressage", 1, "540,00 EUR"),
        ("Feu arriere gauche", 1, "185,00 EUR"), ("Peinture et main d'oeuvre", 1, "190,00 EUR")]
FRONT = [("Pare-chocs avant", 1, "580,00 EUR"), ("Capot - redressage", 1, "410,00 EUR"), ("Peinture", 1, "176,67 EUR")]
REAR_TOTALS = [("Zone", "pare-chocs arriere et hayon"), ("Total HT", "1 535,00 EUR"), ("TVA 20%", "307,00 EUR"),
               ("Montant total TTC", "1 842,00 EUR")]
FRONT_TOTALS = [("Zone", "pare-chocs avant et capot"), ("Total HT", "1 166,67 EUR"), ("TVA 20%", "233,33 EUR"),
                ("Montant total TTC", "1 400,00 EUR")]
POLICIES = [{"policy_id": "DEMO-POL-01", "coverage": ["collision_damage"], "effective_from": "2026-01-01",
             "effective_to": "2026-12-31", "deductible_eur": 250}]


def main():
    meta = lambda n, d: [f"Devis n DV-2026-{n}", f"Date du devis: {d}", "Vehicule: VC-01 (demo)"]
    (FILES / "estimate-typed.pdf").write_bytes(estimate_pdf(GARAGE, meta("0412", "18/11/2026"), REAR, REAR_TOTALS))
    estimate_scan(GARAGE, meta("0413", "18/11/2026"), REAR, REAR_TOTALS, FILES / "estimate-scan.pdf")
    (FILES / "estimate-front.pdf").write_bytes(estimate_pdf(GARAGE, meta("0420", "21/09/2026"), FRONT, FRONT_TOTALS))

    def claim(cid, date, description, amount, attachments):
        return {"claim_id": cid, "policy_id": "DEMO-POL-01", "incident": {"date": date, "type": "collision", "description": description},
                "estimated_amount_eur": amount, "attachments": [f"../files/{a}" for a in attachments], "reported_by": "policyholder"}

    claims = [
        claim("DEMO-EN-01", "2026-11-17", "Rear-end collision in a car park.", 1842, ["rear-smashed.svg", "estimate-typed.pdf", "en-rear.wav"]),
        claim("DEMO-ARY-01", "2026-11-17", "Choc arrière sur un parking.", 1842, ["rear-smashed.svg", "estimate-scan.pdf", "ary-rear.wav"]),
        claim("DEMO-ARY-02", "2026-09-20", "Front collision with a wall.", 1400, ["front-dent.svg", "estimate-front.pdf", "ary-deny.wav"]),
        claim("DEMO-FR-01", "2026-11-17", "Collision arrière à un feu rouge.", 1842, ["rear-smashed.svg", "estimate-scan.pdf", "fr-rear.wav"]),
    ]
    PACK.mkdir(exist_ok=True)
    (PACK / "claims.json").write_text(json.dumps(claims, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (PACK / "policies.json").write_text(json.dumps(POLICIES, indent=2) + "\n", encoding="utf-8")
    print(len(claims), "demo claims")


if __name__ == "__main__":
    main()
