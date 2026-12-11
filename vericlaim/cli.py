"""Command-line interface for the local baseline."""

import argparse
import json
import sys
from pathlib import Path

from .decision import CitationError, decide
from .evaluate import evaluate
from .evidence import DATA_ROOT, VeriClaimError, read_json
from .ingest import ingest


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m vericlaim")
    commands = parser.add_subparsers(dest="command", required=True)
    ingest_parser = commands.add_parser("ingest", help="emit the validated EvidenceStore")
    ingest_parser.add_argument("--claim-id", required=True)
    ingest_parser.add_argument("--data-root", type=Path, default=DATA_ROOT)
    run_parser = commands.add_parser("run", help="ingest and decide a claim")
    run_parser.add_argument("--claim-id", required=True)
    run_parser.add_argument("--data-root", type=Path, default=DATA_ROOT)
    decide_parser = commands.add_parser("decide", help="decide from a saved EvidenceStore")
    decide_parser.add_argument("--store", type=Path, required=True)
    evaluate_parser = commands.add_parser("evaluate", help="run the fixture evaluation and save JSON results")
    evaluate_parser.add_argument("--out", type=Path, required=True)
    evaluate_parser.add_argument("--data-root", type=Path, default=DATA_ROOT)
    evaluate_parser.add_argument("--holdout", action="store_true", help="labelled holdout pack: skip fixture perturbations")
    review_parser = commands.add_parser("review", help="write the reviewer screen (HTML) for every claim")
    review_parser.add_argument("--out", type=Path, required=True)
    review_parser.add_argument("--data-root", type=Path, default=DATA_ROOT)
    review_parser.add_argument("--claim-id", action="append", help="limit to these claims (repeatable)")
    args = parser.parse_args(argv)
    exit_status = 0
    try:
        if args.command == "review":
            from .review import build

            built = build(args.out, args.data_root.resolve(), args.claim_id)
            result = {"index": str(args.out / "index.html"),
                      "claims": {claim_id: decision["route"] if decision else "rejected" for claim_id, decision in built}}
        elif args.command == "decide":
            result = decide(read_json(args.store))
        elif args.command == "evaluate":
            report = evaluate(args.data_root, args.out, args.holdout)
            result = {"passed": report["passed"], "report": str(args.out / "evaluation.json"), **report["metrics"],
                      "misclassified": report["misclassified"]}
            exit_status = 0 if report["passed"] else 1
        else:
            store = ingest(args.claim_id, args.data_root)
            if args.command == "ingest":
                result = store
            else:
                from .outputs import build_outputs
                result = decide(store)
                result = {**result, "outputs": build_outputs(result, store)}
    except VeriClaimError as exc:
        error = {"error": exc.code, "message": str(exc)}
        if isinstance(exc, CitationError):
            error.update(route=exc.route, needs_human_review=True, audit=exc.audit)
        print(json.dumps(error), file=sys.stderr)
        return 1
    except OSError as exc:
        print(json.dumps({"error": "io_error", "message": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
    return exit_status
