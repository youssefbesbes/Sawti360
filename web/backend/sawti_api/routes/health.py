"""GET /api/health (public): what this deployment has configured, for the labels Réel / Simulé."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from ..env import Env, env, providers_of, services_of
from ..errors import JSON
from ..sign import public_key_hex

router = APIRouter()


def health_of(e: Env) -> dict[str, Any]:
    return {"ok": True, "backend": True, "publicKey": public_key_hex(e.SAWTI_SIGNING_SEED), "providers": providers_of(e), "services": services_of(e)}


@router.get("/health")
async def health() -> JSON:
    return JSON(health_of(env()))
