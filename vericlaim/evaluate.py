"""Run the public development cases and isolated perturbations, then save metrics."""

import json
import math
import platform
import shlex
import subprocess
from collections import Counter
from statistics import mean
from time import perf_counter_ns, process_time_ns

from .decision import FRAUD_THRESHOLD, audit_decision, decide
from .evidence import DATA_ROOT, ROOT, VeriClaimError, read_json
from .ingest import ingest
from .documents import ocr_available
from .verification import CHECKS, run_check
from .vision import model_available, model_path

DETECTOR_METRICS = ROOT / "results" / "vehide-detector-metrics.json"

ORACLE = "synthetic-dataset/expected-results.json"
EXTRACTION_FIELDS = {
    "incident_type": ("ev-form-incident-type", "incident_type"),
    "incident_date": ("ev-form-incident-date", "incident_date"),
    "form_amount_eur": ("ev-form-estimate-amount", "amount_eur"),
    "repair_amount_eur": ("ev-pdf-estimate-amount", "amount_eur"),
    "repair_date": ("ev-pdf-estimate-date", "estimate_date"),
    "document_status": ("ev-pdf-estimate-document", "status"),
}
# Manual extraction labels from the original files, kept in evaluation only.
EXTRACTION_ORACLE = {
    "CLM-SYN-001": ("collision", "2026-11-17", 1850, 1850, "2026-11-18", "ok"),
    "CLM-SYN-002": ("collision", "2026-11-20", 4200, None, None, "missing"),
    "CLM-SYN-003": ("collision", "2026-11-25", 9800, 1850, "2026-11-18", "ok"),
    "CLM-SYN-004": ("mechanical_failure", "2026-11-28", 3100, 1850, "2026-11-18", "ok"),
}


def _ratio(numerator, denominator):
    return {"numerator": numerator, "denominator": denominator,
            "rate": numerator / denominator if denominator else None}


def _provenance():
    try:
        base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, stderr=subprocess.DEVNULL, text=True).strip()
        status = subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, stderr=subprocess.DEVNULL, text=True)
    except (OSError, subprocess.CalledProcessError):
        return {"base_git_commit": None, "working_tree_dirty": None}
    return {"base_git_commit": base, "working_tree_dirty": bool(status.strip())}


def _extraction_checks(claim_id, store):
    expected = EXTRACTION_ORACLE.get(claim_id)
    if expected is None:
        return []
    facts = {item["evidence_id"]: item for item in store["evidences"]}
    checks = []
    for (field, (key, attribute)), label in zip(EXTRACTION_FIELDS.items(), expected):
        observed = facts.get(key, {}).get("attributes", {}).get(attribute)
        checks.append({"field": field, "expected": label, "observed": observed, "passed": label == observed})
    return checks


def _run_case(label, data_root):
    claim_id = label["claim_id"]
    record = {"claim_id": claim_id, "expected": label, "passed": False, "error": None,
              "observed": None, "citation_audit": None, "extraction_checks": []}
    decision = None
    stage = "ingestion"
    start_wall, start_cpu = perf_counter_ns(), process_time_ns()
    try:
        store = ingest(claim_id, data_root)
        stage = "decision"
        decision = decide(store)
        record["_store"] = store
    except VeriClaimError as exc:
        record["error"] = {"stage": stage, "code": exc.code, "message": str(exc)}
    record["wall_ms"] = (perf_counter_ns() - start_wall) / 1_000_000
    record["cpu_ms"] = (process_time_ns() - start_cpu) / 1_000_000
    if decision is not None:
        record["observed"] = {key: value for key, value in decision.items() if key not in {"sources", "findings"}}
        record["citation_audit"] = audit_decision(store, decision)
        record["extraction_checks"] = _extraction_checks(claim_id, store)
        record["passed"] = (
            decision["decision"] == label["coverage_decision"]
            and decision["route"] == label["route"]
            and decision["fraud_risk"] == label["fraud_risk"]
            and set(label["required_citations"]).issubset(decision["clause_ids"])
            and (claim_id != "CLM-SYN-001" or decision["eligible_amount_eur"] == 1550)
            and ("eligible_amount_eur" not in label or decision["eligible_amount_eur"] == label["eligible_amount_eur"])
            and not record["citation_audit"]["issues"]
            and all(check["passed"] for check in record["extraction_checks"])
        )
    return record, decision


