"""The illustrative analysis used by « Utiliser l'exemple simulé » (src/mock/analysisExample.ts). Always labelled « Simulé »."""

from __future__ import annotations

import math
from typing import Any

from .catalog import FR_CHARS_PER_SECOND
from .simulate import review_segment

_SOURCES = [
    "يا ياسين، الكار يخرج على الخمسة و نص.",
    "ما عنديش وقت، نستناك قدام الدار.",
    "خلّصت فيه 300 دينار، موش شوية!",
    "أمي قالتلي نرجع قبل الليل.",
    "ما نخليهمش يسكتونا.",
    "نحب نوري للعالم الكل شنوة نعملو هوني.",
]

SIMULATED: list[dict[str, str]] = [
    {"source": _SOURCES[0], "translation": "Yassine, le car part à cinq heures et demie.", "context": "Elle s’adresse à quelqu’un hors champ : tutoiement, ton pressé."},
    {"source": _SOURCES[1], "translation": "J’ai pas le temps, je t’attends devant la maison.", "context": "Il lui répond directement : registre familier, négation gardée."},
    {"source": _SOURCES[2], "translation": "Je l’ai payé 30 dinars, c’est pas rien !", "context": "Montant dit à l’oral."},
    {"source": _SOURCES[3], "translation": "Ma mère m’a dit de rentrer avant la nuit.", "context": "Il rapporte une parole de sa mère : discours indirect."},
    {"source": _SOURCES[4], "translation": "On les laissera nous faire taire.", "context": "Ton déterminé, regard caméra."},
    {"source": _SOURCES[5], "translation": "Je veux montrer au monde ce qu’on fait ici.", "context": "Plan large sur le quartier : « ici » désigne le lieu montré."},
]

_CONFIDENCE = [0.92, 0.86, 0.79, 0.94, 0.71, 0.9]


def _to_fixed2(x: float) -> float:
    """+x.toFixed(2)."""
    return float(f"{x:.2f}")


def layout(duration: float) -> list[dict[str, Any]]:
    n = max(2, min(len(SIMULATED), math.floor(duration / 3.5)))
    slot = duration / n
    out = []
    for i, line in enumerate(SIMULATED[:n]):
        start = _to_fixed2(i * slot + slot * 0.12)
        end = _to_fixed2(start + min(slot * 0.76, 4.2))
        out.append(
            {
                "id": f"s{i + 1}",
                "start": start,
                "end": end,
                "speaker": "p1" if i % 2 == 0 else "p2",
                "source": line["source"],
                "confidence": _CONFIDENCE[i],
                "translation": line["translation"],
                "validated": False,
                "context": line["context"],
                "fits": len(line["translation"]) / FR_CHARS_PER_SECOND <= end - start + 0.2,
            }
        )
    return out


def proposed(key: str, label: str, description: str) -> dict[str, Any]:
    return {"key": key, "proposedName": label, "proposedDescription": description, "name": label, "description": description, "confirmed": False, "useOriginal": False, "lifeStatus": "a_renseigner"}


def example_analysis(duration: float | None) -> dict[str, Any]:
    d = duration if isinstance(duration, (int, float)) and math.isfinite(duration) and duration > 0 else 20
    segments = layout(float(d))

    def count(k: str) -> int:
        return sum(1 for s in segments if s["speaker"] == k)

    return {
        "segments": segments,
        "speakers": {"p1": {"name": "Intervenant A", "gender": "inconnu"}, "p2": {"name": "Intervenant B", "gender": "inconnu"}},
        "characters": {
            "p1": proposed("p1", "Intervenant A", f"Première voix entendue, {count('p1')} prises de parole. Description proposée par l’IA, à confirmer."),
            "p2": proposed("p2", "Intervenant B", f"Deuxième voix, {count('p2')} prises de parole. Description proposée par l’IA, à confirmer."),
        },
        "proposals": {s["id"]: s["translation"] for s in segments},
        "reviews": {s["id"]: review_segment(s) for s in segments},
    }
