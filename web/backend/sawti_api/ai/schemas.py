"""
Output schemas of the AI tasks (docs/backend/IA.md § 4): a JSON Schema for the providers' structured
outputs, and a pydantic model that validates the answer. Nullable rather than optional: better accepted
by the structured outputs of Gemini, Claude and Groq.
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal, Optional, TypeVar

from pydantic import BaseModel, ConfigDict

from ..core.emotion import EMOTION_KEYS


class _Out(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Speaker(_Out):
    key: str
    proposedName: str
    nameEvidence: str
    proposedDescription: str
    gender: Literal["femme", "homme", "inconnu"]


class AnalysisSegment(_Out):
    id: str
    speaker: str
    source: str
    certainty: float
    translation: str
    context: str
    emotion: Optional[str] = None  # checked against EMOTION_KEYS by the code (is_emotion)


class AnalysisOut(_Out):
    speakers: list[Speaker]
    segments: list[AnalysisSegment]


class TimedSegment(_Out):
    speaker: str
    source: str
    certainty: float
    translation: str
    context: str
    emotion: Optional[str] = None
    start: float
    end: float


class AnalysisOutTimed(_Out):
    speakers: list[Speaker]
    segments: list[TimedSegment]


class ReviewItem(_Out):
    id: str
    verdict: Literal["ok", "correction"]
    note: str
    suggestion: Optional[str]


class ReviewOut(_Out):
    reviews: list[ReviewItem]


class DossierOut(_Out):
    documentReadable: bool
    extractedPerson: str
    extractedRole: str
    nameMatchesDeclared: Optional[bool]
    matchedCharacterKey: Optional[str]
    proposedOutcome: Literal["correspondance", "incoherence", "verification"]
    videoFinding: str
    explanation: str


class ShortenOut(_Out):
    translation: str


class TranslationLine(_Out):
    id: str
    translation: str
    note: str


class TranslationOut(_Out):
    lines: list[TranslationLine]


# ------------------------------------------------------------------ JSON Schemas (as zod.toJSONSchema wrote them)

_S = {"type": "string"}
_N = {"type": "number"}
_B = {"type": "boolean"}


def _nullable(t: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [t, {"type": "null"}]}


def _obj(props: dict[str, Any], optional: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": [k for k in props if k not in optional], "additionalProperties": False}


def _arr(items: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": items}


_SPEAKER = _obj({"key": _S, "proposedName": _S, "nameEvidence": _S, "proposedDescription": _S, "gender": {"type": "string", "enum": ["femme", "homme", "inconnu"]}})
_EMOTION = _nullable({"type": "string", "enum": list(EMOTION_KEYS)})
_SEG = {"id": _S, "speaker": _S, "source": _S, "certainty": _N, "translation": _S, "context": _S, "emotion": _EMOTION}
_SEG_TIMED = {k: v for k, v in _SEG.items() if k != "id"} | {"start": _N, "end": _N}

SCHEMAS: dict[type[BaseModel], dict[str, Any]] = {
    AnalysisOut: _obj({"speakers": _arr(_SPEAKER), "segments": _arr(_obj(_SEG, ("emotion",)))}),
    AnalysisOutTimed: _obj({"speakers": _arr(_SPEAKER), "segments": _arr(_obj(_SEG_TIMED, ("emotion",)))}),
    ReviewOut: _obj({"reviews": _arr(_obj({"id": _S, "verdict": {"type": "string", "enum": ["ok", "correction"]}, "note": _S, "suggestion": _nullable(_S)}))}),
    DossierOut: _obj(
        {
            "documentReadable": _B,
            "extractedPerson": _S,
            "extractedRole": _S,
            "nameMatchesDeclared": _nullable(_B),
            "matchedCharacterKey": _nullable(_S),
            "proposedOutcome": {"type": "string", "enum": ["correspondance", "incoherence", "verification"]},
            "videoFinding": _S,
            "explanation": _S,
        }
    ),
    ShortenOut: _obj({"translation": _S}),
    TranslationOut: _obj({"lines": _arr(_obj({"id": _S, "translation": _S, "note": _S}))}),
}

M = TypeVar("M", bound=BaseModel)


def json_schema_of(model: type[BaseModel]) -> dict[str, Any]:
    return SCHEMAS[model]


_FENCE_START = re.compile(r"^```(?:json)?\s*", re.I)
_FENCE_END = re.compile(r"\s*```$")


def parse_model_json(model: type[M], text: str | None) -> M:
    """Parses a model's JSON answer, tolerating a ```json fence around it."""
    raw = _FENCE_END.sub("", _FENCE_START.sub("", (text or "").strip()))
    return model.model_validate(json.loads(raw or "{}"))


def js_json(value: Any) -> str:
    """JSON.stringify-like text for the prompts (compact, UTF-8)."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
