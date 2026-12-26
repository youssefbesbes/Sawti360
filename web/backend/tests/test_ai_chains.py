"""
B2-B4, D3 · the AI providers and their fallback chains (port of web/server/ai/{review,translate,analysis,
dossier,groq}.test.ts). Every provider is a fake that records what it is sent: no network, no cost.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from helpers import FakeClaude, FakeGemini, FakeGroq, StatusError, subset
from sawti_api.ai import analysis as analysis_mod
from sawti_api.ai import claude, gemini, groq
from sawti_api.ai.analysis import analyse
from sawti_api.ai.dossier import check_dossier
from sawti_api.ai.gemini import AnalysisMedia
from sawti_api.ai.groq import AudioInput, ProviderError, groq_json, transcribe_french, whisper_timeline
from sawti_api.ai.prompts import ASR_PROMPT
from sawti_api.ai.review import RULES_PROVIDER, review_segments
from sawti_api.ai.schemas import ReviewOut
from sawti_api.ai.translate import char_budget
from sawti_api.env import set_env_for_tests
from sawti_api.errors import ApiError


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def reset_providers():
    async def no_pause(_ms: float) -> None:
        return None

    gemini.set_pause_for_tests(no_pause)
    yield
    groq.set_groq_for_tests(None)
    gemini.set_gemini_for_tests(None)
    gemini.set_pause_for_tests(None)
    claude.set_claude_for_tests(None)
    analysis_mod.set_clock_for_tests(None)


# ------------------------------------------------------------------ B4 · review: Claude → Groq → rules


def seg(id_: str, source: str, translation: str) -> dict:
    return {"id": id_, "start": 0, "end": 3, "speaker": "p1", "source": source, "confidence": 0.9, "translation": translation, "validated": False}


DINARS = seg("s3", "خلّصت فيه 300 دينار، موش شوية!", "Je l’ai payé 30 dinars, ce n’est pas rien !")
NEGATION = seg("s5", "ما نخليهمش يسكتونا.", "Je les laisse nous faire taire.")
FINE = seg("s2", "ما عنديش وقت، نستناك قدام الدار.", "Je n’ai pas le temps, je t’attends devant la maison.")
REVIEW = {"reviews": [{"id": "s5", "verdict": "correction", "note": "Négation perdue.", "suggestion": "Je ne les laisserai pas nous faire taire."}, {"id": "s2", "verdict": "ok", "note": "Fidèle.", "suggestion": None}]}


def test_claude_first_with_structured_output_medium_effort_and_server_fallback():
    set_env_for_tests({"ANTHROPIC_API_KEY": "k", "GROQ_API_KEY": "k"})
    c = FakeClaude(REVIEW)
    claude.set_claude_for_tests(c)
    groq.set_groq_for_tests(FakeGroq({}, REVIEW))
    r = run(review_segments([NEGATION, FINE, DINARS]))
    assert r["provider"] == "claude-opus-5-5"
    assert r["reviews"]["s5"]["suggestion"] == "Je ne les laisserai pas nous faire taire."
    assert r["reviews"]["s3"]["verdict"] == "correction"
    call = c.calls[0]
    assert subset(call, {"model": "claude-opus-5-5", "max_tokens": 16000, "betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default", "output_config": {"effort": "medium"}})
    assert call["output_config"]["format"]["type"] == "json_schema" and call["output_config"]["format"]["schema"]
    assert "thinking" not in call and "temperature" not in call  # rejected by current models
    sent = json.loads(call["messages"][0]["content"])
    assert "Chiffres différents" in next(x for x in sent["repliques"] if x["id"] == "s3")["alertes"][0]


def test_a_haiku_model_goes_without_server_fallback():
    set_env_for_tests({"ANTHROPIC_API_KEY": "k", "CLAUDE_MODEL": "claude-haiku-5-5"})
    c = FakeClaude(REVIEW, model="claude-haiku-5-5")
    claude.set_claude_for_tests(c)
    run(review_segments([FINE]))
    assert "fallbacks" not in c.calls[0] and "betas" not in c.calls[0]


def test_claude_refuses_then_groq_groq_down_then_rules_no_key_then_rules():
    set_env_for_tests({"ANTHROPIC_API_KEY": "k", "GROQ_API_KEY": "k"})
    claude.set_claude_for_tests(FakeClaude(None, stop_reason="refusal"))
    groq.set_groq_for_tests(FakeGroq({}, REVIEW))
    r = run(review_segments([NEGATION, FINE]))
    assert r["provider"] == "openai/gpt-oss-120b (Groq)"
    assert "décliné" in r["notes"][0]
    groq.set_groq_for_tests(FakeGroq({}, RuntimeError("503")))
    r = run(review_segments([NEGATION, DINARS]))
    assert r["provider"] == RULES_PROVIDER
    assert r["reviews"]["s3"]["suggestion"] == "Je l’ai payé 300 dinars, ce n’est pas rien !"
    set_env_for_tests({})
    claude.set_claude_for_tests(None)
    groq.set_groq_for_tests(None)
    r = run(review_segments([DINARS]))
    assert subset(r, {"provider": RULES_PROVIDER, "notes": []})


def test_a_truncated_claude_answer_falls_back_too():
    set_env_for_tests({"ANTHROPIC_API_KEY": "k"})
    claude.set_claude_for_tests(FakeClaude(REVIEW, stop_reason="max_tokens"))
    r = run(review_segments([DINARS]))
    assert r["provider"] == RULES_PROVIDER
    assert "tronquée" in r["notes"][0]


# ------------------------------------------------------------------ B2 · Whisper on Groq


def test_whisper_called_with_language_verbose_json_prompt_and_zero_temperature():
    set_env_for_tests({"GROQ_API_KEY": "k"})
    calls: list[dict] = []

    class Tr:
        async def create(self, **kw):
            calls.append(kw)
            return {"text": "x", "segments": [{"start": 0, "end": 2, "text": "باهي", "no_speech_prob": 0.01}]}

    g = FakeGroq({})
    g.audio.transcriptions = Tr()
    groq.set_groq_for_tests(g)
    r = run(whisper_timeline(AudioInput(bytes=b"\x01\x02", mime="audio/ogg")))
    assert r == {"segments": [{"id": "s1", "start": 0, "end": 2, "text": "باهي"}], "model": "whisper-large-v3"}
    assert subset(calls[0], {"model": "whisper-large-v3", "language": "ar", "response_format": "verbose_json", "prompt": ASR_PROMPT, "temperature": 0})
    run(transcribe_french(AudioInput(bytes=b"\x01", mime="audio/webm")))
    assert subset(calls[1], {"language": "fr", "response_format": "json"})
    assert "prompt" not in calls[1]


def test_a_provider_error_comes_back_typed_for_the_fallback_chain():
    set_env_for_tests({"GROQ_API_KEY": "k"})
    groq.set_groq_for_tests(FakeGroq(StatusError("Rate limit", 429), "pas du json"))
    with pytest.raises(ProviderError) as e:
        run(whisper_timeline(AudioInput(bytes=b"\x01", mime="audio/ogg")))
    assert e.value.provider == "groq" and e.value.status == 429
    with pytest.raises(ProviderError):
        run(groq_json(ReviewOut, "s", "u"))


def test_without_key_a_typed_error_no_crash():
    set_env_for_tests({})
    with pytest.raises(ProviderError):
        run(whisper_timeline(AudioInput(bytes=b"\x01", mime="audio/ogg")))


# ------------------------------------------------------------------ B3 · analysis chain

TIMELINE = [
    {"start": 0.4, "end": 3.1, "text": "يا ياسين الكار", "no_speech_prob": 0},
    {"start": 3.4, "end": 6.2, "text": "ماعنديش وقت", "no_speech_prob": 0},
    {"start": 6.8, "end": 9.9, "text": "(bruit)", "no_speech_prob": 0},
    {"start": 10.3, "end": 12.6, "text": "أمي قالتلي", "no_speech_prob": 0},
]
OUT = {
    "speakers": [
        {"key": "p1", "proposedName": "Amel", "nameEvidence": "prononcé à 00:01 par l’autre voix", "proposedDescription": "Jeune femme pressée.", "gender": "femme"},
        {"key": "p2", "proposedName": "Intervenant B", "nameEvidence": "aucun", "proposedDescription": "Ami qui doit rentrer.", "gender": "homme"},
    ],
    "segments": [
        {"id": "s1", "speaker": "p1", "source": "يا ياسين، الكار يخرج على الخمسة و نص.", "certainty": 1.4, "translation": "Yassine, le car part à cinq heures et demie.", "context": "Elle s’adresse à lui."},
        {"id": "s2", "speaker": "p2", "source": "ما عنديش وقت، نستناك قدام الدار.", "certainty": 0.88, "translation": "Je n’ai pas le temps, je t’attends devant la maison.", "context": "Il répond."},
        {"id": "s3", "speaker": "p1", "source": "[silence]", "certainty": 0.9, "translation": "", "context": ""},
        {"id": "s9", "speaker": "p2", "source": "inventé", "certainty": 0.5, "translation": "Inventé.", "context": ""},
    ],
}
MEDIA = AnalysisMedia(audio=AudioInput(bytes=b"\x01\x02\x03", mime="audio/ogg"), frames=[{"t": 1, "bytes": b"\x09", "mime": "image/jpeg"}], title="Test", format="film", duration=13)


class Steps(list):
    async def __call__(self, n: int, d: str | None = None) -> None:
        self.append(f"{n}:{d}")


def test_whisper_plus_gemini_audio_and_images_in_one_call_models_noted():
    set_env_for_tests({"GROQ_API_KEY": "k", "GEMINI_API_KEY": "k"})
    groq.set_groq_for_tests(FakeGroq({"segments": TIMELINE}, OUT))
    g = FakeGemini(OUT)
    gemini.set_gemini_for_tests(g)
    steps = Steps()
    r = run(analyse(MEDIA, steps))
    assert r["providers"] == {"bornes": "whisper-large-v3 (Groq)", "asr": "gemini-3.8-flash", "llm1": "gemini-3.8-flash"}
    assert len(r["assembled"]["segments"]) == 3
    parts = g.calls[0]["contents"][0]["parts"]
    assert parts[0]["inline_data"]["mime_type"] == "audio/ogg"
    assert parts[1] == {"text": "Image à 1,0 s :"}
    assert json.loads(parts[-1]["text"])["segments"][0] == {"id": "s1", "start": 0.4, "end": 3.1, "texte": "يا ياسين الكار"}
    # 1 cut, 2 listen, 3 assign, then 3 again: the text-only translation pass (Gemini, free).
    assert [s.split(":")[0] for s in steps] == ["1", "2", "3", "3"]


def test_groq_down_gemini_cuts_alone_confidence_0_5():
    set_env_for_tests({"GROQ_API_KEY": "k", "GEMINI_API_KEY": "k"})
    groq.set_groq_for_tests(FakeGroq(RuntimeError("quota"), OUT))
    gemini.set_gemini_for_tests(FakeGemini({"speakers": OUT["speakers"], "segments": [{"speaker": "p1", "source": "أ", "certainty": 0.9, "translation": "A", "context": "", "start": 1, "end": 3}]}))
    r = run(analyse(MEDIA, Steps()))
    assert r["providers"]["asr"] == "gemini-3.8-flash (sans Whisper)"
    assert r["assembled"]["segments"][0]["confidence"] == 0.5
    assert "quota" in r["notes"][0]


def test_gemini_overloaded_503_retry_then_backup_model_audio_listening_kept():
    set_env_for_tests({"GROQ_API_KEY": "k", "GEMINI_API_KEY": "k"})
    groq.set_groq_for_tests(FakeGroq({"segments": TIMELINE}, OUT))
    models: list[str] = []

    class Busy(FakeGemini):
        async def generate_content(self, **kw):
            models.append(kw["model"])
            if kw["model"] == "gemini-3.8-flash":
                raise StatusError("503 high demand", 503)
            return await super().generate_content(**kw)

    gemini.set_gemini_for_tests(Busy(OUT))
    r = run(analyse(MEDIA, Steps()))
    assert models[:3] == ["gemini-3.8-flash", "gemini-3.8-flash", "gemini-flash-latest"]
    assert r["providers"]["asr"] == "gemini-flash-latest"


def test_gemini_down_groq_translates_the_text_alone_without_image():
    set_env_for_tests({"GROQ_API_KEY": "k", "GEMINI_API_KEY": "k"})
    groq.set_groq_for_tests(FakeGroq({"segments": TIMELINE}, OUT))
    gemini.set_gemini_for_tests(FakeGemini(StatusError("429 RESOURCE_EXHAUSTED", 429)))
    r = run(analyse(MEDIA, Steps()))
    assert r["providers"]["llm1"] == "openai/gpt-oss-120b (Groq), texte seul"
    assert "Traduit sans image" in r["assembled"]["segments"][0]["context"]


def test_no_provider_readable_502():
    set_env_for_tests({})
    with pytest.raises(ApiError) as e:
        run(analyse(MEDIA, Steps()))
    assert e.value.status == 502 and e.value.code == "FOURNISSEUR_IA"


# ------------------------------------------------------------------ first translation by Claude

T_MEDIA = AnalysisMedia(audio=AudioInput(bytes=b"\x01", mime="audio/ogg"), frames=[], title="Interview", format="film", duration=10)
T_WHISPER = {"segments": [{"start": 0, "end": 1.7, "text": "شنو؟", "no_speech_prob": 0}, {"start": 3.2, "end": 8.9, "text": "ما زلنا", "no_speech_prob": 0}]}
T_GEMINI = {
    "speakers": [
        {"key": "p1", "proposedName": "Intervenant A", "nameEvidence": "aucun", "proposedDescription": "pose les questions", "gender": "homme"},
        {"key": "p2", "proposedName": "Intervenant B", "nameEvidence": "aucun", "proposedDescription": "répond", "gender": "homme"},
    ],
    "segments": [
        {"id": "s1", "speaker": "p1", "source": "شنوّة تعريفك للحب؟", "certainty": 0.9, "translation": "Ta définition de l’amour ?", "context": ""},
        {"id": "s2", "speaker": "p2", "source": "ما زلنا صغار على الحب", "certainty": 0.9, "translation": "Une traduction de Gemini beaucoup trop longue pour sa place à l’écran, vraiment trop longue.", "context": ""},
    ],
}
LINES = {"lines": [{"id": "s1", "translation": "C’est quoi, l’amour, pour toi ?", "note": ""}, {"id": "s2", "translation": "On est encore trop jeunes pour l’amour.", "note": "Raccourci."}]}


def test_character_budget_14_per_second_on_screen_plus_0_2_s():
    assert char_budget({"start": 0, "end": 1.7}) == 26
    assert char_budget({"start": 3.2, "end": 8.9}) == 82


def test_claude_translates_geminis_derja_with_budget_and_becomes_llm1():
    set_env_for_tests({"GROQ_API_KEY": "k", "GEMINI_API_KEY": "k", "ANTHROPIC_API_KEY": "k"})
    groq.set_groq_for_tests(FakeGroq(T_WHISPER))
    gemini.set_gemini_for_tests(FakeGemini(T_GEMINI))
    c = FakeClaude(LINES)
    claude.set_claude_for_tests(c)
    r = run(analyse(T_MEDIA, Steps()))
    assert r["providers"]["llm1"] == "claude-opus-5-5"
    assert "gemini" in r["providers"]["asr"]
    assert [s["translation"] for s in r["assembled"]["segments"]] == ["C’est quoi, l’amour, pour toi ?", "On est encore trop jeunes pour l’amour."]
    assert "Traduit par Claude." in r["assembled"]["segments"][1]["context"]
    assert r["assembled"]["proposals"]["s2"] == "On est encore trop jeunes pour l’amour."
    sent = json.loads(c.calls[0]["messages"][0]["content"])
    assert subset(sent["repliques"][0], {"id": "s1", "qui": "Intervenant A", "max_caracteres": 26, "derja": "شنوّة تعريفك للحب؟"})


def test_claude_failing_keeps_geminis_translation_with_a_note():
    set_env_for_tests({"GROQ_API_KEY": "k", "GEMINI_API_KEY": "k", "ANTHROPIC_API_KEY": "k"})
    groq.set_groq_for_tests(FakeGroq(T_WHISPER))
    gemini.set_gemini_for_tests(FakeGemini(T_GEMINI))
    claude.set_claude_for_tests(FakeClaude(StatusError("overloaded", 529)))
    r = run(analyse(T_MEDIA, Steps()))
    assert r["assembled"]["segments"][0]["translation"] == "Ta définition de l’amour ?"
    assert "Traduction par Claude impossible" in r["notes"][-1]


def test_without_anthropic_key_gemini_translates_again_text_only_with_budgets():
    set_env_for_tests({"GROQ_API_KEY": "k", "GEMINI_API_KEY": "k"})
    groq.set_groq_for_tests(FakeGroq(T_WHISPER))
    answers = [T_GEMINI, {"lines": [{"id": "s1", "translation": "C’est quoi l’amour, pour toi ?", "note": ""}, {"id": "s2", "translation": "On est trop jeunes pour l’amour.", "note": ""}]}]
    g = FakeGemini(lambda: answers[min(len(g.calls), 2) - 1])
    gemini.set_gemini_for_tests(g)
    steps = Steps()
    r = run(analyse(T_MEDIA, steps))
    assert len(g.calls) == 2
    assert "max_caracteres" in g.calls[1]["config"]["system_instruction"]
    assert r["assembled"]["segments"][1]["translation"] == "On est trop jeunes pour l’amour."
    assert "Traduit par Gemini." in r["assembled"]["segments"][1]["context"]
    assert steps[-1] == "3:Traduction par Gemini…"


def test_analysis_already_too_long_the_translation_pass_is_skipped():
    set_env_for_tests({"GROQ_API_KEY": "k", "GEMINI_API_KEY": "k"})
    groq.set_groq_for_tests(FakeGroq(T_WHISPER))
    gemini.set_gemini_for_tests(FakeGemini(T_GEMINI))
    t = {"v": 0}

    def clock() -> float:
        t["v"] += 200_000
        return t["v"]

    analysis_mod.set_clock_for_tests(clock)
    r = run(analyse(T_MEDIA, Steps()))
    assert r["assembled"]["segments"][0]["translation"] == "Ta définition de l’amour ?"
    assert "sautée" in r["notes"][-1]


# ------------------------------------------------------------------ D3 · dossier: Gemini → Claude → verification

DOSSIER = {"documentReadable": True, "extractedPerson": "Mohamed B.", "extractedRole": "le conteur de l’épisode (le grand-père)", "nameMatchesDeclared": True, "matchedCharacterKey": "jeddi", "proposedOutcome": "correspondance", "videoFinding": "", "explanation": "Le rôle écrit correspond à Jeddi."}
D_INPUT = {"document": {"bytes": b"%PDF", "mime": "application/pdf"}, "declaredName": "Mohamed B.", "declaredRole": "le grand-père", "targetKey": "jeddi", "characters": [], "frames": []}


def test_gemini_reads_the_pdf_then_claude_then_verification_never_a_match_without_model():
    set_env_for_tests({"GEMINI_API_KEY": "k", "ANTHROPIC_API_KEY": "k"})
    g = FakeGemini(DOSSIER)
    gemini.set_gemini_for_tests(g)
    r = run(check_dossier(D_INPUT))
    assert subset(r["check"], {"outcome": "correspondance", "provider": "gemini-3.8-flash"})
    assert g.calls[0]["contents"][0]["parts"][0]["inline_data"]["mime_type"] == "application/pdf"

    gemini.set_gemini_for_tests(FakeGemini(RuntimeError("quota")))
    c = FakeClaude({**DOSSIER, "documentReadable": False})
    claude.set_claude_for_tests(c)
    r = run(check_dossier(D_INPUT))
    assert subset(r["check"], {"outcome": "verification", "provider": "claude-opus-5-5"})
    assert "quota" in r["notes"][0]
    assert c.calls[0]["messages"][0]["content"][0]["type"] == "document"
    assert c.calls[0]["messages"][0]["content"][0]["source"]["media_type"] == "application/pdf"

    set_env_for_tests({})
    gemini.set_gemini_for_tests(None)
    claude.set_claude_for_tests(None)
    r = run(check_dossier(D_INPUT))
    assert subset(r["check"], {"outcome": "verification", "provider": "aucun modèle disponible"})
