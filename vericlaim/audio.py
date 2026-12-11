"""Audio reader: a recorded statement becomes one EvidenceStore record.

1. Decode any format with ffmpeg to 16 kHz mono.
2. Identify the language with Meta MMS-LID-256 (French, English, Arabic, and the Amazigh
   variants Tachelhit, Central Atlas, Tarifit and Kabyle).
3. Transcribe with the model for that language:
   * French / English: Whisper small;
   * Arabic speech is treated as Moroccan Darija: wav2vec2-XLSR fine-tuned on Darija;
   * Amazigh: MMS-1B-all with the Tachelhit (shi) or Kabyle (kab) adapter. Central Atlas and
     Tarifit have no MMS adapter and use Tachelhit, with the record marked as an approximation.
4. Extract facts with a multilingual lexicon (damage location, collision mentioned or denied,
   theft, mechanical failure, a date) and keep the transcript as the source text.

A statement is supporting evidence only. Failures never raise: a missing file, undecodable audio,
silence, unknown language or unavailable models give a non-"ok" status, and the decision rules send
the claim to human review rather than deciding on it.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

from .evidence import evidence
from .zones import _plain

AUDIO_SUFFIXES = {".wav", ".mp3", ".m4a", ".ogg", ".oga", ".opus", ".flac", ".webm", ".aac", ".amr"}
SAMPLE_RATE = 16000
MIN_SECONDS = 0.5
MAX_SECONDS = 300
MIN_LID_CONFIDENCE = 0.50
# Darija vs Amazigh: MMS-LID alone confuses them (79% on the tuning clips), so the router also
# transcribes with both models and compares their confidence. Fitted on 75 tuning clips that are
# disjoint from the measured test clips; leave-one-out accuracy 88%.
ROUTER_WEIGHT = 0.2
LID_MODEL = "facebook/mms-lid-256"
WHISPER_MODEL = os.environ.get("VERICLAIM_WHISPER_MODEL", "openai/whisper-small")
DARIJA_MODEL = "boumehdi/wav2vec2-large-xlsr-moroccan-darija"
MMS_MODEL = "facebook/mms-1b-all"
LANGUAGES = {   # MMS-LID code -> (label, transcription route, MMS adapter)
    "fra": ("French", "whisper", None), "eng": ("English", "whisper", None),
    "ara": ("Moroccan Darija", "darija", None), "ary": ("Moroccan Darija", "darija", None),
    "mey": ("Moroccan Darija", "darija", None),   # MMS-LID often labels Darija as Hassaniya
    "shi": ("Amazigh (Tachelhit)", "mms", "shi"), "tzm": ("Amazigh (Central Atlas)", "mms", "shi"),
    "rif": ("Amazigh (Tarifit)", "mms", "shi"), "kab": ("Amazigh (Kabyle)", "mms", "kab"),
}
WHISPER_LANGUAGE = {"fra": "french", "eng": "english"}

# ----------------------------------------------------------------------------- lexicon
# Darija is matched in Arabic script (model output) and common Latin spellings; Amazigh in the
# Latin orthography of the MMS Tachelhit/Kabyle adapters. Matching is on accent-free lower case.
LEXICON = {
    "front": ["avant", "front", "capot", "hood", "windscreen", "windshield", "pare-brise",
              "قدام", "القدام", "لقدام", "لافان", "الفون", "قدامية", "qddam", "lqddam", "lavan",
              "zzat", "ghzzat", "sdat"],
    "rear": ["arriere", "rear", "back", "coffre", "trunk", "tailgate", "hayon",
             "اللور", "لور", "الور", "lor", "lour", "lorr",
             "dffir", "deffir", "tadffirt", "ddeffir"],
    "left": ["gauche", "left", "اليسر", "ليسر", "ليسار", "اليسار", "lisr", "lisar", "zelmad", "azelmad", "tazelmat"],
    "right": ["droite", "droit", "right", "اليمن", "ليمن", "اليمين", "ليمين", "limn", "limen", "afasi", "tafasit", "ayfus"],
    "side": ["portiere", "porte", "door", "cote", "side", "aile", "flanc",
             "الباب", "باب", "البورط", "بورط", "الجنب", "جنب", "lbab", "bab", "lpurt", "jnb",
             "tawwurt", "tiwwura", "imi"],
}
COLLISION = ["collision", "accident", "choc", "heurte", "percute", "accroche", "crash", "hit", "bumped", "collided",
             "reversed into", "ran into", "rammed",
             "ضرب", "صدم", "تصادم", "اصطدام", "اصطضام", "كسيد", "لاكسيد", "دقني", "دقات", "drbni", "drbat", "sdmni", "ksida", "laksida",
             "yut", "iwwt", "ikkat", "tamsibt", "laksida"]
DENIAL = ["sans collision", "pas de collision", "aucune collision", "pas d'accident", "no collision", "without a collision",
          "didn't hit", "did not hit", "wasn't any collision", "was no collision", "no accident",
          "ماكانش", "ما كانش", "ماضرب", "ما ضرب", "ماكاينش", "ما كاينش", "بلا ما يضرب", "makansh",
          "ur illi", "ur iyyut", "ur iwwit"]
THEFT = ["vol", "vole", "volee", "stolen", "theft", "سرقو", "سرقات", "سرقة", "تسرقات", "تسرق", "sr9o", "sriqa", "ikr", "takrit"]
MECHANICAL = ["panne", "moteur", "boite de vitesse", "engine", "gearbox", "broke down", "breakdown",
              "الموطور", "موطور", "تخسر", "تخسرات", "بان", "lmotor", "tkhsrat"]
MONTHS = {"janvier": 1, "january": 1, "fevrier": 2, "february": 2, "mars": 3, "march": 3, "avril": 4, "april": 4,
          "mai": 5, "may": 5, "juin": 6, "june": 6, "juillet": 7, "july": 7, "aout": 8, "august": 8,
          "septembre": 9, "september": 9, "octobre": 10, "october": 10, "novembre": 11, "november": 11,
          "decembre": 12, "december": 12, "يناير": 1, "فبراير": 2, "مارس": 3, "أبريل": 4, "ابريل": 4, "ماي": 5,
          "يونيو": 6, "يوليوز": 7, "غشت": 8, "شتنبر": 9, "أكتوبر": 10, "اكتوبر": 10, "نونبر": 11, "دجنبر": 12}


ARABIC = re.compile(r"[\u0600-\u06FF]")


def _has(text, words):
    """Whole-word match; Arabic-script words match anywhere in a word (ضرب → ضربني, الطوموبيلضربن),
    because Darija attaches pronouns and the speech model often merges or clips words."""
    found = []
    for word in words:
        plain = re.escape(_plain(word))
        pattern = plain if ARABIC.search(word) else rf"(?<!\w){plain}(?!\w)"
        if re.search(pattern, text):
            found.append(word)
    return found


def extract_facts(transcript):
    """Facts named in a transcript, with the words that triggered each one."""
    text = _plain(transcript or "")
    found = {zone: _has(text, words) for zone, words in LEXICON.items()}
    zones = sorted(zone for zone, hits in found.items() if hits)
    if set(zones) & {"left", "right"} and "side" not in zones:
        zones = sorted([*zones, "side"])
    denial, collision = _has(text, DENIAL), _has(text, COLLISION)
    facts = {
        "zones": zones,
        "mentions_collision": bool(collision) and not denial,
        "denies_collision": bool(denial),
        "mentions_theft": bool(_has(text, THEFT)),
        "mentions_mechanical": bool(_has(text, MECHANICAL)),
        "statement_date": _date(text),
        "matched_terms": sorted({*sum(found.values(), []), *collision, *denial}),
    }
    return facts


def _date(text):
    match = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text)
    if match:
        return match[0]
    match = re.search(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b", text)
    if match:
        return f"{match[3]}-{int(match[2]):02d}-{int(match[1]):02d}"
    months = "|".join(map(re.escape, MONTHS))
    match = (re.search(rf"\b(\d{{1,2}})(?:er)?\s+({months})\s+(\d{{4}})", text)
             or re.search(rf"\b({months})\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})", text))
    if not match:
        return None
    day, month, year = (match[1], match[2], match[3]) if match[1].isdigit() else (match[2], match[1], match[3])
    return f"{year}-{MONTHS[month]:02d}-{int(day):02d}"


# ----------------------------------------------------------------------------- models

_cache = {}


class AudioError(Exception):
    def __init__(self, status, detail):
        self.status = status
        super().__init__(detail)


def _load(name, factory):
    if name not in _cache:
        _cache[name] = factory()
    return _cache[name]


def decode(path):
    """Decode with ffmpeg to float32 mono 16 kHz."""
    if not shutil.which("ffmpeg"):
        raise AudioError("model_unavailable", "ffmpeg is not installed, so the recording cannot be decoded.")
    import numpy

    process = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-t", str(MAX_SECONDS), "-ac", "1",
         "-ar", str(SAMPLE_RATE), "-f", "f32le", "-"], capture_output=True, timeout=120)
    if process.returncode != 0:
        raise AudioError("unreadable", "The recording could not be decoded.")
    audio = numpy.frombuffer(process.stdout, dtype=numpy.float32)
    if audio.size < MIN_SECONDS * SAMPLE_RATE:
        raise AudioError("low_quality", "The recording is shorter than half a second.")
    if float(numpy.sqrt(numpy.mean(audio ** 2))) < 0.003:
        raise AudioError("low_quality", "The recording is silent or too quiet to transcribe.")
    return audio


def _transformers():
    try:
        import torch
        import transformers
    except ImportError as exc:
        raise AudioError("model_unavailable", "Speech models need torch and transformers (pip install -e '.[audio]').") from exc
    transformers.logging.set_verbosity_error()
    return torch, transformers


def identify_language(audio):
    torch, tf = _transformers()
    extractor, model = _load(LID_MODEL, lambda: (tf.AutoFeatureExtractor.from_pretrained(LID_MODEL),
                                                 tf.Wav2Vec2ForSequenceClassification.from_pretrained(LID_MODEL).eval()))
    inputs = extractor(audio[: 30 * SAMPLE_RATE], sampling_rate=SAMPLE_RATE, return_tensors="pt")
    with torch.inference_mode():
        probabilities = model(**inputs).logits.softmax(-1)[0]
    return {model.config.id2label[i]: float(p) for i, p in enumerate(probabilities)
            if model.config.id2label[i] in LANGUAGES}


def route_and_transcribe(audio):
    """Detect the language and transcribe. Returns (code, confidence, transcript, model, method)."""
    import math

    probabilities = identify_language(audio)
    total = sum(probabilities.values()) or 1.0
    darija = probabilities.get("ara", 0) + probabilities.get("mey", 0) + probabilities.get("ary", 0)
    amazigh_code = max(("shi", "tzm", "rif", "kab"), key=lambda code: probabilities.get(code, 0))
    amazigh = probabilities.get(amazigh_code, 0)
    whisper_code = max(("fra", "eng"), key=lambda code: probabilities.get(code, 0))
    if probabilities.get(whisper_code, 0) >= max(darija, amazigh):
        text, model = transcribe(audio, whisper_code)
        return whisper_code, probabilities[whisper_code] / total, text, model, LID_MODEL
    darija_text, darija_confidence = _ctc(DARIJA_MODEL, audio, with_confidence=True)
    adapter = LANGUAGES[amazigh_code][2]
    amazigh_text, amazigh_confidence = _ctc(MMS_MODEL, audio, adapter, with_confidence=True)
    score = math.log((darija + 1e-6) / (amazigh + 1e-6)) + ROUTER_WEIGHT * 100 * (darija_confidence - amazigh_confidence)
    confidence = 1 / (1 + math.exp(-abs(score)))
    method = f"{LID_MODEL} + ASR-confidence router"
    if score > 0:
        return "ara", confidence, darija_text, DARIJA_MODEL, method
    return amazigh_code, confidence, amazigh_text, f"{MMS_MODEL}+{adapter}", method


def _ctc(model_id, audio, adapter=None, with_confidence=False):
    torch, tf = _transformers()

    def build():
        processor = tf.AutoProcessor.from_pretrained(model_id)
        model = tf.Wav2Vec2ForCTC.from_pretrained(model_id, **({"target_lang": adapter, "ignore_mismatched_sizes": True}
                                                               if adapter else {})).eval()
        return processor, model

    processor, model = _load(f"{model_id}:{adapter}", build)
    if adapter:
        processor.tokenizer.set_target_lang(adapter)
        model.load_adapter(adapter)
    chunks, confidences = [], []
    for start in range(0, len(audio), 30 * SAMPLE_RATE):
        inputs = processor(audio[start:start + 30 * SAMPLE_RATE], sampling_rate=SAMPLE_RATE, return_tensors="pt")
        with torch.inference_mode():
            best = model(**inputs).logits.log_softmax(-1)[0].max(-1)
        chunks.append(processor.batch_decode(best.indices[None])[0])
        speech = best.indices != processor.tokenizer.pad_token_id
        if speech.any():
            confidences.append(float(best.values[speech].exp().mean()))
    text = " ".join(chunk.strip() for chunk in chunks if chunk.strip())
    if with_confidence:
        return text, sum(confidences) / len(confidences) if confidences else 0.0
    return text


def _whisper(audio, language):
    torch, tf = _transformers()
    processor, model = _load(WHISPER_MODEL, lambda: (tf.WhisperProcessor.from_pretrained(WHISPER_MODEL),
                                                     tf.WhisperForConditionalGeneration.from_pretrained(WHISPER_MODEL).eval()))
    texts = []
    for start in range(0, len(audio), 30 * SAMPLE_RATE):
        features = processor(audio[start:start + 30 * SAMPLE_RATE], sampling_rate=SAMPLE_RATE, return_tensors="pt").input_features
        with torch.inference_mode():
            ids = model.generate(features, language=language, task="transcribe", max_new_tokens=440)
        texts.append(processor.batch_decode(ids, skip_special_tokens=True)[0].strip())
    return " ".join(texts)


def transcribe(audio, code):
    label, route, adapter = LANGUAGES[code]
    if route == "whisper":
        return _whisper(audio, WHISPER_LANGUAGE[code]), WHISPER_MODEL
    if route == "darija":
        return _ctc(DARIJA_MODEL, audio), DARIJA_MODEL
    return _ctc(MMS_MODEL, audio, adapter), f"{MMS_MODEL}+{adapter}"


# ----------------------------------------------------------------------------- evidence

def _slug(path):
    return re.sub(r"[^a-z0-9]+", "-", Path(path).stem.casefold()).strip("-") or "statement"


def read_statement(path, ref, evidence_id, declared_language=None):
    def failed(status, detail):
        return evidence(evidence_id, "audio", ref, detail, confidence=0.0, status=status)

    if not path.is_file():
        return failed("missing", f"Recorded statement {path.name} is missing.")
    try:
        audio = decode(path)
        if declared_language in LANGUAGES:
            code, confidence, method = declared_language, 1.0, "declared"
            transcript, model = transcribe(audio, code)
        else:
            code, confidence, transcript, model, method = route_and_transcribe(audio)
            if confidence < MIN_LID_CONFIDENCE:
                return failed("low_quality", f"The language of {path.name} could not be identified reliably "
                                             f"({LANGUAGES[code][0]}, {confidence:.2f}).")
    except AudioError as exc:
        return failed(exc.status, str(exc))
    except Exception:  # noqa: BLE001 - model download or runtime failures become a status
        return failed("model_unavailable", f"The speech models could not process {path.name}.")
    if not transcript.strip():
        return failed("low_quality", f"No speech was recognised in {path.name}.")
    facts = extract_facts(transcript)
    label = LANGUAGES[code][0]
    approximate = code in ("tzm", "rif")
    summary = [f"Statement {path.name} ({label}{', transcribed with the Tachelhit model' if approximate else ''})"]
    if facts["zones"]:
        summary.append(f"locates the damage at {', '.join(facts['zones'])}")
    if facts["denies_collision"]:
        summary.append("denies any collision")
    elif facts["mentions_collision"]:
        summary.append("describes a collision")
    if facts["mentions_theft"]:
        summary.append("mentions a theft")
    if facts["mentions_mechanical"]:
        summary.append("mentions a mechanical failure")
    claim = ", ".join(summary) + f". Transcript: “{transcript[:400]}”"
    return evidence(evidence_id, "audio", ref, claim, confidence=round(confidence * (0.7 if approximate else 1.0), 3),
                    status="ok", language=code, language_label=label, language_confidence=round(confidence, 3),
                    language_method=method, asr_model=model, transcript=transcript, approximate_language=approximate,
                    duration_s=round(len(audio) / SAMPLE_RATE, 1), **facts)


def read_statements(statements):
    """statements: list of (resolved Path, source_ref, declared language or None)."""
    records, used = [], set()
    for path, ref, language in statements:
        evidence_id = f"ev-audio-{_slug(path)}"
        index = 2
        while evidence_id in used:
            evidence_id = f"ev-audio-{_slug(path)}-{index}"
            index += 1
        used.add(evidence_id)
        records.append(read_statement(path, ref, evidence_id, language))
    return records
