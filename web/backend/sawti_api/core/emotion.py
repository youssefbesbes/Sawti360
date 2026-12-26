"""The feeling a French line is spoken with, and the ElevenLabs settings that carry it (emotion.ts)."""

from __future__ import annotations

from typing import Any

EMOTIONS: dict[str, dict[str, Any]] = {
    "neutre": {"label": "Neutre", "stability": 0.55, "style": 0},
    "joie": {"label": "Joie", "stability": 0.35, "style": 0.45, "speed": 1.03},
    "enthousiasme": {"label": "Enthousiasme", "stability": 0.25, "style": 0.65, "speed": 1.06},
    "tendresse": {"label": "Tendresse", "stability": 0.65, "style": 0.3, "speed": 0.95},
    "tristesse": {"label": "Tristesse", "stability": 0.7, "style": 0.4, "speed": 0.92},
    "colere": {"label": "Colère", "stability": 0.25, "style": 0.75, "speed": 1.04},
    "peur": {"label": "Peur", "stability": 0.3, "style": 0.55, "speed": 1.06},
    "surprise": {"label": "Surprise", "stability": 0.3, "style": 0.55},
    "ironie": {"label": "Ironie", "stability": 0.4, "style": 0.5},
}

EMOTION_KEYS: tuple[str, ...] = tuple(EMOTIONS)


def is_emotion(x: object) -> bool:
    return isinstance(x, str) and x in EMOTIONS
