"""IA.md § 4.5: a shorter French version of a line too long for its place (a suggestion only). Claude, then Groq."""

from __future__ import annotations

from .claude import claude_configured, claude_json
from .groq import groq_configured, groq_json
from .prompts import prompt_shorten
from .schemas import ShortenOut, js_json


async def shorter_line(text: str, max_chars: int) -> dict[str, str] | None:
    user = js_json({"traduction": text, "max": max_chars})
    tries = [(claude_configured(), claude_json), (groq_configured(), groq_json)]
    for configured, call in tries:
        if not configured:
            continue
        try:
            data, model = await call(ShortenOut, prompt_shorten(max_chars), user)
            t = data.translation.strip()
            if t and len(t) < len(text):
                return {"translation": t, "model": model}
        except Exception:  # noqa: BLE001 — next model
            continue
    return None
