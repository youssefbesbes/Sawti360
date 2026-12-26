"""
Shared test setup.

Pure tests run everywhere. Integration tests (fixtures `pg` and `api`) need a real Postgres where the
user may create databases, never Supabase:

    TEST_DATABASE_URL=postgres://postgres@127.0.0.1:54329/postgres npm run test:api

Each test module then gets its own fresh database: docs/backend/schema.sql applied verbatim, with
small stand-ins for what Supabase provides (auth.users, storage.buckets, the anon and authenticated
roles), filled by the real seed code (scripts/test-seed.ts → scripts/lib/seed-db.ts, i.e. `npm run seed`).
Without TEST_DATABASE_URL those tests are skipped.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import shutil
import subprocess
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sawti_api.env import set_env_for_tests  # noqa: E402

WEB = Path(__file__).resolve().parents[2]
SCHEMA = WEB.parent / "docs" / "backend" / "schema.sql"
TSX = WEB / "node_modules" / "tsx" / "dist" / "cli.mjs"
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
TEST_SEED = "11" * 32  # test-only signing seed (never a real key)
NOUR_EMAIL = "equipe+nour@gmail.com"
LINA_EMAIL = "equipe+lina@gmail.com"
STRANGER_EMAIL = "autre@exemple.tn"

SUPABASE_STANDINS = """
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then create role anon nologin; end if;
  if not exists (select 1 from pg_roles where rolname = 'authenticated') then create role authenticated nologin; end if;
exception when duplicate_object or unique_violation then null; end $$;
create schema if not exists auth;
create table auth.users (
  id uuid primary key,
  email text not null,
  raw_user_meta_data jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);
