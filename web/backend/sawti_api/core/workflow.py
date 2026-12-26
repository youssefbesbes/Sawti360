"""Business rules of the creator journey (src/state/workflow.ts), pure functions."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from .canonical import epoch_ms, parse_iso, utc_now

EXPIRY_HOURS = 72
EXPIRY_MS = EXPIRY_HOURS * 3600 * 1000

LIFE_LABEL = {"a_renseigner": "À renseigner", "vivant": "Vivante", "decede": "Décédée"}
OUTCOME_LABEL = {
    "correspondance": "Correspondance détectée",
    "incoherence": "Incohérence détectée",
    "verification": "Vérification nécessaire",
}
FORMAT_LABEL = {"film": "Film / vidéo longue", "podcast": "Podcast vidéo", "reel": "Reel / Short"}


def _code_unit(ch: str) -> int:
    """ch.charCodeAt(0): the first UTF-16 code unit."""
    cp = ord(ch)
    return cp if cp < 0x10000 else 0xD800 + ((cp - 0x10000) >> 10)


def transparency_policy(fmt: str) -> dict[str, Any]:
    if fmt == "film":
        return {"label": "Au début du contenu", "qr": "À la fin", "qrInVideo": True, "pending": False}
    if fmt == "podcast":
        return {"label": "Au début, selon le support", "qr": "À la fin", "qrInVideo": True, "pending": False}
    return {"label": "Règle à confirmer", "qr": "Non", "qrInVideo": False, "pending": True}


def request_status(r: dict[str, Any], now: datetime | None = None) -> str:
    """A request still « envoyée » after 72 hours is expired."""
    now = now or utc_now()
    if r["status"] == "envoyee" and epoch_ms(now) > epoch_ms(parse_iso(r["expiresAt"])):
        return "expiree"
    return r["status"]


def original_voice_state(c: dict[str, Any]) -> str:
    if not c.get("useOriginal"):
        return "non_requise"
    if c.get("lifeStatus") == "a_renseigner":
        return "a_renseigner"
    if c.get("lifeStatus") == "vivant":
        s = (c.get("living") or {}).get("status", "a_obtenir")
        if s == "autorisee":
            return "autorisee"
        if s == "refusee":
            return "bloquee"
        if s == "en_attente":
            return "en_attente"
        return "a_obtenir"
    d = (c.get("dossier") or {}).get("status", "manquant")
    if d == "valide":
        return "autorisee"
    if d in ("incoherence", "verification"):
        return "bloquee"
    if d == "manquant":
        return "a_obtenir"
    return "en_attente"


def dossier_reference(seed: str) -> str:
    h = 0
    for ch in seed:
        h = (h * 31 + _code_unit(ch)) & 0xFFFFFFFF
    return f"DF-2026-{h % 100000:05d}"


def passport_id(seed: str) -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    h = 2166136261
    for ch in seed:
        h = ((h ^ _code_unit(ch)) * 16777619) & 0xFFFFFFFF
    out = ""
    for _ in range(8):
        out += alphabet[h % len(alphabet)]
        h = ((h ^ (h >> 13)) * 2654435761) & 0xFFFFFFFF
    return f"S360-{out[:4]}-{out[4:]}"


def voice_slot(
    c: dict[str, Any],
    voice_id: str | None,
    kind_of: Callable[[str], str | None],
    request: dict[str, Any] | None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Can this character be voiced in French right now?"""
    if c.get("useOriginal"):
        if original_voice_state(c) == "autorisee":
            return {"mode": "original", "usable": True, "reason": "Voix originale autorisée"}
        return {"mode": "original", "usable": False, "reason": "Voix originale bloquée tant que l’autorisation n’est pas validée"}
    kind = kind_of(voice_id) if voice_id else None
    if not kind:
        return {"mode": "none", "usable": False, "reason": "Aucune voix française attribuée"}
    if kind == "ai":
        return {"mode": "ai", "usable": True, "reason": "Voix générée par IA, sans titulaire"}
    if not request:
        return {"mode": "licensed", "usable": False, "reason": "Licence de projet à demander"}
    st = request_status(request, now)
    if st == "envoyee":
        return {"mode": "licensed", "usable": False, "reason": "Demande envoyée, en attente de réponse"}
    if st == "refusee":
        return {"mode": "licensed", "usable": False, "reason": "Demande refusée : choisissez une autre voix"}
    if st == "expiree":
        return {"mode": "licensed", "usable": False, "reason": "Demande expirée après 72 h : choisissez une autre voix"}
    if request["price"] > 0 and request["payment"] != "confirme":
        return {"mode": "licensed", "usable": False, "reason": "Paiement échoué" if request["payment"] == "echoue" else "Paiement à confirmer"}
    return {"mode": "licensed", "usable": True, "reason": "Licence de projet accordée"}
