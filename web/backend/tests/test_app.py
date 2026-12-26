"""A1 · API skeleton, configuration and structure guards (port of web/server/app.test.ts)."""

from __future__ import annotations

import ast
import importlib.util
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sawti_api.auth import set_verifier_for_tests
from sawti_api.env import parse_demo_emails, providers_of, read_env, set_env_for_tests
from sawti_api.main import app
from sawti_api.supabase import AuthUser

WEB = Path(__file__).resolve().parents[2]
client = TestClient(app)


def test_health_answers_without_any_key_providers_null():
    set_env_for_tests({})
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["ok"] is True and body["backend"] is True
    assert body["providers"] == {"asr": None, "llm1": None, "llm2": None, "dossier": None, "tts": None, "ttsMock": False, "mail": False}
    assert re.fullmatch(r"[0-9a-f]{64}", body["publicKey"])
    assert body["services"] == {"database": False, "auth": False, "storage": False, "signing": False}


def test_health_names_the_models_actually_configured():
    set_env_for_tests({"GROQ_API_KEY": "k", "GEMINI_API_KEY": "k", "ELEVENLABS_API_KEY": "k", "SMTP_HOST": "h", "SMTP_USER": "u", "SMTP_PASS": "p", "SAWTI_SIGNING_SEED": "1" * 64})
    body = client.get("/api/health").json()
    assert body["providers"] == {
        "asr": "gemini-3.8-flash, bornes whisper-large-v3 (Groq)",
        "llm1": "gemini-3.8-flash",
        "llm2": "openai/gpt-oss-120b (Groq)",
        "dossier": "gemini-3.8-flash",
        "tts": "eleven_multilingual_v2",
        "ttsMock": False,
        "mail": True,
    }
    assert body["services"]["signing"] is True


def test_llm2_and_dossier_fallback_chain_claude_when_its_key_exists():
    p = providers_of(read_env({"ANTHROPIC_API_KEY": "k", "CLAUDE_MODEL": "claude-haiku-5-5"}))
    assert p["llm2"] == "claude-haiku-5-5"
    assert p["dossier"] == "claude-haiku-5-5"
    assert p["llm1"] is None


def test_gemini_development_model_outside_production_only():
    dev = read_env({"GEMINI_API_KEY": "k", "GEMINI_MODEL_DEV": "gemini-3.5-flash-lite"})
    prod = read_env({"GEMINI_API_KEY": "k", "GEMINI_MODEL_DEV": "gemini-3.5-flash-lite", "VERCEL_ENV": "production"})
    assert dev.models["gemini"] == "gemini-3.5-flash-lite"
    assert prod.models["gemini"] == "gemini-3.8-flash"


def test_a_malformed_variable_does_not_stop_the_api_from_starting():
    e = read_env({"DATABASE_URL": "pas une url", "SAWTI_SIGNING_SEED": "court", "SMTP_PORT": "abc", "APP_URL": "ftp://x"})
    assert e.DATABASE_URL is None
    assert e.SAWTI_SIGNING_SEED is None
    assert e.SMTP_PORT is None
    assert e.app_url == "http://localhost:5173"


def test_demo_emails_is_read_as_a_table():
    assert parse_demo_emails("nour=Equipe+Nour@gmail.com, lina = equipe+lina@gmail.com,bad,=x@y.z") == {"nour": "equipe+nour@gmail.com", "lina": "equipe+lina@gmail.com"}


def test_protected_route_without_token_is_401_json_not_the_html_page():
    r = client.get("/api/projects/x")
    assert r.status_code == 401
    assert "application/json" in r.headers["content-type"]
    assert r.json() == {"error": "NON_CONNECTE", "message": "Connexion requise."}


def test_token_refused_401_valid_token_reaches_routing_404_json():
    async def verifier(t: str):
        return AuthUser(id="00000000-0000-0000-0000-000000000001", email="a@b.c") if t == "bon" else None

    set_verifier_for_tests(verifier)
    try:
        assert client.get("/api/projects/x", headers={"authorization": "Bearer mauvais"}).status_code == 401
        good = client.get("/api/route-inconnue", headers={"authorization": "Bearer bon"})
        assert good.status_code == 404
        assert good.json()["error"] == "INTROUVABLE"
    finally:
        set_verifier_for_tests(None)


