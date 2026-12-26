"""
ElevenLabs text-to-speech, on the server only: the key never reaches the browser.
SAWTI_TTS_MOCK=1 (development) returns a silent WAV as long as the line would be, flagged « mock »:
no credits spent, and the rest of the chain (rules, jetons, storage, journal) runs for real.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable
from urllib.parse import quote

import httpx

from ..audio import silent_wav
from ..core.emotion import EMOTIONS
from ..env import env
from ..errors import ApiError


@dataclass
class Speech:
    bytes: bytes
    mime: str  # "audio/mpeg" | "audio/wav"
    mock: bool
    ms: int  # time spent by the voice engine


def _round2(x: float) -> float:
    return round(x * 100) / 100


def voice_settings(speed: float | None = None, emotion: str | None = None) -> dict[str, Any]:
    """The feeling sets stability, style and pace; the rate adjustment (C2) multiplies the pace (0.7–1.2)."""
    e = EMOTIONS.get(emotion or "neutre") or EMOTIONS["neutre"]
    pace = (e.get("speed") or 1) * (speed or 1)
    s = _round2(min(1.2, max(0.7, pace)))
    out: dict[str, Any] = {"stability": e["stability"], "similarity_boost": 0.75, "style": e["style"], "use_speaker_boost": True}
    if s != 1:
        out["speed"] = s
    return out


def mock_seconds(text: str) -> float:
    """About 15 characters a second in French: the test audio lasts as long as the real line would."""
    return min(12.0, max(0.6, len(text) / 15))


Synthesizer = Callable[..., Awaitable[Speech]]


async def _elevenlabs(voice: str, text: str, *, speed: float | None = None, emotion: str | None = None) -> Speech:
    e = env()
    t0 = time.perf_counter()
    settings = voice_settings(speed, emotion)
    if e.SAWTI_TTS_MOCK:
        data = silent_wav(mock_seconds(text) / (settings.get("speed") or 1))
        return Speech(data, "audio/wav", True, round((time.perf_counter() - t0) * 1000))
    if not e.ELEVENLABS_API_KEY:
        raise ApiError(503, "SYNTHESE_NON_CONFIGUREE", "Autorisé par le Passeport de voix, mais la clé ElevenLabs n’est pas configurée sur ce déploiement.")
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            res = await client.post(
                f"https://api.elevenlabs.io/v1/text-to-speech/{quote(voice, safe='')}?output_format=mp3_44100_128",
                headers={"xi-api-key": e.ELEVENLABS_API_KEY, "content-type": "application/json", "accept": "audio/mpeg"},
                json={"text": text, "model_id": e.models["tts"], "voice_settings": settings},
            )
    except httpx.HTTPError as err:
        raise ApiError(502, "MOTEUR_VOIX_INDISPONIBLE", f"Le moteur de voix ne répond pas ({err}).") from err
    if res.status_code >= 400:
        why = " : clé refusée" if res.status_code == 401 else " : quota ou crédits épuisés" if res.status_code == 429 else ""
        raise ApiError(502, "MOTEUR_VOIX_INDISPONIBLE", f"Le moteur de voix a répondu {res.status_code}{why}.", {"detail": res.text[:300]})
    return Speech(res.content, "audio/mpeg", False, round((time.perf_counter() - t0) * 1000))


_current: Synthesizer = _elevenlabs


async def speak(voice: str, text: str, *, speed: float | None = None, emotion: str | None = None) -> Speech:
    return await _current(voice, text, speed=speed, emotion=emotion)


def set_synthesizer_for_tests(fn: Synthesizer | None) -> None:
    global _current
    _current = fn or _elevenlabs
