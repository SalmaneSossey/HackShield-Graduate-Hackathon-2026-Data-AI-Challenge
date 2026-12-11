"""Measure the audio reader per language, end to end: language-ID accuracy, WER, CER and latency.

The language is never given to the reader: it is detected, and the detected language picks the
transcription model, so a wrong detection counts against the WER as it would in production.

Input is a manifest {language: [{"file": path, "text": reference}, ...]} built from public test
splits (see README). The clips are not redistributed; only the metrics are saved.

    python -m vericlaim.audio_eval MANIFEST.json --out results/audio-metrics.json
"""

import argparse
import json
import re
import unicodedata
from pathlib import Path
from time import perf_counter

from .audio import LANGUAGES, AudioError, decode, route_and_transcribe

EXPECTED = {"french": {"fra"}, "english": {"eng"}, "darija": {"ara", "ary", "mey"}, "amazigh": {"shi", "tzm", "rif", "kab"}}


def normalize(text):
    text = unicodedata.normalize("NFKC", text.casefold())
    text = re.sub(r"[ً-ْـ]", "", text)            # Arabic diacritics and tatweel
    text = re.sub(r"[^\w\s']", " ", text)
    return " ".join(text.split())


def edit_distance(reference, hypothesis):
    previous = list(range(len(hypothesis) + 1))
    for i, ref in enumerate(reference, 1):
        current = [i]
        for j, hyp in enumerate(hypothesis, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ref != hyp)))
        previous = current
    return previous[-1]


def evaluate(manifest, limit=None, base=Path(".")):
    report = {}
    for language, items in manifest.items():
        items = items[:limit] if limit else items
        lid_correct, word_errors, words, char_errors, chars, latencies, samples = 0, 0, 0, 0, 0, [], []
        models, confusions = set(), {}
        rejected = 0
        for item in items:
            try:
                audio = decode(base / item["file"])
            except AudioError:
                rejected += 1          # counted as a full error: every reference word is missed
                words += len(normalize(item["text"]).split())
                word_errors += len(normalize(item["text"]).split())
                continue
            start = perf_counter()
            code, confidence, hypothesis, model, _ = route_and_transcribe(audio)
            lid_correct += code in EXPECTED[language]
            confusions[code] = confusions.get(code, 0) + 1
            # End to end, as in production: the language is never given, the detected one picks the model.
            models.add(model)
            latencies.append(perf_counter() - start)
            reference, predicted = normalize(item["text"]), normalize(hypothesis)
            word_errors += edit_distance(reference.split(), predicted.split())
            words += len(reference.split())
            char_errors += edit_distance(reference.replace(" ", ""), predicted.replace(" ", ""))
            chars += len(reference.replace(" ", ""))
            if len(samples) < 3:
                samples.append({"reference": item["text"], "hypothesis": hypothesis, "detected": code,
                                "lid_confidence": round(confidence, 3)})
        latencies.sort()
        report[language] = {
            "clips": len(items), "asr_models_used": sorted(models), "detected_languages": confusions,
            "rejected_clips": rejected,
            "language_id_accuracy": round(lid_correct / len(items), 3),
            "wer": round(word_errors / max(words, 1), 3), "cer": round(char_errors / max(chars, 1), 3),
            "mean_latency_s": round(sum(latencies) / len(latencies), 2),
            "p95_latency_s": round(latencies[max(0, round(0.95 * len(latencies)) - 1)], 2),
            "examples": samples,
        }
        print(language, {k: v for k, v in report[language].items() if k != "examples"}, flush=True)
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--sources", default="")
    args = parser.parse_args()
    report = evaluate(json.loads(args.manifest.read_text(encoding="utf-8")), args.limit, args.manifest.parent)
    args.out.write_text(json.dumps({"device": "CPU", "sources": args.sources, "languages": report,
                                    "supported": {code: label for code, (label, _, _) in LANGUAGES.items()}},
                                   indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
