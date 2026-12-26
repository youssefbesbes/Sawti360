"""
Check of a Voice Passport sample (IA.md § 6): measures from the browser, then a French transcription
(Groq Whisper, WITHOUT prompt) compared with the paragraph shown (WER). It never proves who the person is.
"""

from __future__ import annotations

import math
from typing import Any

from .groq import AudioInput, groq_configured, transcribe_french
from .wer import word_error_rate

MATCH_LABEL = {
    "correspondance": "Correspondance avec le texte lu",
    "a_verifier": "À vérifier : lecture partiellement reconnue",
    "non_conforme": "Non conforme : réenregistrez la lecture",
    "mesures": "Mesures conformes (texte lu non vérifié : transcription indisponible)",
}


def _fmt_s(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else str(x)


def measures_problem(m: dict[str, float], min_seconds: float) -> str | None:
    d = m.get("duration")
    if not isinstance(d, (int, float)) or not math.isfinite(d) or d < min_seconds:
        return f"Enregistrement trop court : {_fmt_s(min_seconds)} s au moins."
    if not (m.get("peak", 0) > 0.05):
        return "Niveau trop faible : rapprochez-vous du micro."
    if m["peak"] >= 0.99:
        return "Son saturé : éloignez-vous du micro ou baissez le volume."
    return None


def match_of(wer: float) -> str:
    if wer <= 0.25:
        return "correspondance"
    if wer <= 0.5:
        return "a_verifier"
    return "non_conforme"


async def check_sample(audio: AudioInput, measures: dict[str, float], paragraph: str, min_seconds: float) -> dict[str, Any]:
    problem = measures_problem(measures, min_seconds)
    if problem:
        return {"match": "non_conforme", "label": problem}
    if not groq_configured():
        return {"match": "mesures", "label": MATCH_LABEL["mesures"]}
    try:
        tr = await transcribe_french(audio)
        wer = round(word_error_rate(paragraph, tr["text"]) * 1000) / 1000
        match = match_of(wer)
        return {"match": match, "label": MATCH_LABEL[match], "wer": wer, "transcript": tr["text"], "provider": f"{tr['model']} (Groq)"}
    except Exception:  # noqa: BLE001
        return {"match": "mesures", "label": MATCH_LABEL["mesures"]}
