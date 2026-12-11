"""Outputs built after the audited decision: clause retrieval, the draft letter and its optional
LLM rewrite. None of them changes the decision; they read the decision and the EvidenceStore only.

* Clause retrieval: BM25 over the contract clauses in the store, queried with the claim's own facts
  (incident type, description, evidence statuses). It shows which clauses a search would surface and
  is measured against the clauses the rules cite.
* Draft letter: a deterministic French letter from the decision, quoting the cited clauses.
* LLM rewrite (optional, VERICLAIM_LLM=1): a local Qwen2.5-1.5B-Instruct rewrites the letter in a
  warmer tone. A faithfulness check rejects any rewrite that drops or invents an amount, a date, a
  clause or the claim reference; the template letter is then kept.
"""

import math
import os
import re
from collections import Counter

from .zones import _plain

# ----------------------------------------------------------------------------- retrieval

STOP = set("the a an of and or is are be to in on for with by when from its it this that le la les de des du un une et ou en au aux sur par pour".split())
SYNONYMS = {
    "collision": "collision", "choc": "collision", "accident": "collision", "impact": "collision", "crash": "collision",
    "heurte": "collision", "percute": "collision", "accrochage": "collision", "hit": "collision",
    "panne": "mechanical failure", "moteur": "mechanical failure", "engine": "mechanical failure", "gearbox": "mechanical failure",
    "mechanical_failure": "mechanical failure", "boite": "mechanical failure", "breakdown": "mechanical failure",
    "missing": "missing evidence", "malformed": "missing evidence", "unreadable": "missing evidence", "ambiguous": "missing evidence",
    "model_unavailable": "missing evidence", "ocr_unavailable": "missing evidence", "low_quality": "missing evidence",
    "devis": "repair estimate", "estimate": "repair estimate", "montant": "amount", "franchise": "deductible",
}


def _tokens(text):
    words = re.findall(r"[a-z_]+", _plain(text or ""))
    out = []
    for word in words:
        out.extend(SYNONYMS.get(word, word).split())
    return [w for w in out if w not in STOP and len(w) > 2]


def retrieve_clauses(store, k=3):
    """Rank the store's contract clauses for this claim with BM25 (k1=1.5, b=0.75)."""
    clauses = [(item["attributes"]["clause_id"], item["claim"] + " " + item["attributes"].get("title", ""))
               for item in store["evidences"] if item["source_type"] == "contract" and "clause_id" in item.get("attributes", {})]
    facts = {item["evidence_id"]: item for item in store["evidences"]}
    query_parts = [facts.get("ev-form-incident-type", {}).get("attributes", {}).get("incident_type", ""),
                   facts.get("ev-form-incident-description", {}).get("attributes", {}).get("description", ""),
                   "repair estimate amount deductible"]
    query_parts += [item["attributes"].get("status", "") for item in store["evidences"]
                    if item["source_type"] != "contract" and item.get("attributes", {}).get("status", "ok") != "ok"]
    query = _tokens(" ".join(query_parts))
    docs = [Counter(_tokens(text)) for _, text in clauses]
    if not docs:
        return []
    avg = sum(sum(d.values()) for d in docs) / len(docs)
    df = Counter(term for d in docs for term in d)
    scores = []
    for (clause_id, _), doc in zip(clauses, docs):
        length = sum(doc.values())
        score = 0.0
        for term in query:
            if term in doc:
                idf = math.log(1 + (len(docs) - df[term] + 0.5) / (df[term] + 0.5))
                score += idf * doc[term] * 2.5 / (doc[term] + 1.5 * (0.25 + 0.75 * length / avg))
        scores.append({"clause_id": clause_id, "score": round(score, 3)})
    scores.sort(key=lambda row: -row["score"])
    for rank, row in enumerate(scores, 1):
        row["rank"] = rank
        row["top_k"] = rank <= k
    return scores


# ----------------------------------------------------------------------------- letter

def _eur(value):
    return f"{value:,}".replace(",", " ") + " €"


