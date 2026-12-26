"""
Family dossier consistency check (IA.md § 4.4). The AI reads the document and proposes; the CODE decides
between the three outcomes. It never certifies the signature, the family tie or the legal standing.
Chain: Gemini (PDF and photos) → Claude (PDF native) → « Vérification nécessaire ».
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from ..core.canonical import iso_ms, utc_now
from .claude import claude_configured, claude_json, document_block
from .gemini import fr1, gemini_configured, gemini_json, inline
from .groq import message_of
from .prompts import PROMPT_DOSSIER
from .schemas import DossierOut, js_json


def decide_outcome(out: DossierOut, target_key: str) -> tuple[str, str]:
    if not out.documentReadable or not out.extractedRole.strip():
        return "verification", "Document illisible, ou sans rôle écrit : vérification nécessaire."
    if out.nameMatchesDeclared is False:
        return "incoherence", "Le document nomme une autre personne que celle déclarée."
    if out.matchedCharacterKey and out.matchedCharacterKey != target_key:
        return "incoherence", "Le rôle du document correspond à un autre personnage que celui sélectionné."
    if out.matchedCharacterKey == target_key and out.proposedOutcome == "correspondance":
        return "correspondance", ""
    return "verification", "Le rôle ne peut pas être rattaché avec certitude au personnage sélectionné : vérification nécessaire."


def to_family_check(out: DossierOut, target_key: str, provider: str, at: datetime | None = None) -> dict[str, Any]:
    outcome, rule = decide_outcome(out, target_key)
    return {
        "outcome": outcome,
        "extractedPerson": out.extractedPerson.strip() or "Nom non lisible dans le document",
        "extractedRole": out.extractedRole.strip() or "Rôle non indiqué dans le document",
        "videoFinding": out.videoFinding.strip() or "Aucun élément de la vidéo ne permet de conclure.",
        "explanation": " ".join(x for x in [rule, out.explanation.strip()] if x),
        "at": iso_ms(at or utc_now()),
        "simulated": False,
        "provider": provider,
    }


def unavailable_check(reason: str, declared_name: str, declared_role: str, at: datetime | None = None) -> dict[str, Any]:
    return {
        "outcome": "verification",
        "extractedPerson": declared_name or "Non lu",
        "extractedRole": declared_role or "Non lu",
        "videoFinding": "Contrôle automatique indisponible : le document n’a pas été lu par l’IA.",
        "explanation": f"Vérification nécessaire : {reason}",
        "at": iso_ms(at or utc_now()),
        "simulated": False,
        "provider": "aucun modèle disponible",
    }


def _context(i: dict[str, Any]) -> str:
    return js_json(
        {
            "personne_declaree": i["declaredName"],
            "role_declare": i["declaredRole"],
            "personnage_vise": i["targetKey"],
            "personnages": [
                {"cle": c["key"], "nom": c["name"], "description": c["description"], "repliques": c["lines"], "premieres_repliques": c["firstLines"]}
                for c in i["characters"]
            ],
        }
    )


async def check_dossier(i: dict[str, Any]) -> dict[str, Any]:
    """i: document {bytes, mime}, declaredName, declaredRole, targetKey, characters, frames [{t, bytes, mime}]."""
    notes: list[str] = []
    doc = i["document"]
    if gemini_configured():
        try:
            parts: list[dict[str, Any]] = [inline(doc["bytes"], doc["mime"])]
            for f in i["frames"]:
                parts += [{"text": f"Image où parle le personnage visé, à {fr1(f['t'])} s :"}, inline(f["bytes"], f["mime"])]
            parts.append({"text": _context(i)})
            data, model = await gemini_json(DossierOut, PROMPT_DOSSIER, parts)
            return {"check": to_family_check(data, i["targetKey"], model), "notes": notes}
        except Exception as err:  # noqa: BLE001
            notes.append(message_of(err))
    if claude_configured():
        try:
            blocks = [document_block(doc["bytes"], doc["mime"]), *[document_block(f["bytes"], f["mime"]) for f in i["frames"]], {"type": "text", "text": _context(i)}]
            data, model = await claude_json(DossierOut, PROMPT_DOSSIER, blocks)
            return {"check": to_family_check(data, i["targetKey"], model), "notes": notes}
        except Exception as err:  # noqa: BLE001
            notes.append(message_of(err))
    reason = " · ".join(notes) if notes else "aucun modèle n’est configuré pour lire le document."
    return {"check": unavailable_check(reason, i["declaredName"], i["declaredRole"]), "notes": notes}
