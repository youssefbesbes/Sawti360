"""Translation pass of the lines (Claude if its key is set, else Gemini text-only), within each line's character budget."""

from __future__ import annotations

import math
from typing import Any

from ..core.catalog import FR_CHARS_PER_SECOND
from .claude import claude_configured, claude_json
from .gemini import gemini_configured, gemini_json
from .prompts import GLOSSAIRE, PROMPT_TRADUCTION
from .schemas import TranslationOut, js_json


def char_budget(s: dict[str, Any]) -> int:
    """The most French characters a line can hold: its time on screen plus 0.2 s, at 14 characters a second."""
    return max(8, math.floor((s["end"] - s["start"] + 0.2) * FR_CHARS_PER_SECOND))


def translator() -> str | None:
    if claude_configured():
        return "claude"
    if gemini_configured():
        return "gemini"
    return None


async def translate_lines(who: str, segments: list[dict[str, Any]], names: dict[str, str], title: str, fmt: str) -> tuple[dict[str, dict[str, str]], str]:
    repliques = [
        {
            "id": s["id"],
            "qui": names.get(s["speaker"], s["speaker"]),
            "emotion": s.get("emotion") or "neutre",
            "max_caracteres": char_budget(s),
            "derja": s["source"],
            "contexte": s.get("context") or "",
        }
        for s in segments
        if s["source"].strip()
    ]
    inp = js_json({"titre": title, "format": fmt, "glossaire": GLOSSAIRE, "repliques": repliques})
    if who == "claude":
        data, model = await claude_json(TranslationOut, PROMPT_TRADUCTION, inp)
    else:
        data, model = await gemini_json(TranslationOut, PROMPT_TRADUCTION, [{"text": inp}])
    known = {r["id"] for r in repliques}
    return {l.id: {"translation": l.translation.strip(), "note": l.note.strip()} for l in data.lines if l.id in known}, model
