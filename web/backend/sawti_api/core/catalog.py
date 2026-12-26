"""
Demo catalogue (catalog.ts): every holder is a fictional profile; the audio is rendered with
ElevenLabs' built-in synthetic voices, which belong to no real person.
"""

from __future__ import annotations

import copy
from typing import Any

from .canonical import sha256_hex


def _consent_hash(holder: str) -> str:
    return sha256_hex(f"formulaire de consentement de démonstration · {holder}")


PROJECT = {
    "id": "le_dernier_car_extrait",
    "title": "Le dernier car",
    "subtitle": "Court-métrage · extrait de 2 min",
    "sourceLang": "Derja tunisienne",
    "targetLang": "Français",
}

USES: dict[str, str] = {
    "doublage_film": "Doublage de film",
    "doublage_video_en_ligne": "Vidéo en ligne (YouTube, Shorts, podcast)",
    "bande_annonce": "Bande-annonce",
    "publicite": "Publicité",
    "contenu_politique": "Contenu politique",
    "contenu_intime": "Contenu intime",
}
USE_KEYS = tuple(USES)
THEME_KEYS = ("politique", "religion", "publicite", "violence", "grossierete", "intime", "alcool_paris")
LANGS = ("fr", "ar", "en")


def _base(voice_id: str, name: str, eleven: str, description: str, gender: str, hue: list[int]) -> dict[str, Any]:
    return {"voice_id": voice_id, "name": name, "kind": "base", "eleven_voice_id": eleven, "description": description, "gender": gender, "hue": hue}


BASE_VOICES: list[dict[str, Any]] = [
    _base("v_base_nadia", "Nadia", "Xb7hH8MSUJpSbSDYk0k2", "Femme, posée et claire. Explications, tutoriels.", "femme", [8, 30]),
    _base("v_base_rim", "Rim", "pFZP5JQG7iQjIQuC4Bku", "Femme, chaleureuse. Récits, documentaires.", "femme", [340, 356]),
    _base("v_base_sarra", "Sarra", "cgSgspJ2msm6clMCkdW9", "Jeune femme, vive. Vlogs, Shorts.", "femme", [48, 64]),
    _base("v_base_walid", "Walid", "onwK4e9ZLuTAKqWW03F9", "Homme, grave et posé. Narration.", "homme", [222, 236]),
    _base("v_base_omar", "Omar", "cjVigY5qzO86Huf0OWal", "Homme, voix douce. Dialogues.", "homme", [200, 214]),
    _base("v_base_anis", "Anis", "iP95p4xoKVk53GoZ742B", "Jeune homme, naturel. Vidéos YouTube.", "homme", [28, 44]),
]

VOICES: list[dict[str, Any]] = [
    {"voice_id": "v_lina", "name": "Lina M.", "kind": "consentie", "eleven_voice_id": "EXAVITQu4vr4xnSDxMaL", "description": "Voix féminine posée, chaleureuse. Comédienne de doublage.", "gender": "femme", "hue": [352, 18]},
    {"voice_id": "v_sami", "name": "Sami K.", "kind": "consentie", "eleven_voice_id": "JBFqnCBsd6RMkjVDRZzb", "description": "Voix masculine grave, rythme de conteur. Comédien.", "gender": "homme", "hue": [214, 230]},
    {"voice_id": "v_neutre", "name": "Voix neutre", "kind": "base", "eleven_voice_id": "SAz9YHcvj6GT2YYXdXww", "description": "Voix de synthèse sans genre marqué, pour la narration.", "gender": "neutre", "hue": [40, 70]},
    *BASE_VOICES,
    {"voice_id": "v_hedi", "name": "Hédi R.", "kind": "consentie", "eleven_voice_id": "nPczCjzI2devNBz1zQrb", "description": "Voix masculine ronde, registre de narration.", "gender": "homme", "hue": [22, 36]},
    {"voice_id": "v_maya", "name": "Maya T.", "kind": "consentie", "eleven_voice_id": "XrExE9yKIg1WjnnlVkGX", "description": "Voix féminine claire, alto. Animatrice de podcast.", "gender": "femme", "hue": [92, 112]},
]

