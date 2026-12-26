"""
The single consent gate (gate.ts): licence rules first (who may speak, for what), then the content
filter (what may be said). Run by every synthesis route.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .canonical import iso_ms, sha256_hex
from .catalog import MAX_TTS_CHARS
from .crypto import verify_license
from .rules import authorize, decision
from .safety import check_text


def run_gate(
    inp: dict[str, Any],
    licenses: list[dict[str, Any]],
    now: datetime,
    extra_themes: list[str] | None = None,
) -> dict[str, Any]:
    """inp: voice_id, text, use, language, project_id, requested_by, human_validated."""
    request = {
        "request_id": sha256_hex(f"{inp['voice_id']}|{inp['text']}|{iso_ms(now)}")[:16],
        "voice_id": inp["voice_id"],
        "project_id": inp["project_id"],
        "use": inp["use"],
        "language": inp["language"],
        "requested_by": inp["requested_by"],
        "text_hash": sha256_hex(inp["text"]),
        "timestamp": iso_ms(now),
        "human_validated": inp["human_validated"],
    }
    ruled = authorize(request, licenses, now, signature_valid=verify_license)
    license_ = next((l for l in licenses if l["license_id"] == ruled["license_id"]), None) or next(
        (l for l in licenses if l["voice_id"] == inp["voice_id"]), None
    )
    if not ruled["allowed"]:
        return {"decision": ruled, "safety": {"ok": True}, "license": license_}
    if len(inp["text"]) > MAX_TTS_CHARS:
        d = {**decision("CONTENU_INTERDIT", now, license_), "reason_fr": f"Texte trop long : {MAX_TTS_CHARS} caractères au plus par réplique."}
        return {"decision": d, "safety": {"ok": True}, "license": license_}
    themes = list(dict.fromkeys([*(license_ or {}).get("forbidden_themes", []), *(extra_themes or [])]))
    safety = check_text(inp["text"], themes)
    if not safety["ok"]:
        code = "CONTENU_INTERDIT" if safety["layer"] == "red_line" else "THEME_INTERDIT_PAR_TITULAIRE"
        return {"decision": decision(code, now, license_, f"{safety['label']} · « {safety['matched']} »"), "safety": safety, "license": license_}
    return {"decision": ruled, "safety": safety, "license": license_}
