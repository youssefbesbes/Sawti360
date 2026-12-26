"""
LLM 2 review (IA.md § 4.3): Claude (if configured) → Groq's open model → the fidelity rules alone.
The rules (numbers, negations) are merged with the model's verdict: a line they flag is « à relire ».
"""

from __future__ import annotations

import re
from typing import Any

from ..core.fidelity import check_fidelity
from .claude import claude_configured, claude_json
from .groq import groq_configured, groq_json, message_of
from .prompts import GLOSSAIRE, PROMPT_LLM2
from .schemas import ReviewItem, ReviewOut, js_json

RULES_PROVIDER = "règles (vérificateur de fidélité)"
_NOISE = re.compile(r"^\s*\[(inaudible|silence)\]\s*$", re.I)


def _reviewable(s: dict[str, Any]) -> bool:
    return bool(s["translation"].strip()) and not _NOISE.match(s["source"])


def rules_review(seg: dict[str, Any]) -> dict[str, Any]:
    alerts = check_fidelity(seg["source"], seg["translation"])
    num = next((a for a in alerts if a["type"] == "CHIFFRES"), None)
    if num and len(num["source"]) == len(num["target"]) and num["source"]:
        t = seg["translation"]
        for i, n in enumerate(num["target"]):
            t = t.replace(n, num["source"][i], 1)
        return {"verdict": "correction", "note": num["message"], "suggestion": t, "simulated": False, "provider": RULES_PROVIDER}
    if alerts:
        return {"verdict": "correction", "note": " ".join(a["message"] for a in alerts), "simulated": False, "provider": RULES_PROVIDER}
    return {"verdict": "ok", "note": "Aucune erreur détectée par les règles. Cela ne garantit pas la fidélité : relisez.", "simulated": False, "provider": RULES_PROVIDER}


def merge_review(seg: dict[str, Any], llm: ReviewItem | None, provider: str) -> dict[str, Any]:
    if not llm:
        return rules_review(seg)
    alerts = check_fidelity(seg["source"], seg["translation"])
    suggestion = (llm.suggestion or "").strip()
    note = llm.note.strip()
    if llm.verdict == "correction":
        out: dict[str, Any] = {"verdict": "correction", "note": note or "Correction proposée par le LLM 2."}
        if suggestion and suggestion != seg["translation"].strip():
            out["suggestion"] = suggestion
        return {**out, "simulated": False, "provider": provider}
    if alerts:
        msgs = " ; ".join(re.sub(r"\.$", "", a["message"]) for a in alerts)
        extra = f" (Sawti Check : {note})" if note else ""
        return {"verdict": "correction", "note": f"Le vérificateur automatique signale : {msgs} : à relire.{extra}", "simulated": False, "provider": provider}
    return {"verdict": "ok", "note": note or "Sens, nombres et négations conservés.", "simulated": False, "provider": provider}


async def review_segments(segments: list[dict[str, Any]]) -> dict[str, Any]:
    lines = [s for s in segments if _reviewable(s)]
    repliques = [
        {
            "id": s["id"],
            "source": s["source"],
            "translation": s["translation"],
            "context": s.get("context") or "",
            "duree": round((s["end"] - s["start"]) * 10) / 10,
            "alertes": [a["message"] for a in check_fidelity(s["source"], s["translation"])],
        }
        for s in lines
    ]
    user = js_json({"glossaire": GLOSSAIRE, "repliques": repliques})
    notes: list[str] = []
    llm: tuple[ReviewOut, str] | None = None
    if lines and claude_configured():
        try:
            llm = await claude_json(ReviewOut, PROMPT_LLM2, user)
        except Exception as err:  # noqa: BLE001
            notes.append(message_of(err))
    if lines and not llm and groq_configured():
        try:
            llm = await groq_json(ReviewOut, PROMPT_LLM2, user)
        except Exception as err:  # noqa: BLE001
            notes.append(message_of(err))
    by_id = {r.id: r for r in (llm[0].reviews if llm else [])}
    provider = llm[1] if llm else RULES_PROVIDER
    reviews = {s["id"]: (merge_review(s, by_id.get(s["id"]), provider) if llm else rules_review(s)) for s in lines}
    return {"reviews": reviews, "provider": provider, "notes": notes}
