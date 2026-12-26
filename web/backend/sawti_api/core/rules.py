"""Rules engine (rules.ts, itself a port of sawti/rules.py): refusal by default, same order of checks."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

from .canonical import iso_ms

REASONS_FR: dict[str, str] = {
    "OK": "Génération autorisée : licence valide et consentement vérifié.",
    "VOIX_NON_ENREGISTREE": "Voix non enregistrée : aucun Passeport de voix, consentement absent.",
    "LICENCE_REVOQUEE": "Licence révoquée par le titulaire : génération refusée.",
    "LICENCE_EXPIREE": "Licence expirée : génération refusée.",
    "LICENCE_PAS_ENCORE_VALIDE": "Licence pas encore valide à cette date.",
    "USAGE_NON_AUTORISE": "Cet usage ne figure pas dans les usages autorisés par le titulaire.",
    "USAGE_INTERDIT": "Cet usage est explicitement interdit par le titulaire.",
    "PROJET_NON_AUTORISE": "Ce projet n’est pas couvert par la licence.",
    "LANGUE_NON_AUTORISEE": "Cette langue n’est pas couverte par la licence.",
    "SIGNATURE_INVALIDE": "Signature du Passeport de voix invalide : licence altérée.",
    "PERSONNALITE_BLOQUEE": "Voix d’une personnalité publique : génération bloquée.",
    "VALIDATION_HUMAINE_MANQUANTE": "Le texte n’a pas été validé par un humain.",
    "CONTENU_INTERDIT": "Texte refusé par le filtre de sécurité : aucune voix ne peut le dire.",
    "THEME_INTERDIT_PAR_TITULAIRE": "Le titulaire a interdit ce thème pour sa voix.",
}

BLOCKED_VOICE_IDS = ["voice_personnalite_publique", "voice_chef_etat", "voice_chanteur_celebre", "voice_journaliste_tv"]


def decision(code: str, now: datetime, lic: dict[str, Any] | None = None, detail: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "allowed": code == "OK",
        "reason_code": code,
        "reason_fr": REASONS_FR[code],
        "license_id": lic["license_id"] if lic else None,
        "checked_at": iso_ms(now)[:19] + "+00:00",
    }
    if detail:
        out["detail"] = detail
    return out


def _check_one(request: dict[str, Any], lic: dict[str, Any], now: datetime, signature_valid: Callable[[dict[str, Any]], bool] | None) -> dict[str, Any]:
    today = iso_ms(now)[:10]
    if signature_valid and not signature_valid(lic):
        return decision("SIGNATURE_INVALIDE", now, lic)
    if lic.get("status") == "revoked" or lic.get("revoked_at"):
        return decision("LICENCE_REVOQUEE", now, lic)
    if today < lic["valid_from"]:
        return decision("LICENCE_PAS_ENCORE_VALIDE", now, lic)
    if lic.get("status") == "expired" or today > lic["valid_until"]:
        return decision("LICENCE_EXPIREE", now, lic)
    if request["use"] in lic["forbidden_uses"]:
        return decision("USAGE_INTERDIT", now, lic)
    if request["use"] not in lic["allowed_uses"]:
        return decision("USAGE_NON_AUTORISE", now, lic)
    if "*" not in lic["projects"] and request["project_id"] not in lic["projects"]:
        return decision("PROJET_NON_AUTORISE", now, lic)
    if request["language"] not in lic["languages"]:
        return decision("LANGUE_NON_AUTORISEE", now, lic)
    if not request["human_validated"]:
        return decision("VALIDATION_HUMAINE_MANQUANTE", now, lic)
    return decision("OK", now, lic)


def authorize(
    request: dict[str, Any],
    licenses: list[dict[str, Any]],
    now: datetime,
    *,
    blocked_voice_ids: list[str] | None = None,
    signature_valid: Callable[[dict[str, Any]], bool] | None = None,
) -> dict[str, Any]:
    blocked = {v.lower() for v in (blocked_voice_ids or BLOCKED_VOICE_IDS)}
    if request["voice_id"].lower() in blocked:
        return decision("PERSONNALITE_BLOQUEE", now)
    candidates = sorted((l for l in licenses if l["voice_id"] == request["voice_id"]), key=lambda l: l["license_id"])
    if not candidates:
        return decision("VOIX_NON_ENREGISTREE", now)
    last: dict[str, Any] = {}
    for lic in candidates:
        last = _check_one(request, lic, now, signature_valid)
        if last["allowed"]:
            return last
    return last
