"""
A2 · sign-in: demo session, Supabase token verification, accounts (port of web/server/session.test.ts,
plus the auth fix). Supabase is replaced at the HTTP level (httpx.MockTransport), so the real request
code of sawti_api/supabase.py runs.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Callable

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from helpers import subset
from sawti_api import supabase
from sawti_api.auth import set_verifier_for_tests
from sawti_api.env import set_env_for_tests
from sawti_api.main import app
from sawti_api.ratelimit import route_key, take
from sawti_api.supabase import AuthUser, verify_access_token

SB = "https://projet.supabase.co"
DEMO = {"DEMO_EMAILS": "nour=equipe+nour@gmail.com,lina=equipe+lina@gmail.com", "SUPABASE_URL": SB, "SUPABASE_SECRET_KEY": "sb_secret_test", "DEMO_PASSWORD": "demo-sawti-2026"}

Handler = Callable[[httpx.Request], httpx.Response]


class FakeSupabase:
    """Records the calls; answers with `handler`."""

    def __init__(self, handler: Handler) -> None:
        self.handler = handler
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        return self.handler(request)

    def paths(self) -> list[str]:
        return [f"{r.method} {r.url.path}" for r in self.calls]


@pytest.fixture
def fake(monkeypatch):
    """fake(handler) → FakeSupabase used by every Supabase call of this test."""

    def install(handler: Handler) -> FakeSupabase:
        f = FakeSupabase(handler)
        client = httpx.AsyncClient(transport=httpx.MockTransport(f))
        monkeypatch.setattr(supabase, "http", lambda: client)
        return f

    return install


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def demo(client, account: str, ip: str | None = None):
    return client.post("/api/demo/session", json={"account": account}, headers={"x-forwarded-for": ip} if ip else {})


def magic_link_ok(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/auth/v1/admin/generate_link":
        return httpx.Response(200, json={"properties": {"hashed_token": "hash-de-test"}, "user": {}})
    return httpx.Response(500)


# ------------------------------------------------------------------ demo session


def test_demo_opens_only_the_accounts_listed_in_demo_emails(client, fake):
    set_env_for_tests(DEMO)
    f = fake(magic_link_ok)
    ok = demo(client, "Nour")
    assert ok.status_code == 200
    assert ok.json() == {"token_hash": "hash-de-test", "email": "equipe+nour@gmail.com"}
    call = f.calls[0]
    assert call.headers["apikey"] == "sb_secret_test" and call.headers["authorization"] == "Bearer sb_secret_test"
    assert json.loads(call.content) == {"type": "magiclink", "email": "equipe+nour@gmail.com"}
    assert demo(client, "admin").status_code == 404
    bad = demo(client, "a b")
    assert bad.status_code == 400 and bad.json()["error"] == "REQUETE_INVALIDE"
    assert f.paths() == ["POST /auth/v1/admin/generate_link"]


def test_demo_user_missing_from_auth_is_created_confirmed_then_the_link_is_issued(client, fake):
    set_env_for_tests(DEMO)
    created: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        p = request.url.path
        if p == "/auth/v1/admin/generate_link":
            if not created:
                return httpx.Response(404, json={"code": 404, "error_code": "user_not_found", "msg": "User with this email not found"})
            return httpx.Response(200, json={"properties": {"hashed_token": "hash-apres-creation"}})
        if p == "/auth/v1/admin/users" and request.method == "GET":
            return httpx.Response(200, json={"users": [{"id": "x", "email": "autre@exemple.tn"}]})
        if p == "/auth/v1/admin/users" and request.method == "POST":
            created.append(json.loads(request.content))
            return httpx.Response(200, json={"id": str(uuid.uuid4()), "email": created[-1]["email"]})
        return httpx.Response(500)

    f = fake(handler)
    r = demo(client, "lina")
    assert r.status_code == 200, r.json()
    assert r.json() == {"token_hash": "hash-apres-creation", "email": "equipe+lina@gmail.com"}
    assert f.paths() == ["POST /auth/v1/admin/generate_link", "GET /auth/v1/admin/users", "POST /auth/v1/admin/users", "POST /auth/v1/admin/generate_link"]
    assert subset(created[0], {"email": "equipe+lina@gmail.com", "email_confirm": True, "password": "demo-sawti-2026", "user_metadata": {"demo": True}})


def test_demo_with_a_secret_key_refused_by_supabase_says_so_503(client, fake):
    set_env_for_tests(DEMO)
    fake(lambda _r: httpx.Response(401, json={"message": "Invalid API key"}))
    r = demo(client, "nour")
    assert r.status_code == 503
    assert r.json()["error"] == "NON_CONFIGURE"
    assert "SUPABASE_SECRET_KEY" in r.json()["message"]


def test_demo_other_auth_refusal_keeps_supabases_detail_502(client, fake):
    set_env_for_tests(DEMO)
    fake(lambda _r: httpx.Response(422, json={"msg": "Email address is invalid"}))
    r = demo(client, "nour")
    assert r.status_code == 502
    assert r.json()["error"] == "AUTH_INDISPONIBLE"
    assert "Email address is invalid" in r.json()["message"]


def test_demo_with_supabase_unreachable_502_did_not_answer(client, fake):
    set_env_for_tests(DEMO)

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connexion refusée", request=request)

    fake(down)
    r = demo(client, "nour")
    assert r.status_code == 502
    assert r.json() == {"error": "AUTH_INDISPONIBLE", "message": "Le service de connexion n’a pas répondu. Réessayez."}


def test_demo_without_supabase_configured_503_not_configured(client):
    set_env_for_tests({"DEMO_EMAILS": DEMO["DEMO_EMAILS"]})
    r = demo(client, "lina")
    assert r.status_code == 503
    assert r.json()["error"] == "NON_CONFIGURE"


def test_public_routes_allow_20_requests_per_minute_and_address(client, fake):
    set_env_for_tests(DEMO)
    fake(magic_link_ok)
    for _ in range(20):
        assert demo(client, "nour", "10.0.0.9").status_code == 200
    r = demo(client, "nour", "10.0.0.9")
    assert r.status_code == 429 and r.json()["error"] == "TROP_DE_REQUETES"
    assert demo(client, "nour", "10.0.0.10").status_code == 200


def test_rate_limit_key_ignores_tokens_and_ids():
    assert route_key("GET", "/api/public/consents/0123456789abcdef0123456789abcdef") == "GET /api/public/consents/:id"
    assert route_key("GET", "/api/public/passports/S360-ABCD-EFGH") == "GET /api/public/passports/:id"
    assert take("k", 1, 0) is True
    assert take("k", 1, 10) is False
    assert take("k", 1, 60_000) is True


def test_me_without_a_database_is_a_readable_503(client):
    set_env_for_tests({})

    async def anyone(_tok: str):
        return AuthUser(id="00000000-0000-0000-0000-000000000001", email="a@b.c")

    set_verifier_for_tests(anyone)
    try:
        r = client.get("/api/me", headers={"authorization": "Bearer x"})
    finally:
        set_verifier_for_tests(None)
    assert r.status_code == 503
    assert "DATABASE_URL" in r.json()["message"]


# ------------------------------------------------------------------ access tokens


@pytest.fixture
def es256():
    key = ec.generate_private_key(ec.SECP256R1())
    jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid="cle-1", alg="ES256", use="sig")
    supabase._jwks.update(keys={}, at=0.0)
    yield key, jwk
    supabase._jwks.update(keys={}, at=0.0)


def token(key, *, kid="cle-1", **claims) -> str:
    now = int(time.time())
    body = {"sub": "4b1c0d2e-0000-4000-8000-000000000001", "email": "Nour@Exemple.tn", "role": "authenticated", "aud": "authenticated", "iss": f"{SB}/auth/v1", "iat": now, "exp": now + 3600, **claims}
    return jwt.encode(body, key, algorithm="ES256", headers={"kid": kid})


def run(coro):
    import asyncio

    return asyncio.run(coro)


def test_es256_token_checked_locally_against_the_projects_jwks(fake, es256):
    key, jwk = es256
    set_env_for_tests(DEMO)
    f = fake(lambda r: httpx.Response(200, json={"keys": [jwk]}) if r.url.path == "/auth/v1/.well-known/jwks.json" else httpx.Response(500))
    user = run(verify_access_token(token(key)))
    assert user == AuthUser(id="4b1c0d2e-0000-4000-8000-000000000001", email="nour@exemple.tn")
    assert f.paths() == ["GET /auth/v1/.well-known/jwks.json"]
    # Expired, wrong audience, wrong issuer, service role, or signed by another key → not signed in.
    assert run(verify_access_token(token(key, exp=int(time.time()) - 120))) is None
    assert run(verify_access_token(token(key, aud="autre"))) is None
    assert run(verify_access_token(token(key, iss="https://ailleurs.supabase.co/auth/v1"))) is None
    assert run(verify_access_token(token(key, role="service_role"))) is None
    other = ec.generate_private_key(ec.SECP256R1())
    assert run(verify_access_token(token(other))) is None
    assert run(verify_access_token("pas-un-jeton")) is None


def test_hs256_token_is_checked_by_the_auth_server(fake):
    set_env_for_tests(DEMO)
    legacy = jwt.encode({"sub": "u1", "role": "authenticated"}, "secret-legacy-de-test-assez-long-32o", algorithm="HS256")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/v1/user":
            if request.headers["authorization"] == f"Bearer {legacy}":
                return httpx.Response(200, json={"id": "u1", "email": "Lina@Exemple.tn", "role": "authenticated"})
            return httpx.Response(401, json={"msg": "invalid JWT"})
        return httpx.Response(500)

    f = fake(handler)
    assert run(verify_access_token(legacy)) == AuthUser(id="u1", email="lina@exemple.tn")
    assert f.calls[0].headers["apikey"] == "sb_secret_test"
    forged = jwt.encode({"sub": "u1", "role": "authenticated"}, "autre-secret-de-test-assez-long-32o", algorithm="HS256")
    assert run(verify_access_token(forged)) is None


def test_auth_server_unreachable_is_503_never_a_silent_401(client, fake):
    set_env_for_tests(DEMO)

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("délai dépassé", request=request)

    fake(down)
    legacy = jwt.encode({"sub": "u1"}, "secret-legacy-de-test-assez-long-32o", algorithm="HS256")
    r = client.get("/api/me", headers={"authorization": f"Bearer {legacy}"})
    assert r.status_code == 503
    assert r.json()["error"] == "AUTH_INDISPONIBLE"


def test_protected_route_without_or_with_a_bad_token_is_401(client, fake):
    set_env_for_tests(DEMO)
    fake(lambda _r: httpx.Response(401, json={"msg": "invalid JWT"}))
    assert client.get("/api/me").json()["error"] == "NON_CONNECTE"
    r = client.get("/api/me", headers={"authorization": "Bearer " + jwt.encode({"sub": "u"}, "x" * 32, algorithm="HS256")})
    assert r.status_code == 401


# ------------------------------------------------------------------ accounts on Postgres (schema.sql)


def test_signup_trigger_creates_the_account_and_100000_tokens(api, pg):
    uid = pg.create_user("studio@exemple.tn", {"name": "Studio Hkeyet", "org": "Sfax"})
    r = api.get("/me", uid)
    assert r.status_code == 200
    assert r.json() == {"id": uid, "name": "Studio Hkeyet", "email": "studio@exemple.tn", "org": "Sfax", "initials": "SH", "plan": "createur", "isDemo": False, "demoKey": None, "balance": 100000}


def test_patch_me_updates_name_initials_and_org(api, pg):
    r = api.patch("/me", pg.nour, {"name": "Nour Films", "org": "Studio de création · Tunis"})
    assert r.status_code == 200
    assert subset(r.json(), {"name": "Nour Films", "initials": "NF", "org": "Studio de création · Tunis", "isDemo": True, "demoKey": "nour"})
    assert api.patch("/me", pg.nour, {"plan": "studio"}).status_code == 400


def test_a_missing_account_row_is_recreated_with_its_tokens(api, pg):
    uid = pg.create_user("perdu@exemple.tn")
    pg.execute("delete from public.accounts where id = $1::uuid", uid)
    r = api.get("/me", uid)
    assert r.status_code == 200
    assert subset(r.json(), {"name": "perdu", "balance": 100000})
