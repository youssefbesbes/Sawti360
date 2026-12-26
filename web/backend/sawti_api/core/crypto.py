"""
Ed25519 (RFC 8032, deterministic: the same signatures as @noble/ed25519 in the browser).
The demo key is derived from a public seed so anyone can reproduce it; the server signs with
SAWTI_SIGNING_SEED (sawti_api/sign.py) and the browser verifies with VITE_SAWTI_PUBLIC_KEY.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any, Callable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from .canonical import canonical_json, sha256_hex

DEMO_SEED_HEX = sha256_hex("sawti360/demo-platform-key/v1")


@lru_cache(maxsize=16)
def _private(seed_hex: str) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(seed_hex))


@lru_cache(maxsize=16)
def public_key_of(seed_hex: str) -> str:
    return _private(seed_hex).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()


DEMO_PUBLIC_KEY = public_key_of(DEMO_SEED_HEX)


def sign_with(seed_hex: str, message: str) -> str:
    return _private(seed_hex).sign(message.encode("utf-8")).hex()


def sign_text(message: str) -> str:
    """Signed with the public demo key (simulated mode, or a server without SAWTI_SIGNING_SEED)."""
    return sign_with(DEMO_SEED_HEX, message)


def verify_text(message: str, signature_hex: str, public_key_hex: str) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key_hex)).verify(bytes.fromhex(signature_hex), message.encode("utf-8"))
        return True
    except (InvalidSignature, ValueError):
        return False


_trusted: Callable[[], str] = lambda: DEMO_PUBLIC_KEY


def platform_public_key() -> str:
    return _trusted()


def trust_platform_key(key: str | Callable[[], str] | None) -> None:
    """The key licences are verified with: hex, a function read at each check, or None for the demo key."""
    global _trusted
    if callable(key):
        _trusted = key
    elif key and re.fullmatch(r"[0-9a-fA-F]{64}", key):
        k = key.lower()
        _trusted = lambda: k
    else:
        _trusted = lambda: DEMO_PUBLIC_KEY


def license_payload(lic: dict[str, Any]) -> str:
    """Same coverage as crypto.ts licensePayload(): status and revoked_at stay mutable."""
    rest = {k: v for k, v in lic.items() if k not in ("signature", "status", "revoked_at")}
    return canonical_json(rest)


def verify_license(lic: dict[str, Any]) -> bool:
    return bool(lic.get("signature")) and verify_text(license_payload(lic), lic["signature"], platform_public_key())