def _retrieval_recall(runs):
    """Share of the oracle's required clauses that BM25 retrieval ranks in the top 3."""
    from .outputs import retrieve_clauses
    hits = total = 0
    for case, store in runs:
        if store is None:
            continue
        top = {row["clause_id"] for row in retrieve_clauses(store) if row["top_k"]}
        for clause in case["expected"]["required_citations"]:
            total += 1
            hits += clause in top
    return _ratio(hits, total)


def _fraud_metrics(cases):
    predicted_actual = Counter(
        ((case["observed"] or {}).get("route") == "fraud_review", case["expected"]["route"] == "fraud_review")
        for case in cases
    )
    tp, fp, fn, tn = (predicted_actual[key] for key in [(True, True), (True, False), (False, True), (False, False)])
    return {
        "label": "fraud_review route", "threshold": FRAUD_THRESHOLD,
        "confusion_matrix": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
        "precision": _ratio(tp, tp + fp), "recall": _ratio(tp, tp + fn),
        "f1": _ratio(2 * tp, 2 * tp + fp + fn),
        "false_positive_claims": [case["claim_id"] for case in cases if (case["observed"] or {}).get("route") == "fraud_review"
                                  and case["expected"]["route"] != "fraud_review"],
        "false_negative_claims": [case["claim_id"] for case in cases if (case["observed"] or {}).get("route") != "fraud_review"
                                  and case["expected"]["route"] == "fraud_review"],
    }


def _summary(cases):
    observed = [case["observed"] or {} for case in cases]
    routes = Counter(row.get("route") for row in observed)
    audits = [case["citation_audit"] for case in cases if case["citation_audit"] is not None]
    automatic = routes["automatic"]
    review = routes["human_review"] + routes["fraud_review"]
    route_counts = {key: routes[key] for key in ("automatic", "human_review", "fraud_review")}
    correct_routes = Counter(row.get("route") for case, row in zip(cases, observed)
                             if row.get("route") == case["expected"]["route"])
    automated_errors = sum(row.get("route") == "automatic"
                           and (case["expected"]["route"] != "automatic" or row.get("decision") != case["expected"]["coverage_decision"])
                           for case, row in zip(cases, observed))
    correct_reviews = sum(row.get("needs_human_review", False) and case["expected"]["route"] != "automatic"
                          for case, row in zip(cases, observed))
    fields = [check for case in cases for check in case["extraction_checks"]]
    walls = sorted(case["wall_ms"] for case in cases)
    return {
        "decision_accuracy": _ratio(sum(row.get("decision") == case["expected"]["coverage_decision"]
                                        for case, row in zip(cases, observed)), len(cases)),
        "routing_accuracy": _ratio(sum(correct_routes.values()), len(cases)),
        "route_counts": route_counts,
        "route_precision": {key: _ratio(correct_routes[key], count) for key, count in route_counts.items()},
        "automatic_rate": _ratio(automatic, len(cases)),
        "automatic_error_rate": _ratio(automated_errors, automatic),
        "review_rate": _ratio(review, len(cases)),
        "combined_review_precision": _ratio(correct_reviews, review),
        "citation_resolution": _ratio(sum(row["citations_resolved"] for row in audits), sum(row["citations_total"] for row in audits)),
        "finding_support": _ratio(sum(row["findings_supported"] for row in audits), sum(row["findings_total"] for row in audits)),
        "decisions_with_invalid_citations": _ratio(sum(bool(row["issues"]) for row in audits), len(audits)),
        "extraction_exact_match": _ratio(sum(check["passed"] for check in fields), len(fields)),
        "stage_failures": {stage: _ratio(sum((case["error"] or {}).get("stage") == stage for case in cases),
                                         len(cases) if stage == "ingestion" else sum((case["error"] or {}).get("stage") != "ingestion" for case in cases))
                           for stage in ("ingestion", "decision")},
        "schema_failures": sum((case["error"] or {}).get("code") == "schema_failure" for case in cases),
        "regenerated_outputs": 0,
        "fraud_review_classification": _fraud_metrics(cases),
        "latency": {
            "mean_wall_ms": mean(walls) if walls else None,
            "p95_wall_ms_nearest_rank": walls[math.ceil(0.95 * len(walls)) - 1] if walls else None,
            "mean_process_cpu_ms": mean(case["cpu_ms"] for case in cases) if cases else None,
            "scope": "In-process ingestion, policy loading, decision and validation. Excludes process startup, perturbations and report writing.",
        },
        "estimated_api_cost_eur_per_claim": 0,
    }


