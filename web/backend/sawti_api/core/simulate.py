"""Shared constants of the simulated layer (src/mock/simulate.ts) the server still uses."""

from __future__ import annotations

from typing import Any

from .fidelity import check_fidelity

GEN_STAGES: list[dict[str, Any]] = [
    {"key": "synth", "label": "Génération des voix françaises", "server": {"prov": "real", "detail": "Moteur de règles avec les licences signées, puis synthèse ElevenLabs de chaque réplique approuvée."}},
    {"key": "timing", "label": "Respect des moments d’apparition", "server": {"prov": "real", "detail": "Chaque réplique garde son horodatage : elle est posée à sa place dans le mixage."}},
    {"key": "rythme", "label": "Adaptation de la durée et du rythme", "server": {"prov": "real", "detail": "Une réplique plus longue que sa place est synthétisée à nouveau, plus vite (jusqu’à ×1,15) ; sinon signalée « trop longue », avec une version courte proposée."}},
    {"key": "lips", "label": "Synchronisation labiale", "server": {"prov": "planned", "detail": "Prévu, hors prototype."}},
    {"key": "mix", "label": "Intégration audio / vidéo", "server": {"prov": "real", "detail": "Fait dans votre navigateur au téléchargement : l’original est atténué sous chaque réplique."}},
    {"key": "transp", "label": "Éléments de transparence", "server": {"prov": "real", "detail": "Passeport 360° signé par le serveur ; label IA et QR selon le format."}},
    {"key": "export", "label": "Export MP4", "server": {"prov": "real", "detail": "Assemblé dans votre navigateur au téléchargement, vidéo copiée sans réencodage."}},
]

_PREPARED: dict[str, dict[str, Any]] = {
    "خلّصت فيه 300 دينار، موش شوية!": {
        "verdict": "correction",
        "note": "Le montant de la source (300) n’est pas celui de la traduction (30).",
        "suggestion": "Je l’ai payé 300 dinars, ce n’est pas rien !",
    },
    "ما نخليهمش يسكتونا.": {
        "verdict": "correction",
        "note": "La négation de la source (« ma … ch ») a disparu : le sens est inversé.",
        "suggestion": "Je ne les laisserai pas nous faire taire.",
    },
    "ما عنديش وقت، نستناك قدام الدار.": {"verdict": "ok", "note": "Sens et registre conservés. Négation présente."},
    "الدنيا تبدّلت برشا، أما القلب ما تبدّلش.": {
        "verdict": "correction",
        "note": "Phrase longue pour la durée à l’écran ; une formulation plus courte garde le sens.",
        "suggestion": "Le monde a beaucoup changé, pas le cœur.",
    },
}


def swap_numbers(translation: str, target: list[str], source: list[str]) -> str:
    """String.prototype.replace with a string pattern: the first occurrence only, in order."""
    t = translation
    for n, s in zip(target, source):
        t = t.replace(n, s, 1)
    return t


def review_segment(seg: dict[str, Any]) -> dict[str, Any]:
    """Simulated review of one line: prepared example if any, otherwise the fidelity rules."""
    prepared = _PREPARED.get(seg["source"])
    if prepared:
        return {**prepared, "simulated": True}
    alerts = check_fidelity(seg["source"], seg["translation"])
    num = next((a for a in alerts if a["type"] == "CHIFFRES"), None)
    if num and len(num["source"]) == len(num["target"]) and num["source"]:
        return {"verdict": "correction", "note": num["message"], "suggestion": swap_numbers(seg["translation"], num["target"], num["source"]), "simulated": True}
    if alerts:
        return {"verdict": "correction", "note": alerts[0]["message"], "simulated": True}
    return {"verdict": "ok", "note": "Aucune erreur détectée. Cela ne garantit pas la fidélité : relisez.", "simulated": True}
