"""
One synthesis, done the same way from the three entry points (generation task, timeline preview,
library sample) — ARCHITECTURE.md § 4.8 and § 4.9:
 1. the character's voice slot with the database's data (original voice, project licence, AI voice);
 2. the rules engine with the signed licences of the database (refusal by default, content filter);
 3. jetons reserved under lock (402 when the balance is short), refunded if the engine fails;
 4. ElevenLabs with the voice's rendering voice; the audio is kept by the caller;
 5. usage row, 70 % credited to the holder, journal GENERATION_AUTORISEE, « Votre voix a été utilisée ».
A refusal writes GENERATION_REFUSEE, and warns the holder when one of their forbidden themes was aimed at.
"""

from __future__ import annotations

import math
import secrets
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from .ai.elevenlabs import Speech, speak
from .ai.review import RULES_PROVIDER
from .ai.shorten import shorter_line
from .audio import audio_seconds
from .audit_log import append_audit
from .compose import license_out, request_out
from .core.canonical import iso_ms, sha256_hex, utc_now
from .core.catalog import voice_by_id
from .core.credits import cost_of, fmt, split
from .core.gate import run_gate
from .core.passport_build import request_for
from .core.rules import decision
from .core.workflow import voice_slot
from .db import Conn, connection, fetch
from .errors import ApiError
from .ledger import add_entry, balance_of, lock_ledger
from .notify import notify

# ------------------------------------------------------------------ voices and licences of the database


@dataclass
class VoiceBook:
    licenses: list[dict[str, Any]]
    profiles: dict[str, dict[str, Any]] = field(default_factory=dict)


async def load_voice_book(conn: Conn) -> VoiceBook:
    lic = await fetch(conn, "select license_id, voice_id, data, status, revoked_at from public.voice_licenses")
    prof = await fetch(conn, "select * from public.voice_profiles")
    return VoiceBook([license_out(l) for l in lic], {p["voice_id"]: p for p in prof})


def kind_in(book: VoiceBook) -> Callable[[str], str | None]:
    """A Sawti base voice is an AI voice; any other known voice has a holder and needs a licence."""

    def kind(voice_id: str) -> str | None:
        v = voice_by_id(voice_id)
        if v:
            return "ai" if v["kind"] == "base" else "licensed"
        return "licensed" if voice_id in book.profiles else None

    return kind


def render_voice_of(book: VoiceBook, voice_id: str) -> str | None:
    p = book.profiles.get(voice_id)
    if p and p.get("eleven_voice_id"):
        return p["eleven_voice_id"]
    v = voice_by_id(voice_id)
    return (v or {}).get("eleven_voice_id")


def holder_of(book: VoiceBook, voice_id: str) -> str | None:
    p = book.profiles.get(voice_id)
    return p.get("account_id") if p else None


async def project_requests(conn: Conn, project_id: str) -> list[dict[str, Any]]:
    rs = await fetch(conn, "select * from public.license_requests where project_id = $1 order by sent_at", project_id)
    return [request_out(r) for r in rs]


def slot_for(project: dict[str, Any], key: str, book: VoiceBook, requests: list[dict[str, Any]], now: Any = None) -> dict[str, Any]:
    c = (project.get("characters") or {}).get(key)
    if not c:
        return {"mode": "none", "usable": False, "reason": "Personnage inconnu"}
    voice_id = (project.get("speakerVoices") or {}).get(key)
    return voice_slot(c, voice_id, kind_in(book), request_for(requests, project["id"], key, voice_id), now or utc_now())


SKIPPED = {
    "status": "skipped",
    "message": "Voix originale autorisée : son rendu demande le service de clonage vocal, non branché dans ce prototype.",
}


async def refuse_slot(conn: Conn, me: dict[str, Any], project: dict[str, Any], voice_id: str | None, text: str, slot: dict[str, Any]) -> dict[str, Any]:
    """A line whose voice slot is not usable: refused with the slot's reason, written to the journal."""
    now = utc_now()
    d = decision("PROJET_NON_AUTORISE" if slot["mode"] == "licensed" else "VOIX_NON_ENREGISTREE", now, None, slot["reason"])
    await append_audit(
        conn, me["name"], "GENERATION_REFUSEE",
        {"voice_id": voice_id, "text_hash": sha256_hex(text), "code": d["reason_code"], "projet": project["id"], "motif": slot["reason"]},
        d["reason_code"], project_id=project["id"], account_id=me["id"],
    )
    return {"status": "refused", "decision": d, "chars": cost_of(text), "by": "server", "at": iso_ms(utc_now())}


