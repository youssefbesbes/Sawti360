"""
A project's Passeport 360° before signature (src/state/passportBuild.ts draftPassport).
`project` is the API's Project object (camelCase), as compose.project_out() returns it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .canonical import UNSET
from .catalog import voice_by_id
from .passport import assemble_passport
from .workflow import FORMAT_LABEL, LIFE_LABEL, OUTCOME_LABEL, passport_id, request_status, transparency_policy

TRANSLATE = "Sawti Translate"
CHECK = "Sawti Check"


def request_for(requests: list[dict[str, Any]], pid: str, key: str, voice_id: str | None = None) -> dict[str, Any] | None:
    for r in reversed(requests):
        if r["projectId"] == pid and r["characterKey"] == key and (not voice_id or r["voiceId"] == voice_id):
            return r
    return None


def draft_passport(s: dict[str, Any], project: dict[str, Any], when: datetime) -> dict[str, Any]:
    """s: validator, usage, licenses, journal, requests."""
    chars: dict[str, Any] = project["characters"]
    speakers_meta: dict[str, Any] = project.get("speakers") or {}

    def name(k: str) -> str:
        c = chars.get(k)
        if c and c.get("name") is not None:
            return c["name"]
        sp = speakers_meta.get(k)
        return sp["name"] if sp and sp.get("name") is not None else k

    keys = list(chars.keys())
    speakers = []
    for k in keys:
        c = chars[k]
        if c.get("useOriginal"):
            speakers.append({"personnage": name(k), "voice_id": f"original:{k}", "voiceName": f"voix originale de {name(k)}", "kind": "originale"})
            continue
        vid = project["speakerVoices"].get(k)
        v = voice_by_id(vid)
        speakers.append({"personnage": name(k), "voice_id": vid, "voiceName": v["name"] if v else vid, "kind": v["kind"] if v else "consentie"})

    gens = list((project.get("gens") or {}).values())
    mine = [u for u in s["usage"] if u["project"].startswith(project["title"])]
    draft = assemble_passport(
        {
            "title": project["title"],
            "validator": s["validator"],
            "referent": "Ahmed, référent éthique",
            "segments": project["segments"],
            "speakers": speakers,
            "licenses": s["licenses"],
            "journal": s["journal"],
            "generated": sum(1 for g in gens if g.get("status") == "ok"),
            "charactersSynthesized": sum(u["chars"] for u in mine),
        },
        when,
    )
    policy = transparency_policy(project["format"])
    voix = []
    for i, v in enumerate(draft["voix"]):
        k = keys[i]
        c = chars.get(k)
        if c and c.get("useOriginal"):
            voix.append({**v, "nature": "Voix originale de l’intervenant", "titulaire": name(k), "licence": None})
            continue
        r = request_for(s["requests"], project["id"], k, project["speakerVoices"].get(k))
        if r and request_status(r) == "acceptee":
            voix.append(
                {
                    **v,
                    "nature": "Voix licenciée · générée par IA avec autorisation du titulaire",
                    "licence_projet": {"reference": r.get("reference") or r["id"], "statut": "accordée", "tarif": f"{_num(r['price'])} DT" if r["price"] else "gratuit"},
                }
            )
        else:
            voix.append({**v, "nature": "Voix générée par IA · voix de synthèse Sawti, n’imite personne" if "base" in v["nature"] else v["nature"]})
    draft["voix"] = voix
    draft["transparence"]["label"] = f"Doublé avec l’IA · {len(voix)} voix · validé par {s['validator']}"

    pipeline = project.get("pipeline") or {}
    real = (pipeline.get("providers") or {}) if pipeline.get("simulated") is False else None
    test_audio = any(g.get("status") == "ok" and g.get("mock") for g in gens)
    video = project.get("video")

    intervenants = []
    for k in keys:
        c = chars[k]
        if not c.get("useOriginal"):
            intervenants.append({"personnage": name(k), "voix_originale": False, "statut_vie": "non requis", "autorisation": "aucune : voix de remplacement", "statut": "sans objet"})
        elif c.get("lifeStatus") == "decede":
            d = c.get("dossier") or {}
            check = d.get("check")
            intervenants.append(
                {
                    "personnage": name(k),
                    "voix_originale": True,
                    "statut_vie": LIFE_LABEL[c["lifeStatus"]],
                    "autorisation": "dossier familial",
                    "statut": "validé" if d.get("status") == "valide" else "non validé",
                    "reference": d.get("reference", UNSET),
                    "controle_ia": f"{OUTCOME_LABEL[check['outcome']]} (contrôle de cohérence, ne certifie ni signature ni lien familial)" if check else UNSET,
                }
            )
        else:
            intervenants.append(
                {
                    "personnage": name(k),
                    "voix_originale": True,
                    "statut_vie": LIFE_LABEL[c["lifeStatus"]],
                    "autorisation": "consentement de la personne",
                    "statut": "autorisée" if (c.get("living") or {}).get("status") == "autorisee" else "non autorisée",
                }
            )

    source: dict[str, Any] = {
        "nom": video["name"] if video else f"{project['title']} (exemple)",
        "type": "lien externe" if video and video.get("url") else ("fichier importé" if video else "exemple de démonstration"),
        "format": FORMAT_LABEL[project["format"]],
        "langue_originale": "Derja tunisienne (ar-TN)",
        "langue_cible": "Français (fr)",
    }
    if video and video.get("sha256"):
        source["empreinte_sha256"] = video["sha256"]

    segs = project["segments"]
    return {
        **draft,
        "identifiant": passport_id(project["id"]),
        "source": source,
        "intervenants": intervenants,
        "doublage_ia": {
            "transcription": f"Derja → texte : {real.get('asr') or 'IA'} (réel)" if real is not None else "Derja → texte, IA (simulée dans le prototype)",
            "traduction": f"{TRANSLATE} : {real.get('llm1') or 'IA'} · {CHECK} : {real.get('llm2') or 'règles'} (réels)"
            if real is not None
            else f"{TRANSLATE} traduit, {CHECK} vérifie (simulés dans le prototype)",
            "verification": "Vérificateur de fidélité : chiffres et négations (règles)",
            "validation_humaine": f"{sum(1 for x in segs if x.get('validated'))} / {len(segs)} répliques approuvées par {s['validator']}",
            "synthese": f"ElevenLabs eleven_multilingual_v2, après décision du moteur de règles{' · mode test : audio silencieux' if test_audio else ''}",
            "label_ia": policy["label"],
            "qr": policy["qr"],
        },
    }


def _num(x: float | int) -> str:
    from .canonical import js_number

    return js_number(x)


def strip_unset(value: Any) -> Any:
    """The passport as stored and returned: UNSET keys removed (JSON.stringify drops undefined)."""
    if isinstance(value, dict):
        return {k: strip_unset(v) for k, v in value.items() if v is not UNSET}
    if isinstance(value, list):
        return [strip_unset(v) for v in value]
    return value
