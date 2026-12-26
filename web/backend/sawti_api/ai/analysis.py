"""
The analysis chain (IA.md § 3): Whisper's timeline (Groq), then Gemini hears the audio, sees the frames,
names the speakers and translates; a text-only fallback on Groq; then the translation pass
(Claude or Gemini text-only) within each line's character budget. 502 FOURNISSEUR_IA when nothing worked.
"""

from __future__ import annotations

import math
import re
import time
import unicodedata
from typing import Any, Awaitable, Callable

from ..core.catalog import FR_CHARS_PER_SECOND
from ..core.emotion import is_emotion
from ..errors import ApiError
from .gemini import AnalysisMedia, analyse_gemini_only, analyse_with_gemini, gemini_configured
from .groq import groq_configured, groq_json, message_of, whisper_timeline
from .prompts import GLOSSAIRE, PROMPT_TRADUCTION_TEXTE
from .schemas import AnalysisOut, AnalysisOutTimed, AnalysisSegment, Speaker, js_json
from .translate import translate_lines, translator

Step = Callable[..., Awaitable[None]]
KEY = re.compile(r"[A-Za-z0-9_-]{1,32}")
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_SILENCE = re.compile(r"^\s*\[\s*silence\s*\]\s*$", re.I)


def _r2(x: float) -> float:
    return math.floor(x * 100 + 0.5) / 100


def _clamp01(x: float) -> float:
    return min(1.0, max(0.0, x)) if isinstance(x, (int, float)) and math.isfinite(x) else 0.5


def fits_on_screen(translation: str, start: float, end: float) -> bool:
    return len(translation.strip()) / FR_CHARS_PER_SECOND <= end - start + 0.2


def _character_of(key: str, name: str, description: str) -> dict[str, Any]:
    return {"key": key, "proposedName": name, "proposedDescription": description, "name": name, "description": description,
            "confirmed": False, "useOriginal": False, "lifeStatus": "a_renseigner"}


def _norm(k: str) -> str:
    t = unicodedata.normalize("NFD", k)
    t = re.sub("[\u0300-\u036f]", "", t).lower()
    return re.sub(r"[^a-z0-9]", "", t)


def _trailing_number(k: str) -> str | None:
    m = re.search(r"(\d+)\s*$", k)
    return m.group(1) if m else None


def speaker_keys(lst: list[Speaker]) -> tuple[list[dict[str, Any]], Callable[[str], str | None]]:
    """Declared speakers with a usable key each, and a resolver for the keys the model wrote on the segments."""
    taken: set[str] = set()
    alias: dict[str, str] = {}
    by_number: dict[str, str] = {}
    declared = []
    for i, s in enumerate(lst):
        key = s.key.strip()
        if not KEY.fullmatch(key) or key in taken:
            n = i + 1
            while f"p{n}" in taken:
                n += 1
            key = f"p{n}"
        taken.add(key)
        for a in (key, s.key, s.proposedName):
            n_ = _norm(a)
            if n_ and n_ not in alias:
                alias[n_] = key
        d = _trailing_number(s.key)
        if d and str(int(d)) not in by_number:
            by_number[str(int(d))] = key
        declared.append({**s.model_dump(), "key": key})

    def resolve(k: str) -> str | None:
        hit = alias.get(_norm(k))
        if hit:
            return hit
        d = _trailing_number(k)
        return by_number.get(str(int(d))) if d else None

    return declared, resolve


def _speakers_of(lst: list[dict[str, Any]], used: list[str]) -> tuple[dict[str, Any], dict[str, Any]]:
    speakers: dict[str, Any] = {}
    characters: dict[str, Any] = {}
    i = 0
    for s in lst:
        if not KEY.fullmatch(s["key"]) or s["key"] not in used:
            continue
        name = s["proposedName"].strip() or f"Intervenant {LETTERS[i] if i < 26 else i + 1}"
        speakers[s["key"]] = {"name": name, "gender": s["gender"]}
        characters[s["key"]] = _character_of(s["key"], name, s["proposedDescription"].strip() or "Description proposée par l’IA, à confirmer.")
        i += 1
    for key in used:
        if key in speakers:
            continue
        name = f"Intervenant {LETTERS[i] if i < 26 else i + 1}"
        speakers[key] = {"name": name, "gender": "inconnu"}
        characters[key] = _character_of(key, name, "Voix repérée dans l’audio, sans description de l’IA. À confirmer.")
        i += 1
    return speakers, characters


