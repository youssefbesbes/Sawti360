"""
Files (Supabase Storage, private buckets). Nothing heavy goes through Vercel (4.5 MB per request):
the server checks type, size and ownership, then hands out a signed upload URL (valid 2 h);
reads use signed URLs valid 10 minutes, or a server-side download for the AI calls.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

import httpx

from . import supabase as sb
from .core.canonical import epoch_ms, utc_now
from .errors import ApiError, bad_request

Bucket = Literal["media", "dossiers", "samples"]
UploadKind = Literal["audio", "frame", "original", "dossier", "sample"]


class FileStore(Protocol):
    async def sign_upload(self, bucket: str, path: str) -> dict[str, str]: ...
    async def sign_read(self, bucket: str, path: str, seconds: int = 600) -> str: ...
    async def read(self, bucket: str, path: str) -> bytes: ...
    async def write(self, bucket: str, path: str, data: bytes, content_type: str) -> None: ...
    async def remove(self, bucket: str, paths: list[str]) -> None: ...


def _unavailable(message: str) -> ApiError:
    return ApiError(502, "STOCKAGE_INDISPONIBLE", message)


class SupabaseStore:
    async def sign_upload(self, bucket: str, path: str) -> dict[str, str]:
        try:
            return await sb.storage_sign_upload(bucket, path)
        except sb.SupabaseError as e:
            raise _unavailable(f"Le stockage n’a pas délivré d’URL d’envoi ({e.message}).") from e
        except httpx.HTTPError as e:
            raise _unavailable("Le stockage n’a pas répondu.") from e

    async def sign_read(self, bucket: str, path: str, seconds: int = 600) -> str:
        try:
            return await sb.storage_sign_read(bucket, path, seconds)
        except sb.SupabaseError as e:
            raise _unavailable(f"Fichier illisible dans le stockage ({e.message}).") from e
        except httpx.HTTPError as e:
            raise _unavailable("Le stockage n’a pas répondu.") from e

    async def read(self, bucket: str, path: str) -> bytes:
        try:
            return await sb.storage_read(bucket, path)
        except sb.SupabaseError as e:
            raise ApiError(404, "INTROUVABLE", f"Fichier absent du stockage : {path}") from e
        except httpx.HTTPError as e:
            raise _unavailable("Le stockage n’a pas répondu.") from e

    async def write(self, bucket: str, path: str, data: bytes, content_type: str) -> None:
        try:
            await sb.storage_write(bucket, path, data, content_type)
        except sb.SupabaseError as e:
            raise _unavailable(f"Le stockage a refusé le fichier ({e.message}).") from e
        except httpx.HTTPError as e:
            raise _unavailable("Le stockage n’a pas répondu.") from e

    async def remove(self, bucket: str, paths: list[str]) -> None:
        if not paths:
            return
        try:
            await sb.storage_remove(bucket, paths)
        except (sb.SupabaseError, httpx.HTTPError):
            pass  # best effort, as in the TS version


_supabase_store = SupabaseStore()
_store: FileStore = _supabase_store


def files() -> FileStore:
    return _store


def set_file_store_for_tests(s: FileStore | None) -> None:
    global _store
    _store = s or _supabase_store


# ------------------------------------------------------------------ upload rules (API.md « Fichiers »)

MB = 1024 * 1024
EXT = {
    "audio/ogg": "ogg",
    "audio/wav": "wav",
    "audio/webm": "webm",
    "audio/mpeg": "mp3",
    "audio/mp4": "m4a",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "image/png": "png",
    "application/pdf": "pdf",
    "video/mp4": "mp4",
    "video/webm": "webm",
    "video/quicktime": "mov",
}
AUDIO = ["audio/ogg", "audio/wav", "audio/webm", "audio/mpeg", "audio/mp4"]


@dataclass(frozen=True)
class Rule:
    bucket: str
    mimes: list[str]
    max: int
    label: str


RULES: dict[str, Rule] = {
    "audio": Rule("media", AUDIO, 25 * MB, "audio"),
    "frame": Rule("media", ["image/jpeg", "image/webp"], 1 * MB, "image"),
    "original": Rule("media", ["video/mp4", "video/webm", "video/quicktime"], 50 * MB, "vidéo d’origine"),
    "dossier": Rule("dossiers", ["application/pdf", "image/jpeg", "image/png", "image/webp"], 20 * MB, "document familial"),
    "sample": Rule("samples", AUDIO, 20 * MB, "échantillon de voix"),
}


def clean_mime(t: str) -> str:
    """"audio/webm;codecs=opus" → "audio/webm" (the buckets' allowed types have no parameters)."""
    return t.split(";")[0].strip().lower()


# Same audio container, other names: the buckets accept the audio/* names only, so recordings are relabelled.
AUDIO_ALIASES = {
    "video/webm": "audio/webm",
    "video/mp4": "audio/mp4",
    "video/ogg": "audio/ogg",
    "application/ogg": "audio/ogg",
    "audio/x-wav": "audio/wav",
    "audio/wave": "audio/wav",
    "audio/vnd.wave": "audio/wav",
    "audio/x-m4a": "audio/mp4",
    "audio/m4a": "audio/mp4",
    "audio/aac": "audio/mp4",
    "audio/mp3": "audio/mpeg",
    "audio/x-mpeg": "audio/mpeg",
}

SAFE = re.compile(r"[A-Za-z0-9_-]{1,80}")
SHA = re.compile(r"[0-9a-f]{64}")


def plan_upload(
    *,
    kind: str,
    account_id: str,
    content_type: str,
    size: float,
    project_id: str | None = None,
    character_key: str | None = None,
    t: float | None = None,
    sha256: str | None = None,
    consent_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, str]:
    """Bucket and path of an upload, after checking type and size (400 / 413). Pure: unit-tested."""
    rule = RULES[kind]
    declared = clean_mime(content_type)
    mime = AUDIO_ALIASES.get(declared, declared) if kind in ("audio", "sample") else declared
    if mime not in rule.mimes:
        raise bad_request(f"Type de fichier refusé pour un {rule.label} : {mime or 'inconnu'}. Acceptés : {', '.join(rule.mimes)}.")
    if not isinstance(size, (int, float)) or not math.isfinite(size) or size <= 0:
        raise bad_request("Fichier vide.")
    if size > rule.max:
        raise ApiError(413, "FICHIER_TROP_GROS", f"Fichier trop lourd pour un {rule.label} : {round(rule.max / MB)} Mo au plus.")
    ext = EXT[mime]

    def project() -> str:
        if not project_id or not SAFE.fullmatch(project_id):
            raise bad_request("Projet manquant ou invalide.")
        return f"{account_id}/{project_id}"

    stamp = epoch_ms(now or utc_now())
    if kind == "audio":
        return {"bucket": rule.bucket, "path": f"{project()}/audio.{ext}", "contentType": mime}
    if kind == "frame":
        if t is None or not float(t).is_integer() or t < 0 or t > 6 * 3600 * 1000:
            raise bad_request("Instant de l’image manquant (t, en millisecondes).")
        return {"bucket": rule.bucket, "path": f"{project()}/frames/{int(t)}.{ext}", "contentType": mime}
    if kind == "original":
        return {"bucket": rule.bucket, "path": f"{project()}/original.{ext}", "contentType": mime}
    if kind == "dossier":
        if not character_key or not SAFE.fullmatch(character_key):
            raise bad_request("Personnage manquant ou invalide.")
        if not sha256 or not SHA.fullmatch(sha256):
            raise bad_request("Empreinte SHA-256 du document manquante.")
        return {"bucket": rule.bucket, "path": f"{project()}/{character_key}/{sha256}.{ext}", "contentType": mime}
    # sample
    if consent_id:
        return {"bucket": rule.bucket, "path": f"public/{consent_id}/sample-{stamp}.{ext}", "contentType": mime}
    return {"bucket": rule.bucket, "path": f"{account_id}/sample-{stamp}.{ext}", "contentType": mime}


def assert_own_path(path: str, prefix: str) -> None:
    """A path sent back by the browser must be under the account's (and project's) own prefix."""
    if not path.startswith(f"{prefix}/") or ".." in path or "//" in path:
        raise bad_request("Chemin de fichier invalide pour ce compte.")