def _multimodal():
    detector = read_json(DETECTOR_METRICS) if DETECTOR_METRICS.is_file() else None
    return {
        "damage_model": {"path": str(model_path().relative_to(ROOT)) if model_path().is_relative_to(ROOT) else str(model_path()),
                         "available": model_available()},
        "ocr_available": ocr_available(),
        "detector_validation": None if detector is None else {
            "dataset": "VehiDE official validation split (not used for training)",
            "images": detector.get("val_images"),
            **{key: detector.get(key) for key in ("model", "mAP50", "mAP50_95", "precision", "recall", "per_class_mAP50")},
            "gpu_inference_ms_per_image": detector.get("speed_ms_per_image", {}).get("inference"),
        },
        "degradation": "A missing, unreadable or unanalysable photo or document, a missing model or a missing OCR engine "
                       "produces a non-ok evidence status; the claim is routed to human review, never decided on it.",
    }


def _write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def evaluate(data_root, out, holdout=False):
    labels = read_json(data_root / ORACLE)
    if not labels:
        raise VeriClaimError("The evaluation oracle must contain labeled claims")
    runs = [_run_case(label, data_root) for label in labels]
    stores = [(case, case.pop("_store", None)) for case, _ in runs]
    cases = [case for case, _ in runs]
    perturbations = []
    for check_id in ([] if holdout else CHECKS):
        try:
            perturbations.append(run_check(check_id, data_root))
        except (VeriClaimError, OSError, AssertionError, KeyError, StopIteration) as exc:
            perturbations.append({"id": check_id, "passed": False, "error": str(exc)})
    command = [".venv/bin/python", "-m", "vericlaim", "evaluate", "--out", str(out)]
    if data_root.resolve() != DATA_ROOT:
        command.extend(["--data-root", str(data_root)])
    if holdout:
        command.append("--holdout")
    report = {
        "protocol": ("Sealed holdout: claims and labels written from the contract before the first run, code frozen, run once."
                     if holdout else
                     "Four public development fixtures compared with the supplied oracle, plus isolated behavior checks on copies of CLM-SYN-001."),
        "misclassified": [{"claim_id": case["claim_id"], "expected": case["expected"],
                           "observed": {key: (case["observed"] or {}).get(key) for key in
                                        ("decision", "route", "fraud_risk", "fraud_score", "clause_ids", "eligible_amount_eur")},
                           "error": case["error"]} for case in cases if not case["passed"]],
        "command": shlex.join(command),
        "oracle": ORACLE,
        "python_version": platform.python_version(),
        "provenance": _provenance(),
        "passed": all(row["passed"] for row in [*cases, *perturbations]),
        "metrics": {**_summary(cases), "clause_retrieval_top3_recall": _retrieval_recall(stores)},
        "cases": cases,
        "perturbations": perturbations,
        "multimodal": _multimodal(),
        "unavailable_metrics": ["Independent holdout accuracy", "Confirmed-fraud precision, recall and F1",
                                "Photo-level damage accuracy on real claims (the detector is measured on VehiDE only)"],
    }
    out.mkdir(parents=True, exist_ok=True)
    _write_json(out / "evaluation.json", report)
    example = next((decision for case, decision in runs if case["claim_id"] == "CLM-SYN-001"), None)
    if example:
        _write_json(out / "example-decision.json", example)
    return report
