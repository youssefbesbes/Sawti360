"""Passeport 360° (passport.ts): assembly and the payload covered by the signature."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .audit import head_hash
from .canonical import canonical_json, now_iso, sha256_hex


def assemble_passport(inp: dict[str, Any], at: datetime) -> dict[str, Any]:
    """inp: title, validator, referent, segments, speakers, licenses, journal, generated, charactersSynthesized."""
    validated_text = "\n".join(s["translation"] for s in inp["segments"] if s.get("validated"))
    voix = []
    for sp in inp["speakers"]:
        lic = next((l for l in inp["licenses"] if l["voice_id"] == sp["voice_id"]), None)
        voix.append(
            {
                "personnage": sp["personnage"],
                "nature": "Voix générée par IA · voix de base Sawti" if sp["kind"] == "base" else "Voix générée par IA · consentie",
                "titulaire": f"aucun (voix de synthèse « {sp['voiceName']} »)" if sp["kind"] == "base" else sp["voiceName"],
                "licence": {
                    "license_id": lic["license_id"],
                    "usages": lic["allowed_uses"],
                    "statut": lic["status"],
                    "valide_jusqu_au": lic["valid_until"],
                    "entrainement_interdit": lic["no_training"],
                }
                if lic
                else None,
            }
        )
    journal = inp["journal"]
    return {
        "schema": "sawti-passeport-360/0.1",
        "donnees_de_demonstration": True,
        "identite": {
            "titre": inp["title"],
            "version": "VF-demo-0.1",
            "date": now_iso(at),
            "empreinte_texte_valide": sha256_hex(validated_text),
        },
        "voix": voix,
        "langues": {"source": "ar-TN (derja)", "cible": "fr", "qualite": "[à mesurer] : WER publié quand Sawti-Bench sera complet"},
        "transparence": {
            "label": f"Doublé avec IA · voix sous licence · validé par {inp['validator']}",
            "generique": [
                f"{sp['personnage']} : {sp['voiceName']} ({'voix de base Sawti, synthèse' if sp['kind'] == 'base' else 'voix consentie, licence vérifiée'})"
                for sp in inp["speakers"]
            ],
            "repliques_generees": inp["generated"],
        },
        "responsabilite": {
            "validateur": inp["validator"],
            "referent_ethique": inp["referent"],
            "journal_empreinte_de_tete": head_hash(journal),
            "nombre_entrees": len(journal),
            "nombre_refus": sum(1 for e in journal if e["action"] == "GENERATION_REFUSEE"),
        },
        "securite": {"traitement": "Texte uniquement envoyé au moteur de voix ; aucun film transmis", "modele_voix": "ElevenLabs eleven_multilingual_v2"},
        "durabilite": {
            "caracteres_synthetises": inp["charactersSynthesized"],
            "energie": "[à mesurer] : le fournisseur ne publie pas la consommation par requête",
        },
    }


def passport_payload(p: dict[str, Any]) -> str:
    """What the signature covers: every field but the signature itself."""
    return canonical_json({k: v for k, v in p.items() if k != "signature"})
