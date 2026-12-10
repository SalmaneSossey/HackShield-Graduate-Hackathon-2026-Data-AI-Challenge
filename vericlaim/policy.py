"""Index the supplied policy and retrieve clauses from evidence at decision time."""

import re

from .evidence import VeriClaimError, evidence

CONTRACT = "synthetic-dataset/contracts/auto-policy-synthetic.md"
HEADING = re.compile(r"^## Clause (C-\d+) - (.+)$", re.MULTILINE)


def index_contract(data_root):
    try:
        text = (data_root / CONTRACT).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise VeriClaimError(f"Cannot read policy contract {CONTRACT}: {exc}") from exc
    headings = list(HEADING.finditer(text))
    if not headings:
        raise VeriClaimError(f"No clause headings found in {CONTRACT}")
    clauses = []
    for index, heading in enumerate(headings):
        clause_id, title = heading.groups()
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        body = text[heading.end():end]
        first_line = text.count("\n", 0, heading.start()) + 1
        last_line = first_line + body.rstrip().count("\n")
        clauses.append(evidence(
            f"ev-contract-{clause_id.lower()}", "contract",
            f"{CONTRACT}#L{first_line}-L{last_line}", body.strip(),
            clause_id=clause_id, title=title,
        ))
    return clauses


def clause_index(store):
    return {
        item["attributes"]["clause_id"]: item
        for item in store["evidences"]
        if item["source_type"] == "contract" and "clause_id" in item.get("attributes", {})
    }


# The rules were written for these complete clause bodies. The audit requires
# a rule review for changes to the wording, including additional sentences.
SUPPORTED_WORDING = {
    "C-01": ("collision damage is covered when the incident occurs between the policy effective dates "
             "and the reported damage is consistent with the declared event."),
    "C-02": "mechanical failure without an insured collision is excluded from collision_damage coverage.",
    "C-03": ("the claimant must provide a description of the incident and reasonable evidence of the damage. "
             "missing evidence does not prove fraud; it requires human review."),
    "C-04": ("material contradictions between the declared date, the damage description, the repair estimate "
             "and available history require a fraud review. a fraud signal is not, by itself, proof of fraud."),
    "C-05": ("when a covered claim is accepted, the deductible stated in the policy is subtracted from the "
             "eligible repair amount."),
}
INLINE_CODE = re.compile(r"`([^`\n]+)`")
INLINE_EMPHASIS = re.compile(r"(?<!\w)(\*{1,3}|_{1,3})(?=\S)(.+?)(?<=\S)\1(?!\w)")


def _normalize_wording(text):
    text = " ".join(text.casefold().split())
    text = INLINE_CODE.sub(r"\1", text)
    return INLINE_EMPHASIS.sub(r"\2", text)


def supports_clause(clause_id, clauses):
    clause = clauses.get(clause_id)
    if not clause or not clause.get("source_ref"):
        return False
    return _normalize_wording(clause["claim"]) == SUPPORTED_WORDING.get(clause_id)
