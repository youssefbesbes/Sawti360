"""
Groq: Whisper cuts the audio into timed speech turns (we keep its boundaries, its words are only a hint:
Whisper writes derja badly), transcribes the French paragraph of a voice sample, and serves as the
text-only LLM of the fallback chains. Errors come out typed (ProviderError) for those chains.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, TypeVar

from pydantic import BaseModel

from ..env import env
from .prompts import ASR_PROMPT
from .schemas import js_json, json_schema_of, parse_model_json

M = TypeVar("M", bound=BaseModel)


class ProviderError(Exception):
    def __init__(self, provider: str, model: str, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.provider = provider
        self.model = model
        self.message = message
        self.status = status


@dataclass
class AudioInput:
    bytes: bytes
    mime: str
    name: str | None = None


_client: Any = None


def groq() -> Any:
    global _client
    if _client is not None:
        return _client
    key = env().GROQ_API_KEY
    if not key:
        raise ProviderError("groq", "", "GROQ_API_KEY absent")
    from groq import AsyncGroq

    _client = AsyncGroq(api_key=key, max_retries=2, timeout=120)
    return _client


def set_groq_for_tests(c: Any) -> None:
    global _client
    _client = c


def groq_configured() -> bool:
    return bool(_client or env().GROQ_API_KEY)


def status_of(err: BaseException) -> int | None:
    for attr in ("status_code", "status", "code"):
        v = getattr(err, attr, None)
        if isinstance(v, int) and v:
            return v
    return None


def message_of(err: BaseException) -> str:
    return getattr(err, "message", None) or str(err) or type(err).__name__


# ------------------------------------------------------------------ timeline (B2)

NO_SPEECH_MAX = 0.6
MIN_SEGMENT_S = 0.6


def _r2(x: float) -> float:
    return math.floor(x * 100 + 0.5) / 100  # Math.round


def _finite(x: Any) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x)


def clean_segments(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """§ 3.1: drop silence, merge turns shorter than 0.6 s into a neighbour, round to 0.01 s, number s1, s2…"""
    kept = [
        {"start": s["start"], "end": s["end"], "text": str(s.get("text") or "").strip()}
        for s in raw
        if _finite(s.get("start")) and _finite(s.get("end")) and s["end"] > s["start"] and (s.get("no_speech_prob") or 0) <= NO_SPEECH_MAX
    ]
    kept.sort(key=lambda s: s["start"])
    merged: list[dict[str, Any]] = []
    for i, s in enumerate(kept):
        if s["end"] - s["start"] >= MIN_SEGMENT_S:
            merged.append(dict(s))
            continue
        if merged:
            prev = merged[-1]
            prev["end"] = max(prev["end"], s["end"])
            prev["text"] = f"{prev['text']} {s['text']}".strip()
        elif i + 1 < len(kept):
            kept[i + 1] = {"start": s["start"], "end": kept[i + 1]["end"], "text": f"{s['text']} {kept[i + 1]['text']}".strip()}
        else:
            merged.append(dict(s))
    return [{"id": f"s{i + 1}", "start": _r2(s["start"]), "end": _r2(s["end"]), "text": s["text"]} for i, s in enumerate(merged)]


TURN_GAP_S = 0.45
MAX_TURN_S = 10
QUESTION = re.compile(r"[؟?]\s*$")
MIN_TURN_WORDS = 3


def turns_from_words(words: list[dict[str, Any]], segments: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Speech turns rebuilt from Whisper's words (see the TS original for the reasoning). Pure: unit-tested."""
    silent = [s for s in (segments or []) if (s.get("no_speech_prob") or 0) > NO_SPEECH_MAX]
    kept = [
        w
        for w in words
        if _finite(w.get("start")) and _finite(w.get("end")) and w["end"] >= w["start"] and str(w.get("word") or "").strip()
        and not any((w["start"] + w["end"]) / 2 >= s["start"] and (w["start"] + w["end"]) / 2 <= s["end"] for s in silent)
    ]
    kept.sort(key=lambda w: w["start"])
    turns: list[list[dict[str, Any]]] = []
    for w in kept:
        cur = turns[-1] if turns else None
        if not cur or w["start"] - cur[-1]["end"] >= TURN_GAP_S or QUESTION.search(cur[-1]["word"]):
            turns.append([w])
        else:
            cur.append(w)

    def gap_before(i: int) -> float:
        return turns[i][0]["start"] - turns[i - 1][-1]["end"] if i > 0 else math.inf

    i = 0
    while i < len(turns):
        t = turns[i]
        if len(turns) < 2 or len(t) >= MIN_TURN_WORDS or QUESTION.search(t[-1]["word"]):
            i += 1
            continue
        prev_asks = i > 0 and bool(QUESTION.search(turns[i - 1][-1]["word"]))
        to_prev = i > 0 and not prev_asks and (i == len(turns) - 1 or gap_before(i) <= gap_before(i + 1))
        if to_prev:
            turns[i - 1].extend(t)
        elif i < len(turns) - 1:
            turns[i + 1][0:0] = t
        else:
            i += 1
            continue
        del turns[i]

    def split(t: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
        if len(t) < 2 or t[-1]["end"] - t[0]["start"] <= MAX_TURN_S:
            return [t]
        at = 1
        for k in range(1, len(t)):
            if t[k]["start"] - t[k - 1]["end"] > t[at]["start"] - t[at - 1]["end"]:
                at = k
        return [*split(t[:at]), *split(t[at:])]

    out = [s for t in turns for s in split(t)]
    res = []
    for k, t in enumerate(out):
        nxt = out[k + 1][0]["start"] if k + 1 < len(out) else math.inf
        res.append({"start": t[0]["start"], "end": min(t[-1]["end"] + 0.1, nxt - 0.02), "text": " ".join(w["word"].strip() for w in t)})
    return res


def _as_dict(tr: Any) -> dict[str, Any]:
    if isinstance(tr, dict):
        return tr
    if hasattr(tr, "model_dump"):
        return tr.model_dump()
    return {"text": getattr(tr, "text", "")}


async def _transcribe(audio: AudioInput, **params: Any) -> dict[str, Any]:
    model = env().models["groqAsr"] or ""
    ext = "wav" if "wav" in audio.mime else "webm" if "webm" in audio.mime else "ogg"
    try:
        tr = await groq().audio.transcriptions.create(file=(audio.name or f"audio.{ext}", audio.bytes, audio.mime), model=model, temperature=0, **params)
        return _as_dict(tr)
    except ProviderError:
        raise
    except Exception as err:  # noqa: BLE001
        raise ProviderError("groq", model, f"Whisper (Groq) : {message_of(err)}", status_of(err)) from err


async def whisper_timeline(audio: AudioInput) -> dict[str, Any]:
    """B2: timed speech turns of the audio (derja, Whisper large-v3 on Groq)."""
    tr = await _transcribe(audio, language="ar", response_format="verbose_json", timestamp_granularities=["word", "segment"], prompt=ASR_PROMPT)
    raw = tr.get("segments") or []
    words = tr.get("words") or []
    return {"segments": clean_segments(turns_from_words(words, raw) if words else raw), "model": env().models["groqAsr"]}


async def transcribe_french(audio: AudioInput) -> dict[str, str]:
    """B7: what the person really read (French), WITHOUT any prompt (the expected text must not leak in)."""
    tr = await _transcribe(audio, language="fr", response_format="json")
    return {"text": str(tr.get("text") or ""), "model": env().models["groqAsr"] or ""}


# ------------------------------------------------------------------ text LLM (fallbacks)


async def groq_json(model_cls: type[M], system: str, user: str) -> tuple[M, str]:
    """A validated JSON answer from Groq's large open model (LLM 2 fallback, text-only LLM 1)."""
    model = env().models["groqLlm"] or ""
    try:
        chat = await groq().chat.completions.create(
            model=model,
            temperature=0.2,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": f"{system}\nSchéma attendu : {js_json(json_schema_of(model_cls))}"},
                {"role": "user", "content": user},
            ],
        )
        content = chat.choices[0].message.content if chat.choices else None
        return parse_model_json(model_cls, content), f"{model} (Groq)"
    except ProviderError:
        raise
    except Exception as err:  # noqa: BLE001
        raise ProviderError("groq", model, f"LLM Groq : {message_of(err)}", status_of(err)) from err
