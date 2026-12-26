"""
Server environment, read once. A missing or malformed variable never crashes the API: the matching
provider is reported as null by GET /api/health and the routes that need it answer 503 NON_CONFIGURE.
Secrets live only in Vercel and in web/.env.local (ignored by git), never in the repository.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

DEFAULT_MODELS = {
    "groqAsr": "whisper-large-v3",
    "groqLlm": "openai/gpt-oss-120b",
    "gemini": "gemini-3.8-flash",
    "claude": "claude-opus-5-5",
    "tts": "eleven_multilingual_v2",
}


def _text(v: str | None) -> str | None:
    v = (v or "").strip()
    return v or None


def _http_url(v: str | None) -> str | None:
    v = (v or "").strip()
    return v.rstrip("/") if re.fullmatch(r"https?://\S+", v) else None


def _hex64(v: str | None) -> str | None:
    v = (v or "").strip()
    return v.lower() if re.fullmatch(r"[0-9a-fA-F]{64}", v) else None


def _flag(v: str | None) -> bool:
    v = (v or "").strip()
    return v == "1" or v.lower() == "true"


def _port(v: str | None) -> int | None:
    try:
        n = int(float((v or "").strip()))
    except ValueError:
        return None
    return n if 1 <= n <= 65535 else None


def parse_demo_emails(value: str | None) -> dict[str, str]:
    """`nour=a@b.c,lina=d@e.f` → {"nour": "a@b.c", "lina": "d@e.f"} (malformed pairs are ignored)."""
    out: dict[str, str] = {}
    for pair in (value or "").split(","):
        parts = [p.strip() for p in pair.split("=")]
        if len(parts) < 2:
            continue
        key, email = parts[0], parts[1]
        if key and email and re.fullmatch(r"[a-z0-9_-]+", key, re.I) and re.fullmatch(r"[^\s@]+@[^\s@]+", email):
            out[key.lower()] = email.lower()
    return out


@dataclass
class Env:
    VERCEL: bool = False
    VERCEL_ENV: str | None = None
    VERCEL_URL: str | None = None
    APP_URL: str | None = None
    SUPABASE_URL: str | None = None
    SUPABASE_SECRET_KEY: str | None = None
    DATABASE_URL: str | None = None
    SAWTI_SIGNING_SEED: str | None = None
    GROQ_API_KEY: str | None = None
    GEMINI_API_KEY: str | None = None
    ANTHROPIC_API_KEY: str | None = None
    ELEVENLABS_API_KEY: str | None = None
    SAWTI_TTS_MOCK: bool = False
    SMTP_HOST: str | None = None
    SMTP_PORT: int | None = None
    SMTP_USER: str | None = None
    SMTP_PASS: str | None = None
    MAIL_FROM: str | None = None
    DEMO_PASSWORD: str | None = None
    VERCEL_AUTOMATION_BYPASS_SECRET: str | None = None
    DB_POOL_MAX: int = 3
    app_url: str = "http://localhost:5173"
    supabase_url: str | None = None
    demo_emails: dict[str, str] = field(default_factory=dict)
    is_production: bool = False
    models: dict[str, str | None] = field(default_factory=dict)


def read_env(src: Mapping[str, str | None]) -> Env:
    g = src.get
    vercel_env = _text(g("VERCEL_ENV"))
    vercel_url = _text(g("VERCEL_URL"))
    app_url = _http_url(g("APP_URL"))
    is_production = vercel_env == "production"
    gemini_dev = _text(g("GEMINI_MODEL_DEV"))
    db_url = (g("DATABASE_URL") or "").strip()
    supabase_url = _http_url(g("SUPABASE_URL")) or _http_url(g("VITE_SUPABASE_URL"))
    return Env(
        VERCEL=bool(_text(g("VERCEL"))),
        VERCEL_ENV=vercel_env,
        VERCEL_URL=vercel_url,
        APP_URL=app_url,
        SUPABASE_URL=supabase_url,
        SUPABASE_SECRET_KEY=_text(g("SUPABASE_SECRET_KEY")),
        DATABASE_URL=db_url if re.match(r"postgres(ql)?://", db_url) else None,
        SAWTI_SIGNING_SEED=_hex64(g("SAWTI_SIGNING_SEED")),
        GROQ_API_KEY=_text(g("GROQ_API_KEY")),
        GEMINI_API_KEY=_text(g("GEMINI_API_KEY")),
        ANTHROPIC_API_KEY=_text(g("ANTHROPIC_API_KEY")),
        ELEVENLABS_API_KEY=_text(g("ELEVENLABS_API_KEY")),
        SAWTI_TTS_MOCK=_flag(g("SAWTI_TTS_MOCK")),
        SMTP_HOST=_text(g("SMTP_HOST")),
        SMTP_PORT=_port(g("SMTP_PORT")),
        SMTP_USER=_text(g("SMTP_USER")),
        SMTP_PASS=_text(g("SMTP_PASS")),
        MAIL_FROM=_text(g("MAIL_FROM")),
        DEMO_PASSWORD=_text(g("DEMO_PASSWORD")),
        VERCEL_AUTOMATION_BYPASS_SECRET=_text(g("VERCEL_AUTOMATION_BYPASS_SECRET")),
        DB_POOL_MAX=_port(g("DB_POOL_MAX")) or 3,
        app_url=app_url or (f"https://{vercel_url}" if vercel_url else "http://localhost:5173"),
        supabase_url=supabase_url,
        demo_emails=parse_demo_emails(g("DEMO_EMAILS")),
        is_production=is_production,
        models={
            "groqAsr": _text(g("GROQ_ASR_MODEL")) or DEFAULT_MODELS["groqAsr"],
            "groqLlm": _text(g("GROQ_LLM_MODEL")) or DEFAULT_MODELS["groqLlm"],
            "gemini": (gemini_dev if not is_production and gemini_dev else None) or _text(g("GEMINI_MODEL")) or DEFAULT_MODELS["gemini"],
            "geminiAsr": _text(g("GEMINI_ASR_MODEL")),
            "claude": _text(g("CLAUDE_MODEL")) or DEFAULT_MODELS["claude"],
            "tts": _text(g("TTS_MODEL")) or DEFAULT_MODELS["tts"],
        },
    )


_cached: Env | None = None


def env() -> Env:
    """The environment of this instance (read on first use, then cached)."""
    global _cached
    if _cached is None:
        _cached = read_env(os.environ)
    return _cached


def set_env_for_tests(src: Mapping[str, str | None] | None) -> None:
    global _cached
    _cached = read_env(src) if src is not None else None


def load_local_env_files(root: Path) -> None:
    """Development only: web/.env then web/.env.local into os.environ (real variables win). Never on Vercel."""
    if os.environ.get("VERCEL"):
        return
    for name in (".env", ".env.local"):
        path = root / name
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip().removeprefix("export ").strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            if key and key not in os.environ:
                os.environ[key] = value


def providers_of(e: Env) -> dict[str, object]:
    """What GET /api/health reports: the model really used by each task, or None when no key is set."""
    groq = bool(e.GROQ_API_KEY)
    gemini = bool(e.GEMINI_API_KEY)
    claude = bool(e.ANTHROPIC_API_KEY)
    m = e.models
    writer = m["geminiAsr"] or m["gemini"]
    if gemini:
        asr: str | None = f"{writer}, bornes {m['groqAsr']} (Groq)" if groq else writer
    else:
        asr = f"{m['groqAsr']} (Groq)" if groq else None
    return {
        "asr": asr,
        "llm1": m["gemini"] if gemini else (f"{m['groqLlm']} (Groq, texte seul)" if groq else None),
        "llm2": m["claude"] if claude else (f"{m['groqLlm']} (Groq)" if groq else None),
        "dossier": m["gemini"] if gemini else (m["claude"] if claude else None),
        "tts": m["tts"] if e.ELEVENLABS_API_KEY else None,
        "ttsMock": e.SAWTI_TTS_MOCK,
        "mail": bool(e.SMTP_HOST and e.SMTP_USER and e.SMTP_PASS),
    }


def services_of(e: Env) -> dict[str, bool]:
    """Infrastructure the back-end needs before any route can run for real."""
    return {
        "database": bool(e.DATABASE_URL),
        "auth": bool(e.supabase_url and e.SUPABASE_SECRET_KEY),
        "storage": bool(e.supabase_url and e.SUPABASE_SECRET_KEY),
        "signing": bool(e.SAWTI_SIGNING_SEED),
    }