def assemble_analysis(timeline: list[dict[str, Any]], out: AnalysisOut, no_image: bool = False) -> dict[str, Any]:
    """§ 3.3 — Gemini's proposal checked against Whisper's timeline. Pure: unit-tested."""
    declared, resolve = speaker_keys(out.speakers)
    first = declared[0]["key"] if declared else "p1"
    by_id = {s.id: s for s in out.segments}
    segments: list[dict[str, Any]] = []
    for w in timeline:
        g = by_id.get(w["id"])
        if not g:
            segments.append({"id": w["id"], "start": w["start"], "end": w["end"], "speaker": first, "source": w["text"], "confidence": 0.3,
                             "translation": "", "validated": False, "context": "Non traduit : segment absent de la réponse du modèle.", "fits": True})
            continue
        if _SILENCE.match(g.source):
            continue
        resolved = resolve(g.speaker)
        speaker = resolved or first
        notes = [g.context.strip(), "" if resolved else f"Intervenant inconnu « {g.speaker} » rattaché à {first}.", "Traduit sans image." if no_image else ""]
        translation = g.translation.strip()
        seg = {"id": w["id"], "start": w["start"], "end": w["end"], "speaker": speaker, "source": g.source.strip(), "confidence": _clamp01(g.certainty),
               "translation": translation, "validated": False, "context": " ".join(n for n in notes if n), "fits": fits_on_screen(translation, w["start"], w["end"])}
        if is_emotion(g.emotion) and g.emotion != "neutre":
            seg["emotion"] = g.emotion
        segments.append(seg)
    used = list(dict.fromkeys(s["speaker"] for s in segments))
    speakers, characters = _speakers_of(declared, used)
    return {"segments": segments, "speakers": speakers, "characters": characters, "proposals": {s["id"]: s["translation"] for s in segments}}


def assemble_timed(out: AnalysisOutTimed, duration: float) -> dict[str, Any]:
    """§ 4.6 — Gemini alone: ids given by the code, confidence fixed at 0.5 (less reliable times)."""
    ordered = []
    for s in out.segments:
        if not (math.isfinite(s.start) and math.isfinite(s.end) and s.end > s.start) or _SILENCE.match(s.source):
            continue
        st, en = _r2(max(0, s.start)), _r2(min(duration or s.end, s.end))
        if en > st:
            ordered.append((s, st, en))
    ordered.sort(key=lambda x: x[1])
    timeline = [{"id": f"s{i + 1}", "start": st, "end": en, "text": s.source} for i, (s, st, en) in enumerate(ordered)]
    as_out = AnalysisOut(
        speakers=out.speakers,
        segments=[AnalysisSegment(id=f"s{i + 1}", speaker=s.speaker, source=s.source, certainty=0.5, translation=s.translation, context=s.context, emotion=s.emotion)
                  for i, (s, _, _) in enumerate(ordered)],
    )
    a = assemble_analysis(timeline, as_out)
    a["segments"] = [{**s, "confidence": 0.5, "context": f"{s['context']} Horodatage estimé par Gemini (sans Whisper).".strip()} for s in a["segments"]]
    return a


TRANSLATION_PASS_DEADLINE_MS = 150_000
_now: Callable[[], float] = lambda: time.time() * 1000  # noqa: E731


def set_clock_for_tests(fn: Callable[[], float] | None) -> None:
    global _now
    _now = fn or (lambda: time.time() * 1000)


BY = {"claude": "Claude", "gemini": "Gemini"}


