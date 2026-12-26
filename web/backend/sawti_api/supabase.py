"""
Supabase from the server (secret key), over its REST APIs with httpx:
 - Auth: access-token verification (JWKS signature check for asymmetric keys, otherwise the Auth
   server's /user endpoint), admin magic links and users for the demo accounts;
 - Storage: signed upload and read URLs, server-side reads and writes in the private buckets.
The browser has its own client with the publishable key (src/lib/supabase.ts) and never sees the secret.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import httpx
import jwt

from .env import env
from .errors import ApiError, not_configured


@dataclass
class AuthUser:
    """auth.users.id = accounts.id"""

    id: str
    email: str


class SupabaseError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _base() -> tuple[str, str]:
    e = env()
    if not e.supabase_url or not e.SUPABASE_SECRET_KEY:
        raise not_configured("Supabase (SUPABASE_URL, SUPABASE_SECRET_KEY)")
    return e.supabase_url, e.SUPABASE_SECRET_KEY


def _admin_headers(key: str) -> dict[str, str]:
    # The same headers as supabase-js with the secret key (sb_secret_… or the legacy service_role JWT).
    return {"apikey": key, "authorization": f"Bearer {key}"}


_client: httpx.AsyncClient | None = None
_client_loop: int | None = None


def http() -> httpx.AsyncClient:
    import asyncio

    global _client, _client_loop
    loop = id(asyncio.get_running_loop())
    if _client is None or _client_loop != loop:
        _client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0))
        _client_loop = loop
    return _client


def _error_of(res: httpx.Response) -> SupabaseError:
    try:
        body = res.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    code = str(body.get("error_code") or body.get("code") or body.get("error") or res.status_code)
    message = str(body.get("msg") or body.get("message") or body.get("error_description") or body.get("error") or res.reason_phrase or "réponse vide")
    return SupabaseError(res.status_code, code, message)


# ------------------------------------------------------------------ token verification

_jwks: dict[str, Any] = {"keys": {}, "at": 0.0}
JWKS_TTL_S = 600


async def _jwk(url: str, kid: str) -> Any:
    fresh = time.monotonic() - _jwks["at"] < JWKS_TTL_S
    if not fresh or kid not in _jwks["keys"]:
        res = await http().get(f"{url}/auth/v1/.well-known/jwks.json")
        if res.status_code != 200:
            raise SupabaseError(res.status_code, "jwks", "clés publiques de Supabase Auth illisibles")
        keys = {}
        for k in res.json().get("keys", []):
            try:
                keys[k["kid"]] = jwt.PyJWK(k)
            except (jwt.PyJWKError, KeyError):
                continue
        _jwks.update(keys=keys, at=time.monotonic())
    return _jwks["keys"].get(kid)


def _user_of_claims(claims: dict[str, Any]) -> AuthUser | None:
    if not claims.get("sub"):
        return None
    if claims.get("role") and claims["role"] != "authenticated":
        return None
    return AuthUser(id=str(claims["sub"]), email=str(claims.get("email") or "").lower())


async def verify_access_token(token: str) -> AuthUser | None:
    """
    The connected user, or None when the token is invalid or expired. Projects with asymmetric
    signing keys (ES256/RS256, the Supabase default since 2025) are checked locally against the
    project's JWKS; legacy HS256 tokens are checked by the Auth server itself (GET /auth/v1/user).
    Supabase unreachable → 503, never a silent 401.
    """
    url, key = _base()
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError:
        return None
    alg = header.get("alg")
    kid = header.get("kid")
    try:
        if alg in ("ES256", "RS256", "EdDSA") and kid:
            jwk = await _jwk(url, kid)
            if jwk is not None:
                try:
                    claims = jwt.decode(token, jwk.key, algorithms=[alg], audience="authenticated", issuer=f"{url}/auth/v1", leeway=30)
                except jwt.PyJWTError:
                    return None
                return _user_of_claims(claims)
        res = await http().get(f"{url}/auth/v1/user", headers={"apikey": key, "authorization": f"Bearer {token}"})
    except (httpx.HTTPError, SupabaseError) as e:
        raise ApiError(503, "AUTH_INDISPONIBLE", "Le service de connexion (Supabase Auth) ne répond pas. Réessayez dans un instant.") from e
    if res.status_code in (401, 403):
        return None
    if res.status_code != 200:
        raise ApiError(503, "AUTH_INDISPONIBLE", f"Le service de connexion a répondu {res.status_code}. Réessayez dans un instant.")
    u = res.json()
    if u.get("role") and u["role"] != "authenticated":
        return None
    return AuthUser(id=str(u["id"]), email=str(u.get("email") or "").lower()) if u.get("id") else None


# ------------------------------------------------------------------ admin (demo accounts)


async def admin_magic_link(email: str) -> str:
    """hashed_token of a one-time magic link; the browser exchanges it with verifyOtp({ type: "email" })."""
    url, key = _base()
    res = await http().post(f"{url}/auth/v1/admin/generate_link", headers=_admin_headers(key), json={"type": "magiclink", "email": email})
    if res.status_code != 200:
        raise _error_of(res)
    body = res.json()
    token_hash = body.get("hashed_token") or (body.get("properties") or {}).get("hashed_token")
    if not token_hash:
        raise SupabaseError(502, "reponse_vide", "lien magique sans hashed_token")
    return str(token_hash)


async def admin_find_user(email: str) -> dict[str, Any] | None:
    url, key = _base()
    page = 1
    while page <= 20:
        res = await http().get(f"{url}/auth/v1/admin/users", headers=_admin_headers(key), params={"page": page, "per_page": 200})
        if res.status_code != 200:
            raise _error_of(res)
        users = res.json().get("users", [])
        for u in users:
            if str(u.get("email") or "").lower() == email.lower():
                return u
        if len(users) < 200:
            return None
        page += 1
    return None


async def admin_create_user(email: str, *, password: str | None = None, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    url, key = _base()
    body: dict[str, Any] = {"email": email, "email_confirm": True, "user_metadata": metadata or {}}
    if password:
        body["password"] = password
    res = await http().post(f"{url}/auth/v1/admin/users", headers=_admin_headers(key), json=body)
    if res.status_code not in (200, 201):
        raise _error_of(res)
    return res.json()


async def admin_update_user(user_id: str, attrs: dict[str, Any]) -> dict[str, Any]:
    url, key = _base()
    res = await http().put(f"{url}/auth/v1/admin/users/{user_id}", headers=_admin_headers(key), json=attrs)
    if res.status_code != 200:
        raise _error_of(res)
    return res.json()


# ------------------------------------------------------------------ storage


def _object(bucket: str, path: str) -> str:
    return f"{quote(bucket, safe='')}/{quote(path, safe='/')}"


async def storage_sign_upload(bucket: str, path: str) -> dict[str, str]:
    url, key = _base()
    res = await http().post(f"{url}/storage/v1/object/upload/sign/{_object(bucket, path)}", headers={**_admin_headers(key), "x-upsert": "true"})
    if res.status_code != 200:
        raise _error_of(res)
    rel = res.json().get("url", "")
    signed = f"{url}/storage/v1{rel}"
    token = parse_qs(urlparse(signed).query).get("token", [""])[0]
    if not token:
        raise SupabaseError(502, "reponse_vide", "URL d’envoi sans jeton")
    return {"signedUrl": signed, "token": token}


async def storage_sign_read(bucket: str, path: str, seconds: int) -> str:
    url, key = _base()
    res = await http().post(f"{url}/storage/v1/object/sign/{_object(bucket, path)}", headers=_admin_headers(key), json={"expiresIn": seconds})
    if res.status_code != 200:
        raise _error_of(res)
    rel = res.json().get("signedURL") or res.json().get("signedUrl") or ""
    return f"{url}/storage/v1{rel}"


async def storage_read(bucket: str, path: str) -> bytes:
    url, key = _base()
    res = await http().get(f"{url}/storage/v1/object/{_object(bucket, path)}", headers=_admin_headers(key), timeout=120)
    if res.status_code != 200:
        raise _error_of(res)
    return res.content


async def storage_write(bucket: str, path: str, data: bytes, content_type: str) -> None:
    url, key = _base()
    res = await http().post(
        f"{url}/storage/v1/object/{_object(bucket, path)}",
        headers={**_admin_headers(key), "x-upsert": "true", "content-type": content_type, "cache-control": "max-age=3600"},
        content=data,
        timeout=120,
    )
    if res.status_code not in (200, 201):
        raise _error_of(res)


async def storage_remove(bucket: str, paths: list[str]) -> None:
    if not paths:
        return
    url, key = _base()
    res = await http().request("DELETE", f"{url}/storage/v1/object/{quote(bucket, safe='')}", headers=_admin_headers(key), json={"prefixes": paths})
    if res.status_code not in (200, 204):
        raise _error_of(res)
