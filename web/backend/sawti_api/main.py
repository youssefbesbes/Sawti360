"""
The whole API: one FastAPI application under /api, served by the Vercel Python function (api/index.py)
and, in development, by uvicorn (`npm run dev:api`, proxied by Vite). Contracts: docs/backend/API.md.

Order of the work on each request: `__path` rewrite (Vercel) → auth gate (Supabase access token) →
rate limit on /api/public/* → route. Errors are JSON { error, message } with the same codes as before.
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator, Awaitable, Callable
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response

from . import __version__, ratelimit
from .auth import gate
from .db import close_pools
from .env import load_local_env_files
from .errors import JSON, ApiError, error_response
from .routes import (
    analysis,
    bootstrap,
    characters,
    consents,
    demo,
    dossiers,
    generation,
    health,
    jobs,
    journal,
    licences,
    me,
    notifications,
    owner,
    passports,
    payments,
    projects,
    review,
    tts,
    uploads,
)
from .sign import trust_server_key

log = logging.getLogger("sawti.api")

ROUTERS = [health, tts, demo, me, bootstrap, projects, characters, journal, uploads, jobs, review, analysis,
           licences, payments, consents, dossiers, generation, passports, notifications, owner]


def create_app() -> FastAPI:
    if not os.environ.get("VERCEL"):
        load_local_env_files(Path(__file__).resolve().parents[2])  # web/.env, web/.env.local

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        await close_pools()

    app = FastAPI(title="Sawti 360 API", version=__version__, docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None, lifespan=lifespan)
    # Licences (run_gate) and passports are verified with the server's own key.
    trust_server_key()

    @app.middleware("http")
    async def pipeline(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        # vercel.json rewrites /api/:path* to /api?__path=:path*: put the original path back.
        qp = request.query_params
        if "__path" in qp:
            rest = [(k, v) for k, v in qp.multi_items() if k != "__path"]
            request.scope["path"] = "/api/" + qp["__path"].lstrip("/")
            request.scope["raw_path"] = request.scope["path"].encode()
            request.scope["query_string"] = urlencode(rest).encode()
        try:
            await gate(request)
            if request.url.path.startswith("/api/public/"):
                ratelimit.check(request, 20)
        except ApiError as err:
            return error_response(err)
        response = await call_next(request)
        response.headers.setdefault("cache-control", "no-store")
        return response

    for r in ROUTERS:
        app.include_router(r.router, prefix="/api")

    @app.exception_handler(ApiError)
    async def api_error(_request: Request, err: ApiError) -> Response:
        return error_response(err)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_request: Request, err: StarletteHTTPException) -> Response:
        if err.status_code in (404, 405):
            return JSON({"error": "INTROUVABLE", "message": "Route inconnue."}, 404)
        return JSON({"error": "ERREUR_SERVEUR", "message": str(err.detail)}, err.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, err: RequestValidationError) -> Response:
        return JSON({"error": "REQUETE_INVALIDE", "message": "Requête invalide."}, 400)

    @app.exception_handler(Exception)
    async def unexpected(_request: Request, err: Exception) -> Response:
        log.exception("[api] %s", err)
        return JSON({"error": "ERREUR_SERVEUR", "message": "Erreur inattendue du serveur. Réessayez dans un instant."}, 500)

    return app


app = create_app()