async def analyse(media: AnalysisMedia, step: Step) -> dict[str, Any]:
    """The analysis, then the translation pass. Returns {assembled, providers, notes}."""
    t0 = _now()
    r = await _analyse_chain(media, step)
    who = translator()
    if not who or not r["assembled"]["segments"]:
        return r
    if _now() - t0 > TRANSLATION_PASS_DEADLINE_MS:
        r["notes"].append("Passe de traduction sautée : l’analyse a déjà pris trop de temps.")
        return r
    await step(3, f"Traduction par {BY[who]}…")
    try:
        names = {k: v["name"] for k, v in r["assembled"]["speakers"].items()}
        lines, model = await translate_lines(who, r["assembled"]["segments"], names, media.title, media.format)
        segments = []
        for s in r["assembled"]["segments"]:
            l = lines.get(s["id"])
            if not l or not l["translation"]:
                segments.append(s)
                continue
            context = " ".join(x for x in [(s.get("context") or "").strip(), l["note"], f"Traduit par {BY[who]}."] if x)
            segments.append({**s, "translation": l["translation"], "context": context, "fits": fits_on_screen(l["translation"], s["start"], s["end"])})
        r["assembled"] = {**r["assembled"], "segments": segments, "proposals": {s["id"]: s["translation"] for s in segments}}
        r["providers"] = {**r["providers"], "llm1": model}
    except Exception as err:  # noqa: BLE001
        kept = r["providers"].get("llm1") or "l’analyse"
        r["notes"].append(f"Traduction par {BY[who]} impossible, celle de {kept} est gardée : {message_of(err)}")
    return r


async def _analyse_chain(media: AnalysisMedia, step: Step) -> dict[str, Any]:
    notes: list[str] = []
    providers: dict[str, str] = {}
    timeline: list[dict[str, Any]] | None = None

    await step(1, "Découpage des prises de parole…")
    if groq_configured():
        try:
            w = await whisper_timeline(media.audio)
            timeline = w["segments"]
            providers["bornes"] = f"{w['model']} (Groq)"
        except Exception as err:  # noqa: BLE001
            notes.append(message_of(err))
    if timeline is not None and not timeline:
        notes.append("Whisper n’a repéré aucune prise de parole.")
        timeline = None

    await step(2, f"Transcription et traduction de {len(timeline)} segments…" if timeline else "Transcription et traduction…")
    if gemini_configured():
        try:
            if timeline:
                data, model = await analyse_with_gemini(media, timeline)
                providers["asr"] = model
                providers["llm1"] = model
                await step(3, "Association des répliques aux intervenants…")
                return {"assembled": assemble_analysis(timeline, data), "providers": providers, "notes": notes}
            data_t, model = await analyse_gemini_only(media)
            providers["asr"] = f"{model} (sans Whisper)"
            providers["llm1"] = model
            await step(3, "Association des répliques aux intervenants…")
            return {"assembled": assemble_timed(data_t, media.duration), "providers": providers, "notes": notes}
        except Exception as err:  # noqa: BLE001
            notes.append(message_of(err))

    if timeline and groq_configured():
        try:
            repliques = [{"id": s["id"], "start": s["start"], "end": s["end"], "texte": s["text"]} for s in timeline]
            data, model = await groq_json(AnalysisOut, PROMPT_TRADUCTION_TEXTE, js_json({"titre": media.title, "format": media.format, "glossaire": GLOSSAIRE, "segments": repliques}))
            providers["asr"] = providers.get("bornes", "")
            providers["llm1"] = f"{model}, texte seul"
            await step(3, "Association des répliques aux intervenants…")
            return {"assembled": assemble_analysis(timeline, data, no_image=True), "providers": providers, "notes": notes}
        except Exception as err:  # noqa: BLE001
            notes.append(message_of(err))

    raise ApiError(
        502,
        "FOURNISSEUR_IA",
        f"Aucun fournisseur d’IA n’a pu analyser la vidéo : {' · '.join(notes)}" if notes else "Aucun fournisseur d’IA n’est configuré (GROQ_API_KEY, GEMINI_API_KEY).",
    )