# ------------------------------------------------------------------ one synthesis


async def _reserve(account_id: str, cost: int, ref: str) -> None:
    """Reserves the jetons under the ledger lock: 402 JETONS_INSUFFISANTS when the balance is short."""
    async with connection() as conn, conn.transaction():
        await lock_ledger(conn, account_id)
        balance = await balance_of(conn, account_id)
        if cost > balance:
            raise ApiError(
                402, "JETONS_INSUFFISANTS",
                f"Jetons insuffisants : {fmt(cost)} nécessaires, {fmt(balance)} disponibles. Changez de plan pour en obtenir.",
                {"needed": cost, "balance": balance},
            )
        await add_entry(conn, account_id, -cost, "synthese", ref)


async def speak_line(
    *,
    me: dict[str, Any],
    voice_id: str,
    text: str,
    use: str,
    project: dict[str, Any] | None,
    label: str,
    human_validated: bool,
    title: str | None = None,
    gate_project_id: str | None = None,
    slot: float | None = None,
    emotion: str | None = None,
    keep: Callable[[Speech], Awaitable[None]] | None = None,
    book: VoiceBook | None = None,
) -> dict[str, Any]:
    """Returns {gen, speech?, failure?, balance?}. Each step uses its own short transaction."""
    now = utc_now()
    if book is None:
        async with connection() as conn:
            book = await load_voice_book(conn)
    cost = cost_of(text)
    text_hash = sha256_hex(text)
    pid = project["id"] if project else None
    where = {"projet": pid} if project else {}

    gate = run_gate(
        {"voice_id": voice_id, "text": text, "use": use, "language": "fr", "project_id": gate_project_id or pid or "bibliotheque",
         "requested_by": me["name"], "human_validated": human_validated},
        book.licenses, now,
    )
    d = gate["decision"]
    if not d["allowed"]:
        async with connection() as conn, conn.transaction():
            await append_audit(conn, me["name"], "GENERATION_REFUSEE", {"voice_id": voice_id, "text_hash": text_hash, "code": d["reason_code"], **where},
                               d["reason_code"], project_id=pid, account_id=me["id"])
            if d["reason_code"] == "THEME_INTERDIT_PAR_TITULAIRE":
                await notify(conn, holder_of(book, voice_id), "owner", "red", "Tentative bloquée sur votre voix",
                             f"{me['name']} · {d.get('detail') or ''} · aucun audio généré")
        return {"gen": {"status": "refused", "decision": d, "chars": cost, "by": "server", "at": iso_ms(now)}}

    render = render_voice_of(book, voice_id)
    if not render:
        return {"gen": {"status": "error", "decision": d, "chars": cost, "by": "server",
                        "message": "Autorisé, mais cette voix n’a pas encore de voix de rendu : le clonage vocal n’est pas branché dans ce prototype."}}

    usage_id = f"u_{secrets.token_hex(6)}"
    await _reserve(me["id"], cost, usage_id)
    fit: dict[str, Any] | None = None
    try:
        speech = await speak(render, text, emotion=emotion)
        if slot and slot > 0:

            async def again(speed: float) -> Speech:
                return await speak(render, text, speed=speed, emotion=emotion)

            speech, fit = await fit_to_slot(speech, slot, again)
        if keep:
            await keep(speech)
    except Exception as err:  # noqa: BLE001 — refund, then report
        async with connection() as conn:
            await add_entry(conn, me["id"], cost, "remboursement", usage_id)
        msg = getattr(err, "message", None) or str(err)
        return {"gen": {"status": "error", "decision": d, "chars": cost, "by": "server", "message": f"{msg} Aucun jeton débité."}, "failure": err}

    lic = gate["license"]
    parts = split(cost, lic["owner_share"])
    holder = holder_of(book, voice_id)
    shown = (project or {}).get("title") or title or "Bibliothèque"
    async with connection() as conn:
        async with conn.transaction():
            if holder and parts["owner"] > 0:
                await add_entry(conn, holder, parts["owner"], "part_titulaire", usage_id)
            await conn.execute(
                """insert into public.usage_rows (id, project_id, project_label, creator_account_id, creator_name, voice_id, chars, cost, owner, platform, ms, bytes)
                   values ($1, $2, $3, $4::uuid, $5, $6, $7, $8, $9, $10, $11, $12)""",
                usage_id, pid, f"{shown}, {label}", me["id"], me["name"], voice_id, cost, cost, parts["owner"], parts["platform"], speech.ms, len(speech.bytes),
            )
            await append_audit(
                conn, me["name"], "GENERATION_AUTORISEE",
                {"voice_id": voice_id, "license_id": lic["license_id"], "text_hash": text_hash, "jetons": cost, "titulaire": parts["owner"], **where},
                "OK", project_id=pid, account_id=me["id"],
            )
            if holder and parts["owner"] > 0:
                await notify(conn, holder, "owner", "ok", "Votre voix a été utilisée",
                             f"{me['name']} · {shown} · {fmt(cost)} caractères · +{fmt(parts['owner'])} jetons")
        balance = await balance_of(conn, me["id"])
    gen: dict[str, Any] = {"status": "ok", "decision": d, "chars": cost, "cost": cost, "ownerShare": parts["owner"], "ms": speech.ms,
                           "bytes": len(speech.bytes), "mock": speech.mock, "at": iso_ms(utc_now()), "by": "server"}
    if fit:
        gen["fit"] = fit
    return {"gen": gen, "speech": speech, "balance": balance}


