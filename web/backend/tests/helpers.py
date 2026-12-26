"""Helpers shared by the tests (not a test module)."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

WEB = Path(__file__).resolve().parents[2]
TSX = WEB / "node_modules" / "tsx" / "dist" / "cli.mjs"
NODE = shutil.which("node")


@lru_cache(maxsize=1)
def vectors() -> dict[str, Any]:
    """Reference values of the TypeScript core (scripts/test-vectors.ts), including the simulated demo data."""
    out = subprocess.run([NODE, str(TSX), "scripts/test-vectors.ts"], cwd=WEB, capture_output=True, timeout=120, check=True)
    v = json.loads(out.stdout.decode("utf-8"))
    v["_made_at"] = time.time()  # the demo data's dates are relative to « now »: tests allow for the cache's age
    return v


def subset(actual: Any, expected: Any) -> bool:
    """toMatchObject: every key of `expected` is in `actual` with a matching value (recursively for dicts)."""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(k in actual and subset(actual[k], v) for k, v in expected.items())
    return actual == expected


def verify_in_browser(p: dict[str, Any], journal: list[dict[str, Any]] | None, trusted_key: str) -> dict[str, Any]:
    """src/core/passport.ts verifyPassport, as the browser runs it with the published key."""
    from sawti_api.core.audit import head_hash, verify_chain
    from sawti_api.core.crypto import verify_text
    from sawti_api.core.passport import passport_payload

    sig = p.get("signature")
    checks = {
        "signature": "ok" if sig and verify_text(passport_payload(p), sig["valeur"], sig["cle_publique"]) else "fail",
        "cle": "ok" if sig and sig["cle_publique"] == trusted_key else "fail",
    }
    if journal is None:
        checks["journal"] = "skip"
    else:
        ok = verify_chain(journal)["ok"] and head_hash(journal) == p["responsabilite"]["journal_empreinte_de_tete"]
        checks["journal"] = "ok" if ok else "fail"
    return {"valid": all(v != "fail" for v in checks.values()), "checks": checks}


class FakeGemini:
    """Stands in for google-genai's client: `client.aio.models.generate_content` returns `answer()` as JSON text."""

    def __init__(self, answer) -> None:
        self.answer = answer
        self.calls: list[dict[str, Any]] = []
        self.aio = self
        self.models = self

    async def generate_content(self, **kw: Any) -> Any:
        self.calls.append(kw)
        if isinstance(self.answer, Exception):
            raise self.answer

        class Res:
            text = json.dumps(self.answer() if callable(self.answer) else self.answer, ensure_ascii=False)

        return Res()


class FakeGroq:
    """Stands in for the groq client: Whisper returns `whisper` (or raises it), chat returns `chat` as JSON text."""

    def __init__(self, whisper: Any, chat: Any = None) -> None:
        self.whisper = whisper
        self.chat_answer = chat if chat is not None else {}
        self.counts = {"whisper": 0, "chat": 0}
        outer = self

        class Transcriptions:
            async def create(self, **_kw: Any) -> Any:
                outer.counts["whisper"] += 1
                if isinstance(outer.whisper, Exception):
                    raise outer.whisper
                return outer.whisper

        class Completions:
            async def create(self, **_kw: Any) -> Any:
                outer.counts["chat"] += 1
                if isinstance(outer.chat_answer, Exception):
                    raise outer.chat_answer

                class Msg:
                    content = json.dumps(outer.chat_answer, ensure_ascii=False)

                class Choice:
                    message = Msg()

                class Chat:
                    choices = [Choice()]

                return Chat()

        class Audio:
            transcriptions = Transcriptions()

        class ChatNs:
            completions = Completions()

        self.audio = Audio()
        self.chat = ChatNs()


class FakeClaude:
    """Stands in for AsyncAnthropic: `client.beta.messages.create(**params)` records params and returns `answer`
    as one text block (or raises it); `stop_reason` and `model` as given."""

    def __init__(self, answer: Any, stop_reason: str = "end_turn", model: str = "claude-opus-5-5") -> None:
        self.answer = answer
        self.stop_reason = stop_reason
        self.model = model
        self.calls: list[dict[str, Any]] = []
        self.beta = self
        self.messages = self

    async def create(self, **params: Any) -> Any:
        self.calls.append(params)
        if isinstance(self.answer, Exception):
            raise self.answer
        outer = self

        class Block:
            type = "text"
            text = json.dumps(outer.answer, ensure_ascii=False) if outer.answer is not None else ""

        class Res:
            stop_reason = outer.stop_reason
            model = outer.model
            content = [Block()]

        return Res()


class StatusError(Exception):
    """A provider error carrying an HTTP status, as the SDKs raise them."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status_code = status