def draft_letter(decision, store):
    """A deterministic French letter to the policyholder, built from the audited decision."""
    claim_id = decision["claim_id"]
    clauses = decision["sources"]
    cite = lambda cid: f"clause {cid} (« {clauses[cid]['claim']} »)" if cid in clauses else f"clause {cid}"
    lines = ["Madame, Monsieur,", "", f"Nous avons examiné votre déclaration de sinistre (référence {claim_id})."]
    if decision["decision"] == "covered":
        calc = decision["calculation"]
        lines += [f"Votre sinistre est pris en charge au titre de la {cite('C-01')}.",
                  f"Le devis de réparation s'élève à {_eur(calc['repair_estimate_eur'])}. Conformément à la {cite('C-05')}, "
                  f"la franchise de {_eur(calc['deductible_eur'])} est déduite : le montant indemnisable est de "
                  f"{_eur(calc['eligible_amount_eur'])}."]
    elif decision["decision"] == "not_covered":
        main = [c for c in decision["clause_ids"] if c != "C-05"][0]
        lines += [f"Après analyse des pièces, ce sinistre n'est pas couvert par votre contrat, en application de la {cite(main)}.",
                  "Vous pouvez contester cette décision en nous adressant tout élément complémentaire."]
    elif decision["route"] == "fraud_review":
        lines += ["Certaines informations de votre dossier présentent des incohérences qui nécessitent une vérification "
                  f"complémentaire, conformément à la {cite('C-04')}. Cette vérification ne préjuge en rien de votre bonne foi.",
                  "Un gestionnaire reviendra vers vous rapidement."]
    else:
        missing = [item["claim"] for item in store["evidences"]
                   if item["source_type"] != "contract" and item.get("attributes", {}).get("status", "ok") != "ok"]
        lines += ["Votre dossier est transmis à un gestionnaire pour examen avant toute décision."]
        if missing:
            lines += ["Les éléments suivants sont manquants ou illisibles : " + " ; ".join(missing)]
        if "C-03" in decision["clause_ids"]:
            lines += [f"Conformément à la {cite('C-03')}, merci de nous transmettre les pièces justificatives correspondantes."]
    lines += ["", "Nous restons à votre disposition pour toute question.", "", "Le service Sinistres"]
    return "\n".join(lines)


# ----------------------------------------------------------------------------- optional local LLM

LLM_MODEL = os.environ.get("VERICLAIM_LLM_MODEL", "Qwen/Qwen2.5-1.5B-Instruct")
_llm = {}


def _required_facts(decision):
    facts = {decision["claim_id"], *decision["clause_ids"]}
    if decision["calculation"]:
        facts |= {_eur(v) for v in decision["calculation"].values()}
    return facts


def faithful(text, decision, template):
    """The rewrite must keep every reference, amount and clause of the template and add none."""
    numbers = lambda t: set(re.findall(r"\d[\d  ]*\d(?:,\d+)?\s*€|\b\d{4}-\d{2}-\d{2}\b|\bC-0\d\b", t))
    if any(fact not in text for fact in _required_facts(decision)):
        return False
    if any(quote not in text for quote in re.findall(r"« (.+?) »", template)):   # clause wording must stay verbatim
        return False
    return numbers(text) <= numbers(template)


def llm_letter(decision, template):
    """Rewrite the template with a local LLM; returns (text, model) or (template, None) if unfaithful/unavailable."""
    if os.environ.get("VERICLAIM_LLM") != "1":
        return template, None
    try:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
    except ImportError:
        return template, None
    try:
        if LLM_MODEL not in _llm:
            tokenizer = AutoTokenizer.from_pretrained(LLM_MODEL)
            model = AutoModelForCausalLM.from_pretrained(LLM_MODEL, dtype=torch.float32).eval()
            _llm[LLM_MODEL] = (tokenizer, model)
        tokenizer, model = _llm[LLM_MODEL]
        messages = [
            {"role": "system", "content": "Tu es un gestionnaire de sinistres. Réécris la lettre en français, plus chaleureuse et claire, "
                                          "en gardant exactement la même décision, les mêmes montants, la même référence, les mêmes "
                                          "numéros de clauses et le texte des clauses entre « » mot pour mot, sans le traduire. N'ajoute aucun fait, aucun montant, aucune date. Réponds uniquement par la lettre."},
            {"role": "user", "content": template},
        ]
        encoded = tokenizer.apply_chat_template(messages, add_generation_prompt=True, return_tensors="pt", return_dict=True)
        with torch.inference_mode():
            out = model.generate(**encoded, max_new_tokens=400, do_sample=False)
        text = tokenizer.decode(out[0][encoded["input_ids"].shape[1]:], skip_special_tokens=True).strip()
    except Exception:  # noqa: BLE001 - any LLM failure keeps the checked template letter
        return template, None
    return (text, LLM_MODEL) if faithful(text, decision, template) else (template, None)


def build_outputs(decision, store):
    """Everything after the decision: retrieval, template letter, optional LLM letter."""
    template = draft_letter(decision, store)
    text, model = llm_letter(decision, template)
    return {
        "clause_retrieval": retrieve_clauses(store),
        "letter": {"text": text, "template": template, "writer": model or "template",
                   "llm_rejected": os.environ.get("VERICLAIM_LLM") == "1" and model is None},
    }