# ------------------------------------------------------------------ rate adjustment (C2)

FIT_MARGIN = 0.3
MAX_SPEED = 1.15


def _tenth(x: float) -> float:
    return math.floor(x * 10 + 0.5) / 10


async def fit_to_slot(speech: Speech, slot: float, again: Callable[[float], Awaitable[Speech]]) -> tuple[Speech, dict[str, Any] | None]:
    """Measures the audio; too long for its slot → one more synthesis at speed ≤ 1.15 (no extra jetons)."""
    first = audio_seconds(speech.bytes, speech.mime)
    if first is None:
        return speech, None
    if first <= slot + FIT_MARGIN:
        return speech, {"seconds": _tenth(first), "slot": _tenth(slot), "tooLong": False}
    speed = min(MAX_SPEED, math.ceil((first / slot) * 100) / 100)
    faster = await again(speed)
    seconds = audio_seconds(faster.bytes, faster.mime)
    if seconds is None:
        seconds = first / speed
    merged = Speech(faster.bytes, faster.mime, faster.mock, speech.ms + faster.ms)
    return merged, {"seconds": _tenth(seconds), "slot": _tenth(slot), "speed": speed, "tooLong": seconds > slot + FIT_MARGIN}


def _s(x: float) -> str:
    return f"{x:.1f}".replace(".", ",") + " s"


async def propose_shorter(project_id: str, seg: dict[str, Any], fit: dict[str, Any]) -> None:
    """Still too long once accelerated: flagged in the line's review, with a shorter version proposed by the LLM 2."""
    max_chars = max(8, math.floor(len(seg["translation"]) * (fit["slot"] / max(fit["seconds"], 0.1)) * 0.95))
    short = await shorter_line(seg["translation"], max_chars)
    speed = f", même accélérée ×{str(fit['speed']).replace('.', ',')}" if fit.get("speed") else ""
    why = f"Trop longue pour sa place : {_s(fit['seconds'])} pour {_s(fit['slot'])} à l’écran{speed}."
    if short:
        review = {"verdict": "correction", "note": f"{why} Version courte proposée ({max_chars} caractères au plus), à approuver.",
                  "suggestion": short["translation"], "simulated": False, "provider": short["model"]}
    else:
        review = {"verdict": "correction", "note": f"{why} Raccourcissez-la : aucun modèle de langue n’est configuré pour proposer une version courte.",
                  "simulated": False, "provider": RULES_PROVIDER}
    async with connection() as conn:
        await conn.execute(
            "update public.projects set reviews = coalesce(reviews, '{}'::jsonb) || $2::jsonb where id = $1", project_id, {seg["id"]: review}
        )


def line_path(account_id: str, project_id: str, seg_id: str, mock: bool) -> str:
    """media/<compte>/<projet>/lines/<segId>.mp3 (.wav for the test audio of SAWTI_TTS_MOCK)."""
    return f"{account_id}/{project_id}/lines/{seg_id}.{'wav' if mock else 'mp3'}"
