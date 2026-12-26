"""
Claude: second reviewer (LLM 2) of the derja → French translation, translator of the lines, and reader
of family dossiers when Gemini is unavailable (PDF and photos natively). Optional: used only if
ANTHROPIC_API_KEY is set. Its API takes neither audio nor video, so it never does the first listening.

Structured output (output_config.format json_schema) validated by pydantic. Server-side fallback on a
policy refusal ("default" routing), except for a Haiku model. A refusal or an unreadable answer becomes
a ProviderError: the chains then fall back to Groq or Gemini.
"""

from __future__ import annotations

import base64
from typing import Any, Literal, TypeVar

from pydantic import BaseModel

from ..env import env
from .groq import ProviderError, message_of, status_of
from .schemas import json_schema_of, parse_model_json

M = TypeVar("M", bound=BaseModel)

_client: Any = None


def claude() -> Any:
    global _client
    if _client is not None:
        return _client
    key = env().ANTHROPIC_API_KEY
    if not key:
        raise ProviderError("claude", "", "ANTHROPIC_API_KEY absent")
    from anthropic import AsyncAnthropic

    # 150 s per call and one retry: the whole task must fit in the 300 s of the function.
    _client = AsyncAnthropic(api_key=key, max_retries=1, timeout=150)
    return _client


def set_claude_for_tests(c: Any) -> None:
    global _client
    _client = c


def claude_configured() -> bool:
    return bool(_client or env().ANTHROPIC_API_KEY)


def _is_haiku(model: str) -> bool:
    return model.startswith("claude-haiku")


async def claude_json(
    model_cls: type[M],
    system: str,
    content: str | list[dict[str, Any]],
    effort: Literal["low", "medium", "high"] = "medium",
) -> tuple[M, str]:
    """One structured call: system prompt, user content, JSON validated by pydantic."""
    model = env().models["claude"] or "claude-opus-5-5"
    params: dict[str, Any] = {
        "model": model,
        "max_tokens": 16000,
        "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": json_schema_of(model_cls)}},
        "system": system,
        "messages": [{"role": "user", "content": content}],
    }
    if not _is_haiku(model):
        # Server-side fallback when the model declines: routed by refusal category, no model list to maintain.
        params["betas"] = ["server-side-fallback-2026-07-01"]
        params["fallbacks"] = "default"
    try:
        res = await claude().beta.messages.create(**params)
    except ProviderError:
        raise
    except Exception as err:  # noqa: BLE001
        raise ProviderError("claude", model, f"Claude : {message_of(err)}", status_of(err)) from err
    if res.stop_reason == "refusal":
        raise ProviderError("claude", model, "Claude a décliné la demande (refus de sécurité).")
    if res.stop_reason == "max_tokens":
        raise ProviderError("claude", model, "Réponse de Claude tronquée (limite de longueur).")
    text = next((b.text for b in res.content if getattr(b, "type", "") == "text"), None)
    try:
        data = parse_model_json(model_cls, text)
    except Exception as err:  # noqa: BLE001
        raise ProviderError("claude", model, "Réponse de Claude illisible.") from err
    # res.model is the model that really answered (a server-side fallback may have taken over).
    return data, getattr(res, "model", None) or model


def document_block(data: bytes, mime: str) -> dict[str, Any]:
    """A document for Claude's native reading (dossier fallback): PDF or photo, base64."""
    b64 = base64.b64encode(data).decode("ascii")
    if mime == "application/pdf":
        return {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": b64}}
    return {"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}}