_COMMON = {"holder_role": "comédien·ne", "projects": ["*"], "no_training": True, "status": "active", "revoked_at": None, "demo": True, "signature": ""}


def _lic(**fields: Any) -> dict[str, Any]:
    return {**copy.deepcopy(_COMMON), **fields}


# Key order follows catalog.ts (irrelevant to signatures: canonical JSON sorts keys).
_SEED: list[dict[str, Any]] = [
    _lic(license_id="VL-2026-0001", voice_id="v_lina", holder_name="Lina M.", holder_role="comédienne", allowed_uses=["doublage_film", "doublage_video_en_ligne"], forbidden_uses=["publicite", "contenu_politique", "contenu_intime"], forbidden_themes=["politique", "religion", "publicite"], languages=["fr"], valid_from="2026-11-01", valid_until="2027-10-31", owner_share=0.7, consent_evidence_sha256=_consent_hash("Lina M.")),
    _lic(license_id="VL-2026-0002", voice_id="v_sami", holder_name="Sami K.", holder_role="comédien", allowed_uses=["doublage_film", "bande_annonce"], forbidden_uses=["publicite", "contenu_politique"], forbidden_themes=["politique", "intime", "grossierete"], languages=["fr", "en"], valid_from="2026-11-01", valid_until="2027-10-31", owner_share=0.7, consent_evidence_sha256=_consent_hash("Sami K.")),
    _lic(license_id="VL-2026-0003", voice_id="v_neutre", holder_name="Sawti 360", holder_role="voix de base, synthèse, aucune personne", allowed_uses=["doublage_film", "doublage_video_en_ligne", "bande_annonce"], forbidden_uses=["contenu_politique", "contenu_intime"], forbidden_themes=[], languages=["fr", "en"], valid_from="2026-01-01", valid_until="2030-12-31", owner_share=0, consent_evidence_sha256="sans objet : voix de synthèse"),
    _lic(license_id="VL-2026-0004", voice_id="v_hedi", holder_name="Hédi R.", holder_role="comédien", allowed_uses=["doublage_film"], forbidden_uses=["publicite", "contenu_politique", "contenu_intime"], forbidden_themes=["politique"], languages=["fr"], valid_from="2026-06-01", valid_until="2027-05-31", owner_share=0.7, status="revoked", revoked_at="2026-11-10T09:12:00+00:00", consent_evidence_sha256=_consent_hash("Hédi R.")),
    _lic(license_id="VL-2026-0005", voice_id="v_maya", holder_name="Maya T.", holder_role="animatrice", allowed_uses=["doublage_video_en_ligne"], forbidden_uses=["contenu_politique"], forbidden_themes=["alcool_paris"], languages=["fr"], valid_from="2027-01-01", valid_until="2027-12-31", owner_share=0.7, consent_evidence_sha256=_consent_hash("Maya T.")),
]
_SEED += [
    _lic(license_id=f"VL-BASE-{i + 1:02d}", voice_id=v["voice_id"], holder_name="Sawti 360", holder_role="voix de base, synthèse, aucune personne", allowed_uses=["doublage_film", "doublage_video_en_ligne", "bande_annonce", "publicite"], forbidden_uses=["contenu_politique", "contenu_intime"], forbidden_themes=[], languages=["fr", "en"], valid_from="2026-01-01", valid_until="2030-12-31", owner_share=0, consent_evidence_sha256="sans objet : voix de synthèse")
    for i, v in enumerate(BASE_VOICES)
]


def seed_licenses() -> list[dict[str, Any]]:
    """Unsigned licences (a fresh copy: callers sign them)."""
    return copy.deepcopy(_SEED)


MAX_TTS_CHARS = 400
FR_CHARS_PER_SECOND = 14
BASE_VOICE_IDS = [v["voice_id"] for v in VOICES if v["kind"] == "base"]


def voice_by_id(voice_id: str | None) -> dict[str, Any] | None:
    return next((v for v in VOICES if v["voice_id"] == voice_id), None)
