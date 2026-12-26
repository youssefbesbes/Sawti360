"""
POST /api/tts and GET /api/tts: the contract of the former api/tts.ts, kept during the transition (simulated
mode and the library samples still call it). It holds the ElevenLabs key and re-runs the consent gate itself,
so calling it directly cannot bypass the Voice Passport or the content filter. The licence registry is the
server's own copy: the browser may only ADD restrictions (a revocation, extra forbidden themes).
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import Response

from ..audio import silent_wav
from ..core.canonical import iso_ms, utc_now
from ..core.catalog import LANGS, MAX_TTS_CHARS, PROJECT, USE_KEYS, seed_licenses, voice_by_id
from ..core.gate import run_gate
from ..core.safety import THEMES
from ..env import env
from ..errors import JSON
from ..sign import public_key_hex, sign_license_server

router = APIRouter()
_registries: dict[str, list[dict[str, Any]]] = {}


def registry() -> list[dict[str, Any]]:
    """Signed with the server's key, the one run_gate verifies with (demo key without SAWTI_SIGNING_SEED)."""
    key = public_key_hex()
    if key not in _registries:
        _registries[key] = [sign_license_server(l) for l in seed_licenses()]
    return _registries[key]


@router.get("/tts")
async def tts_status() -> JSON:
    e = env()
    return JSON({"configured": bool(e.ELEVENLABS_API_KEY), "mock": e.SAWTI_TTS_MOCK, "model": e.models["tts"]})


@router.post("/tts")
async def tts(request: Request) -> Response:
    try:
        body = json.loads(await request.body())
        if not isinstance(body, dict):
            raise ValueError
    except (ValueError, UnicodeDecodeError):
        return JSON({"error": "REQUETE_INVALIDE", "message": "Corps JSON attendu."}, 400)
    voice_id = body.get("voice_id") if isinstance(body.get("voice_id"), str) else ""
    text = body["text"].strip() if isinstance(body.get("text"), str) else ""
    use = body.get("use") if body.get("use") in USE_KEYS else None
    language = body.get("language") if body.get("language") in LANGS else None
    if not voice_id or not text or not use or not language:
        return JSON({"error": "REQUETE_INVALIDE", "message": "voice_id, text, use et language sont obligatoires."}, 400)
    if len(text) > MAX_TTS_CHARS:
        return JSON({"error": "TEXTE_TROP_LONG", "message": f"{MAX_TTS_CHARS} caractères au plus par réplique."}, 413)

    revoked = [x for x in body.get("revoked") or [] if isinstance(x, str)] if isinstance(body.get("revoked"), list) else []
    extra = [x for x in body.get("extra_themes") or [] if isinstance(x, str) and x in THEMES] if isinstance(body.get("extra_themes"), list) else []
    now = utc_now()
    licenses = [
        {**l, "status": "revoked", "revoked_at": iso_ms(now)} if l["license_id"] in revoked and l["status"] != "revoked" else l for l in registry()
    ]
    gate = run_gate(
        {"voice_id": voice_id, "text": text, "use": use, "language": language, "project_id": PROJECT["id"], "requested_by": "api",
         "human_validated": body.get("human_validated") is True},
        licenses, now, extra,
    )
    d = gate["decision"]
    if not d["allowed"]:
        return JSON({"decision": d}, 403)
    voice = voice_by_id(voice_id)
    if not voice:
        return JSON({"decision": {**d, "allowed": False, "reason_code": "VOIX_NON_ENREGISTREE"}}, 403)

    headers = {"cache-control": "no-store", "x-sawti-decision": d["reason_code"], "x-sawti-license": d.get("license_id") or ""}
    e = env()
    if e.SAWTI_TTS_MOCK:
        return Response(silent_wav(0.6), 200, media_type="audio/wav", headers={**headers, "x-sawti-mock": "1"})
    if not e.ELEVENLABS_API_KEY:
        return JSON({"decision": d, "error": "SYNTHESE_NON_CONFIGUREE",
                     "message": "Autorisé par le Passeport de voix, mais la clé ElevenLabs n’est pas configurée sur ce déploiement."}, 503)
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            up = await client.post(
                f"https://api.elevenlabs.io/v1/text-to-speech/{quote(voice['eleven_voice_id'], safe='')}?output_format=mp3_44100_128",
                headers={"xi-api-key": e.ELEVENLABS_API_KEY, "content-type": "application/json", "accept": "audio/mpeg"},
                json={"text": text, "model_id": e.models["tts"], "voice_settings": {"stability": 0.55, "similarity_boost": 0.75}},
            )
    except httpx.HTTPError as err:
        return JSON({"decision": d, "error": "MOTEUR_VOIX_INDISPONIBLE", "message": f"Le moteur de voix ne répond pas ({err})."}, 502)
    if up.status_code >= 400:
        return JSON({"decision": d, "error": "MOTEUR_VOIX_INDISPONIBLE", "message": f"Le moteur de voix a répondu {up.status_code}.", "detail": up.text[:300]}, 502)
    return Response(up.content, 200, media_type="audio/mpeg", headers=headers)
