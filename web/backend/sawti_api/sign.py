"""
Platform signing key (Ed25519). The secret seed lives in SAWTI_SIGNING_SEED (server only, made by
`python -m scripts.keys`); the browser receives the public key (VITE_SAWTI_PUBLIC_KEY, and GET /api/health).
Without a seed, the public demo key of core/crypto.py is used (development and simulated mode).
"""

from __future__ import annotations

from typing import Any

from .core.crypto import DEMO_PUBLIC_KEY, license_payload, public_key_of, sign_text, sign_with, trust_platform_key
from .core.passport import passport_payload
from .env import env


def public_key_hex(seed: str | None = None, *, use_env: bool = True) -> str:
    seed = seed if seed is not None or not use_env else env().SAWTI_SIGNING_SEED
    return public_key_of(seed) if seed else DEMO_PUBLIC_KEY


def trust_server_key() -> None:
    """The server verifies licences with its own key (read at each check: tests change the env)."""
    trust_platform_key(lambda: public_key_hex())


def sign_text_server(message: str) -> str:
    seed = env().SAWTI_SIGNING_SEED
    return sign_with(seed, message) if seed else sign_text(message)


def sign_license_server(lic: dict[str, Any]) -> dict[str, Any]:
    """A licence signed by the platform (status and revoked_at stay outside the signature)."""
    return {**lic, "signature": sign_text_server(license_payload(lic))}


def sign_passport_server(p: dict[str, Any]) -> dict[str, Any]:
    """A Passeport 360° signed by the platform: every field but the signature is covered."""
    return {**p, "signature": {"algorithme": "Ed25519", "cle_publique": public_key_hex(), "valeur": sign_text_server(passport_payload(p))}}