create schema if not exists storage;
create table storage.buckets (
  id text primary key, name text not null, public boolean not null default false,
  file_size_limit bigint, allowed_mime_types text[]
);
"""


def _with_db(url: str, name: str) -> str:
    base, _, _ = url.rpartition("/")
    return f"{base}/{name}"


async def _connect(url: str):
    import asyncpg

    from sawti_api.db import _init

    conn = await asyncpg.connect(url, statement_cache_size=0)
    await _init(conn)
    return conn


@dataclass
class Pg:
    """A throwaway database, filled with the demo data. Queries run synchronously on their own connection."""

    url: str
    name: str
    nour: str = ""
    lina: str = ""
    stranger: str = ""
    emails: dict[str, str] = field(default_factory=dict)
    seed_summary: dict[str, Any] = field(default_factory=dict)

    @property
    def env(self) -> dict[str, str]:
        return {
            "DATABASE_URL": self.url,
            "SAWTI_SIGNING_SEED": TEST_SEED,
            "DEMO_EMAILS": f"nour={NOUR_EMAIL},lina={LINA_EMAIL}",
            "APP_URL": "https://sawti.test",
        }

    def _run(self, fn):
        async def go():
            conn = await _connect(self.url)
            try:
                return await fn(conn)
            finally:
                await conn.close()

        return asyncio.run(go())

    def rows(self, query: str, *args: Any) -> list[dict[str, Any]]:
        return [dict(r) for r in self._run(lambda c: c.fetch(query, *args))]

    def row(self, query: str, *args: Any) -> dict[str, Any] | None:
        r = self._run(lambda c: c.fetchrow(query, *args))
        return dict(r) if r is not None else None

    def val(self, query: str, *args: Any) -> Any:
        return self._run(lambda c: c.fetchval(query, *args))

    def execute(self, query: str, *args: Any) -> str:
        return self._run(lambda c: c.execute(query, *args))

    def journal(self, project_id: str | None = None) -> list[dict[str, Any]]:
        from sawti_api.audit_log import read_journal

        return self._run(lambda c: read_journal(c, project_id=project_id))

    def create_user(self, email: str, meta: dict[str, str] | None = None) -> str:
        """An auth user: the on_auth_user_created trigger creates the account and its 100 000 jetons."""
        uid = str(uuid.uuid4())
        self.execute("insert into auth.users (id, email, raw_user_meta_data) values ($1::uuid, $2, $3::jsonb)", uid, email, meta or {})
        self.emails[uid] = email
        return uid

    def seed(self) -> dict[str, Any]:
        """Runs the real seed code (npm run seed) on this database; idempotent."""
        node = shutil.which("node")
        if not node or not TSX.exists():
            pytest.skip("Node ou web/node_modules absent (npm install) : données de démonstration impossibles")
        out = subprocess.run(
            [node, str(TSX), "scripts/test-seed.ts"],
            cwd=WEB,
            env={**os.environ, "DATABASE_URL": self.url, "NOUR_ID": self.nour, "LINA_ID": self.lina, "SAWTI_SIGNING_SEED": TEST_SEED},
            capture_output=True,
            timeout=180,
        )
        if out.returncode != 0:
            raise RuntimeError("test-seed.ts : " + out.stderr.decode("utf-8", "replace"))
        return json.loads(out.stdout.decode("utf-8"))


@pytest.fixture(scope="module")
def pg():
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL absent : tests sur base Postgres sautés")
    name = f"sawti_test_{secrets.token_hex(5)}"

    async def create():
        admin = await _connect(TEST_DATABASE_URL)
        try:
            await admin.execute(f"create database {name}")
        finally:
            await admin.close()
        conn = await _connect(_with_db(TEST_DATABASE_URL, name))
        try:
            await conn.execute(SUPABASE_STANDINS)
            await conn.execute(SCHEMA.read_text(encoding="utf-8"))
        finally:
            await conn.close()

    async def drop():
        admin = await _connect(TEST_DATABASE_URL)
        try:
            await admin.execute(f"drop database if exists {name} with (force)")
        finally:
            await admin.close()

    asyncio.run(create())
    db = Pg(url=_with_db(TEST_DATABASE_URL, name), name=name)
    try:
        db.nour = db.create_user(NOUR_EMAIL)
        db.lina = db.create_user(LINA_EMAIL)
        db.stranger = db.create_user(STRANGER_EMAIL, {"name": "Autre Studio"})
        db.seed_summary = db.seed()
        yield db
    finally:
        asyncio.run(drop())


class Mails(list):
    def to(self, address: str) -> list[Any]:
        return [m for m in self if m.to == address]


class MemoryStore:
    """Stands in for Supabase Storage: signed URLs point nowhere, files live in a dict."""

    def __init__(self) -> None:
        self.files: dict[tuple[str, str], tuple[bytes, str]] = {}
        self.signed: list[str] = []

    async def sign_upload(self, bucket: str, path: str) -> dict[str, str]:
        self.signed.append(f"{bucket}/{path}")
        return {"signedUrl": f"https://storage.test/upload/{bucket}/{path}?token=t", "token": "t"}

    async def sign_read(self, bucket: str, path: str, seconds: int = 600) -> str:
        return f"https://storage.test/read/{bucket}/{path}?s={seconds}"

    async def read(self, bucket: str, path: str) -> bytes:
        from sawti_api.errors import ApiError

        if (bucket, path) not in self.files:
            raise ApiError(404, "INTROUVABLE", f"Fichier absent du stockage : {path}")
        return self.files[(bucket, path)][0]

    async def write(self, bucket: str, path: str, data: bytes, content_type: str) -> None:
        self.files[(bucket, path)] = (data, content_type)

    async def remove(self, bucket: str, paths: list[str]) -> None:
        for p in paths:
            self.files.pop((bucket, p), None)


class Api:
    """Calls the FastAPI app in process, as a given account (Bearer test token)."""

    def __init__(self, client, pg: Pg, mails: Mails, store: MemoryStore) -> None:
        self.client = client
        self.pg = pg
        self.mails = mails
        self.store = store

    @staticmethod
    def headers(uid: str | None) -> dict[str, str]:
        return {"authorization": f"Bearer test:{uid}"} if uid else {}

    def get(self, path: str, uid: str | None = None, **kw):
        return self.client.get(f"/api{path}", headers=self.headers(uid), **kw)

    def send(self, method: str, path: str, uid: str | None = None, body: Any = None, **kw):
        return self.client.request(method, f"/api{path}", headers=self.headers(uid), json=body, **kw)

    def post(self, path: str, uid: str | None = None, body: Any = None, **kw):
        return self.send("POST", path, uid, body, **kw)

    def patch(self, path: str, uid: str | None = None, body: Any = None, **kw):
        return self.send("PATCH", path, uid, body, **kw)

    def put(self, path: str, uid: str | None = None, body: Any = None, **kw):
        return self.send("PUT", path, uid, body, **kw)

    def delete(self, path: str, uid: str | None = None, **kw):
        return self.client.request("DELETE", f"/api{path}", headers=self.headers(uid), **kw)


def env_of(request, pg: Pg) -> dict[str, str]:
    """The test database's variables, plus the module's own EXTRA_ENV (e.g. a fake provider key)."""
    return {**pg.env, **getattr(request.module, "EXTRA_ENV", {})}


@pytest.fixture(scope="module")
def api(pg: Pg, request):
    from fastapi.testclient import TestClient

    from sawti_api import auth, jobs, mail, storage
    from sawti_api.jobs import run_job
    from sawti_api.main import app
    from sawti_api.supabase import AuthUser

    async def verifier(token: str):
        uid = token.removeprefix("test:")
        return AuthUser(id=uid, email=pg.emails[uid]) if token.startswith("test:") and uid in pg.emails else None

    mails = Mails()

    async def sender(m) -> bool:
        mails.append(m)
        return True

    async def inline(job_id: str, _request) -> None:
        await run_job(job_id)  # the job finishes before the route answers: deterministic tests

    store = MemoryStore()
    auth.set_verifier_for_tests(verifier)
    mail.set_mail_sender_for_tests(sender)
    storage.set_file_store_for_tests(store)
    jobs.set_background_for_tests(inline)
    set_env_for_tests(env_of(request, pg))
    try:
        with TestClient(app) as client:
            yield Api(client, pg, mails, store)
    finally:
        auth.set_verifier_for_tests(None)
        mail.set_mail_sender_for_tests(None)
        storage.set_file_store_for_tests(None)
        jobs.set_background_for_tests(None)


@pytest.fixture(autouse=True)
def clean_env(request):
    """Tests never see the real keys of web/.env.local; database tests see their test database."""
    from sawti_api.ratelimit import reset_rate_limit_for_tests

    reset_rate_limit_for_tests()
    set_env_for_tests(env_of(request, request.getfixturevalue("pg")) if "pg" in request.fixturenames else {})
    yield
    set_env_for_tests(None)
