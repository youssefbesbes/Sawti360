"""
Gemini: the only free model that hears the audio and sees the images in the same call.
It writes the derja, finds the speakers and translates (LLM 1); it also reads family dossiers.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, TypeVar

from pydantic import BaseModel

from ..env import env
from .groq import AudioInput, ProviderError, message_of, status_of
from .prompts import GLOSSAIRE, PROMPT_ANALYSE, PROMPT_ANALYSE_SANS_WHISPER
from .schemas import AnalysisOut, AnalysisOutTimed, js_json, json_schema_of, parse_model_json

M = TypeVar("M", bound=BaseModel)
Part = dict[str, Any]

_client: Any = None


def gemini() -> Any:
    global _client
    if _client is not None:
        return _client
    key = env().GEMINI_API_KEY
    if not key:
        raise ProviderError("gemini", "", "GEMINI_API_KEY absent")
    from google import genai

    _client = genai.Client(api_key=key)
    return _client


def set_gemini_for_tests(c: Any) -> None:
    global _client
    _client = c


def gemini_configured() -> bool:
    return bool(_client or env().GEMINI_API_KEY)


def inline(data: bytes, mime_type: str) -> Part:
    return {"inline_data": {"mime_type": mime_type, "data": data}}


# Models tried in turn when the configured one is overloaded (free tier answers 503 / 429 at busy times).
GEMINI_BACKUP_MODELS = ["gemini-flash-latest", "gemini-3.5-flash"]
RETRYABLE = {429, 500, 503, 504}


async def _sleep(ms: float) -> None:
    await asyncio.sleep(ms / 1000)


_pause: Callable[[float], Awaitable[None]] = _sleep


def set_pause_for_tests(fn: Callable[[float], Awaitable[None]] | None) -> None:
    global _pause
    _pause = fn or _sleep


async def gemini_json(model_cls: type[M], system: str, parts: list[Part], model: str | None = None) -> tuple[M, str]:
    """One structured call. A busy model (429, 5xx) is retried once, then the backup models are tried."""
    first = model or env().models["gemini"] or ""
    models = [first, *[m for m in GEMINI_BACKUP_MODELS if m != first]]
    last: BaseException | None = None
    for m in models:
        for attempt in range(2):
            try:
                return await _gemini_once(model_cls, system, parts, m)
            except ProviderError as err:
                last = err
                if not err.status or err.status not in RETRYABLE:
                    raise
                if attempt == 0:
                    await _pause(1500)
    assert last is not None
    raise last


async def _gemini_once(model_cls: type[M], system: str, parts: list[Part], model: str) -> tuple[M, str]:
    try:
        res = await gemini().aio.models.generate_content(
            model=model,
            contents=[{"role": "user", "parts": parts}],
            config={
                "system_instruction": system,
                "response_mime_type": "application/json",
                "response_json_schema": json_schema_of(model_cls),
                "temperature": 0.2,
            },
        )
        return parse_model_json(model_cls, getattr(res, "text", None)), model
    except ProviderError:
        raise
    except Exception as err:  # noqa: BLE001
        raise ProviderError("gemini", model, f"Gemini : {message_of(err)}", status_of(err)) from err


@dataclass
class AnalysisMedia:
    audio: AudioInput
    frames: list[dict[str, Any]] = field(default_factory=list)  # {t, bytes, mime}
    title: str = ""
    format: str = "film"
    duration: float = 0.0


def fr1(x: float) -> str:
    """(x).toFixed(1) with a French comma."""
    return f"{x:.1f}".replace(".", ",")


def _media_parts(m: AnalysisMedia) -> list[Part]:
    parts: list[Part] = [inline(m.audio.bytes, m.audio.mime)]
    for f in m.frames:
        parts += [{"text": f"Image à {fr1(f['t'])} s :"}, inline(f["bytes"], f["mime"])]
    return parts


def _d1(x: float) -> float:
    return round(x * 10) / 10


async def analyse_with_gemini(m: AnalysisMedia, timeline: list[dict[str, Any]]) -> tuple[AnalysisOut, str]:
    """§ 4.2: Gemini hears the audio, sees the frames and receives Whisper's boundaries."""
    context = {
        "titre": m.title,
        "format": m.format,
        "duree": _d1(m.duration),
        "glossaire": GLOSSAIRE,
        "segments": [{"id": s["id"], "start": s["start"], "end": s["end"], "texte": s["text"]} for s in timeline],
    }
    return await gemini_json(AnalysisOut, PROMPT_ANALYSE, [*_media_parts(m), {"text": js_json(context)}])


async def analyse_gemini_only(m: AnalysisMedia) -> tuple[AnalysisOutTimed, str]:
    """§ 4.6: without Whisper, Gemini also cuts the audio into timed segments."""
    context = {"titre": m.title, "format": m.format, "duree": _d1(m.duration), "glossaire": GLOSSAIRE}
    return await gemini_json(AnalysisOutTimed, PROMPT_ANALYSE_SANS_WHISPER, [*_media_parts(m), {"text": js_json(context)}])
