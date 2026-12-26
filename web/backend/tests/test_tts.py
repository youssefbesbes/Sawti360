"""The server-side checks of /api/tts (formerly in src/core/core.test.ts): the gate runs even when called directly."""

import os

os.environ["VERCEL"] = "1"  # do not load web/.env.local in tests

from fastapi.testclient import TestClient  # noqa: E402

from sawti_api.main import app  # noqa: E402

client = TestClient(app)
OK = {"voice_id": "v_lina", "text": "Je t’attends devant la maison.", "use": "doublage_film", "language": "fr", "human_validated": True}


def call(body):
    return client.post("/api/tts", json=body)


def test_refuses_without_human_validation():
    r = call({**OK, "human_validated": False})
    assert r.status_code == 403
    assert r.json()["decision"]["reason_code"] == "VALIDATION_HUMAINE_MANQUANTE"


def test_refuses_a_voice_revoked_in_the_browser():
    assert call({**OK, "revoked": ["VL-2026-0001"]}).json()["decision"]["reason_code"] == "LICENCE_REVOQUEE"


def test_refuses_hate_server_side():
    assert call({**OK, "voice_id": "v_neutre", "text": "Sale noir"}).json()["decision"]["reason_code"] == "CONTENU_INTERDIT"


def test_without_key_allowed_but_not_configured():
    r = call(OK)
    assert r.status_code == 503
    assert r.json()["error"] == "SYNTHESE_NON_CONFIGUREE"


def test_health_and_auth_gate():
    assert client.get("/api/health").json()["ok"] is True
    assert client.get("/api", params={"__path": "health"}).status_code == 200
    r = client.get("/api/bootstrap")
    assert r.status_code == 401 and r.json()["error"] == "NON_CONNECTE"
    assert client.get("/api/public/inconnu").json() == {"error": "INTROUVABLE", "message": "Route inconnue."}
