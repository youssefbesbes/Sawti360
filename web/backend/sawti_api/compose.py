"""
SQL rows → the front's own objects (Project, LicenseRequest, Notice…), so the store keeps the API
answers as they are. Pure functions. characters[key].living comes from the latest consent row,
characters[key].dossier from the latest dossier row (never its file path). Raw link tokens are never
returned here: they are stored hashed and given out once, when the link is created.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .core.canonical import epoch_ms, iso_ms, parse_iso


def iso(d: datetime | str) -> str:
    return iso_ms(d)


def iso_opt(d: datetime | str | None) -> str | None:
    return iso_ms(d) if d else None


def _ms(d: datetime | str) -> int:
    return epoch_ms(parse_iso(d) if isinstance(d, str) else d)


def num(x: Any) -> int | float:
    """Number(x), written as an int when it is one (120.0 → 120)."""
    f = float(x or 0)
    return int(f) if f.is_integer() else f


# ------------------------------------------------------------------ authorizations


def living_out(c: dict[str, Any]) -> dict[str, Any]:
    out = {"status": c["status"], "email": c["email"], "registered": c["registered"], "sentAt": iso(c["sent_at"])}
    if c.get("decided_at"):
        out["decidedAt"] = iso(c["decided_at"])
    return out


def dossier_out(d: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "status": d["status"],
        "deceasedName": d["deceased_name"],
        "declaredRole": d["declared_role"],
        "reference": d["reference"],
        "fileName": d["file_name"],
        "fileSize": num(d["file_size"]),
        "fileType": d["file_type"],
        "fileHash": d["file_hash"],
        "receivedAt": iso(d["received_at"]),
    }
    if d.get("ai_check"):
        out["check"] = d["ai_check"]
    if d.get("validated_at"):
        out["validatedAt"] = iso(d["validated_at"])
    if d.get("validated_by"):
        out["validatedBy"] = d["validated_by"]
    if d.get("complementary_requested_at"):
        out["complementaryRequestedAt"] = iso(d["complementary_requested_at"])
    return out


def _latest(rows: list[dict[str, Any]], pid: str, key: str, at: str) -> dict[str, Any] | None:
    best = None
    for r in rows:
        if r["project_id"] != pid or r["character_key"] != key:
            continue
        if best is None or _ms(r[at]) > _ms(best[at]):
            best = r
    return best


def character_out(stored: dict[str, Any], consent: dict[str, Any] | None, dossier: dict[str, Any] | None) -> dict[str, Any]:
    out = {k: v for k, v in stored.items() if k not in ("living", "dossier")}
    if consent:
        out["living"] = living_out(consent)
    elif stored.get("lifeStatus") == "vivant":
        out["living"] = {"status": "a_obtenir", "email": "", "registered": False}
    if dossier and not dossier["superseded"]:
        out["dossier"] = dossier_out(dossier)
    elif stored.get("lifeStatus") == "decede" or dossier:
        out["dossier"] = {"status": "manquant", "deceasedName": dossier["deceased_name"] if dossier else "", "declaredRole": dossier["declared_role"] if dossier else ""}
    return out


def strip_authorizations(chars: dict[str, Any]) -> dict[str, Any]:
    """Characters as stored: the authorization parts live in their own tables."""
    return {k: {kk: vv for kk, vv in c.items() if kk not in ("living", "dossier")} for k, c in chars.items()}


# ------------------------------------------------------------------ project


def project_out(row: dict[str, Any], consents: list[dict[str, Any]] | None = None, dossiers: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    consents = consents or []
    dossiers = dossiers or []
    characters = {
        key: character_out(c, _latest(consents, row["id"], key, "sent_at"), _latest(dossiers, row["id"], key, "received_at"))
        for key, c in (row.get("characters") or {}).items()
    }
    p: dict[str, Any] = {
        "id": row["id"],
        "accountId": row["account_id"],
        "title": row["title"],
        "subtitle": row["subtitle"],
        "kind": row["kind"],
        "format": row["format"],
        "createdAt": iso(row["created_at"]),
        "updatedAt": iso(row["updated_at"]),
        "segments": row.get("segments") or [],
        "speakers": row.get("speakers") or {},
        "characters": characters,
        "speakerVoices": row.get("speaker_voices") or {},
        "proposals": row.get("proposals") or {},
        "reviews": row.get("reviews") or {},
        "use": row["use_case"],
        "gens": row.get("gens") or {},
        "generation": row["generation"],
        "example": row["example"],
    }
    if row.get("video"):
        p["video"] = row["video"]
    if row.get("pipeline"):
        p["pipeline"] = row["pipeline"]
    return p


# ------------------------------------------------------------------ licensing, notices, usage


def request_out(r: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": r["id"],
        "token": "",
        "projectId": r["project_id"],
        "projectTitle": r["project_title"],
        "characterKey": r["character_key"],
        "characterName": r["character_name"],
        "voiceId": r["voice_id"],
        "creator": r["creator_name"],
        "message": r["message"],
        "price": num(r["price"]),
        "sentAt": iso(r["sent_at"]),
        "expiresAt": iso(r["expires_at"]),
        "status": r["status"],
        "payment": r["payment"],
    }
    if r.get("decided_at"):
        out["decidedAt"] = iso(r["decided_at"])
    if r.get("payment_at"):
        out["paymentAt"] = iso(r["payment_at"])
    if r.get("reference"):
        out["reference"] = r["reference"]
    return out


def notice_out(n: dict[str, Any]) -> dict[str, Any]:
    out = {"id": n["id"], "to": n["account_id"], "space": n["space"], "at": iso(n["at"]), "tone": n["tone"], "title": n["title"], "body": n["body"], "read": n["read"]}
    if n.get("link"):
        out["link"] = n["link"]
    return out


def usage_out(u: dict[str, Any]) -> dict[str, Any]:
    out = {
        "id": u["id"],
        "at": iso(u["at"]),
        "project": u["project_label"],
        "creator": u["creator_name"],
        "voice_id": u["voice_id"],
        "chars": u["chars"],
        "cost": u["cost"],
        "owner": u["owner"],
        "platform": u["platform"],
    }
    if u.get("ms") is not None:
        out["ms"] = u["ms"]
    if u.get("bytes") is not None:
        out["bytes"] = u["bytes"]
    return out


# ------------------------------------------------------------------ voices


def license_out(l: dict[str, Any]) -> dict[str, Any]:
    return {**l["data"], "status": l["status"], "revoked_at": iso(l["revoked_at"]) if l.get("revoked_at") else None}


def profile_out(p: dict[str, Any], licenses: list[dict[str, Any]]) -> dict[str, Any]:
    """Public profile; unavailable when its licence is revoked or the profile is unpublished."""
    lic = next((l for l in licenses if l["voice_id"] == p["voice_id"]), None)
    blocked = not p["published"] or (lic is not None and lic.get("status") == "revoked")
    return {**p["profile"], "voiceId": p["voice_id"], "accountId": p.get("account_id") or "", "availability": "indisponible" if blocked else "disponible"}


def owned_voice_out(p: dict[str, Any], licenses: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {"voiceId": p["voice_id"], "profile": profile_out(p, licenses), "createdAt": iso(p["created_at"]), "published": p["published"]}
    s = p.get("sample")
    if s:
        out["sample"] = {"duration": s.get("duration"), "peak": s.get("peak"), "rms": s.get("rms"), "recordedAt": s.get("recordedAt")}
    return out