def test_vercel_rewrite_api_path_is_given_back_to_the_router():
    r = client.get("/api", params={"__path": "health"})
    assert r.status_code == 200 and r.json()["backend"] is True
    # Query parameters of the original request survive the rewrite: ?since=hier reaches the route's validation.
    async def verifier(_t: str):
        return AuthUser(id="00000000-0000-0000-0000-000000000001", email="a@b.c")

    set_verifier_for_tests(verifier)
    try:
        r = client.get("/api?__path=notifications&since=hier", headers={"authorization": "Bearer x"})
    finally:
        set_verifier_for_tests(None)
    assert r.status_code == 400 and r.json()["error"] == "REQUETE_INVALIDE"
    assert client.get("/api?__path=").status_code == 401  # the bare /api is a protected path, like any unknown one


def test_tts_keeps_its_contract_refusing_the_theme_lina_forbids():
    set_env_for_tests({})
    r = client.post("/api/tts", json={"voice_id": "v_lina", "text": "Votez pour notre parti aux élections.", "use": "doublage_film", "language": "fr", "human_validated": True})
    assert r.status_code == 403
    assert r.json()["decision"]["reason_code"] == "THEME_INTERDIT_PAR_TITULAIRE"
    assert client.get("/api/tts").json() == {"configured": False, "mock": False, "model": "eleven_multilingual_v2"}


def test_tts_in_test_mode_returns_flagged_wav_audio():
    set_env_for_tests({"SAWTI_TTS_MOCK": "1"})
    r = client.post("/api/tts", json={"voice_id": "v_lina", "text": "Je t’attends devant la maison.", "use": "doublage_film", "language": "fr", "human_validated": True})
    assert r.status_code == 200
    assert r.headers["x-sawti-mock"] == "1"
    assert r.headers["content-type"] == "audio/wav"


# ------------------------------------------------------------------ structure guards


def test_vercel_entry_point_exposes_the_fastapi_app():
    spec = importlib.util.spec_from_file_location("vercel_entry", WEB / "api" / "index.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.app is app
    cfg = json.loads((WEB / "vercel.json").read_text(encoding="utf-8"))
    assert "api/index.py" in cfg["functions"]
    assert {"source": "/api/:path*", "destination": "/api?__path=:path*"} in cfg["rewrites"]


def test_every_backend_dependency_is_in_requirements_txt():
    """Vercel installs web/requirements.txt only: a third-party import missing there crashes the function."""
    reqs = {re.split(r"[<>=\[ ]", line.strip(), maxsplit=1)[0].lower().replace("_", "-") for line in (WEB / "requirements.txt").read_text().splitlines() if line.strip() and not line.startswith("#")}
    names = {"jwt": "pyjwt", "google": "google-genai"}
    stdlib = set(__import__("sys").stdlib_module_names)
    missing = set()
    for f in (WEB / "backend" / "sawti_api").rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module] if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module else []
            for m in mods:
                top = m.split(".")[0]
                if top in stdlib or top == "sawti_api":
                    continue
                if names.get(top, top).lower().replace("_", "-") not in reqs:
                    missing.add(f"{f.name}: {top}")
    assert missing == set()


def test_the_browser_never_imports_server_code():
    offenders = [
        str(f.relative_to(WEB))
        for f in (WEB / "src").rglob("*.ts*")
        if not f.name.endswith(".test.ts") and re.search(r"""from\s+["'][./]*(backend|server)/""", f.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_api_docs_open_locally_but_not_on_vercel():
    from fastapi.testclient import TestClient

    from sawti_api.env import set_env_for_tests
    from sawti_api.main import app

    c = TestClient(app)
    set_env_for_tests({})
    assert c.get("/api/docs").status_code == 200
    assert c.get("/api/openapi.json").status_code == 200
    set_env_for_tests({"VERCEL": "1"})
    assert c.get("/api/docs").status_code == 401
    assert c.get("/api/openapi.json").status_code == 401
    set_env_for_tests({})
