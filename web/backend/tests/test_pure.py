"""Pure logic ported from the TypeScript server: same results as its unit tests."""

from sawti_api.ai.analysis import assemble_analysis, speaker_keys
from sawti_api.ai.groq import clean_segments, turns_from_words
from sawti_api.ai.review import merge_review, rules_review
from sawti_api.ai.schemas import AnalysisOut, ReviewItem
from sawti_api.ai.voicecheck import match_of, measures_problem
from sawti_api.ai.wer import word_error_rate
from sawti_api.audio import silent_wav, wav_seconds
from sawti_api.core.audit import GENESIS, entry_hash, verify_chain
from sawti_api.core.canonical import canonical_json, js_number
from sawti_api.core.crypto import DEMO_PUBLIC_KEY, license_payload, sign_text, verify_license, verify_text
from sawti_api.errors import ApiError
from sawti_api.storage import assert_own_path, plan_upload

import pytest


def test_canonical_json_matches_javascript():
    assert canonical_json({"b": 1, "a": [1.5, 2.0, None], "c": "é"}) == '{"a":[1.5,2,null],"b":1,"c":"é"}'
    assert js_number(1e21) == "1e+21" and js_number(0.1) == "0.1" and js_number(-0.0) == "0"


def test_signature_round_trip_with_demo_key():
    sig = sign_text("bonjour")
    assert verify_text("bonjour", sig, DEMO_PUBLIC_KEY)
    assert not verify_text("bonsoir", sig, DEMO_PUBLIC_KEY)


def test_seed_licence_signature_verifies():
    from sawti_api.core.catalog import seed_licenses

    lic = seed_licenses()[0]
    signed = {**lic, "signature": sign_text(license_payload(lic))}
    assert verify_license(signed)


def test_audit_chain():
    e0 = {"index": 0, "timestamp": "2026-01-01T00:00:00+00:00", "actor": "a", "action": "X", "payload_hash": "0" * 64, "decision": "", "prev_hash": GENESIS}
    e0["entry_hash"] = entry_hash(e0)
    assert verify_chain([e0])["ok"]


def test_clean_segments_merges_short_turns():
    out = clean_segments([{"start": 0, "end": 2, "text": "a"}, {"start": 2, "end": 2.3, "text": "b"}, {"start": 3, "end": 5, "text": "c", "no_speech_prob": 0.9}])
    assert out == [{"id": "s1", "start": 0, "end": 2.3, "text": "a b"}]


def test_turns_split_on_question():
    words = [{"word": w, "start": i * 0.3, "end": i * 0.3 + 0.25} for i, w in enumerate(["ça", "va", "bien", "toi?", "oui", "très", "bien"])]
    turns = turns_from_words(words)
    assert len(turns) == 2 and turns[0]["text"].endswith("toi?")


def test_speaker_keys_resolve_variants():
    out = AnalysisOut.model_validate({"speakers": [
        {"key": "p1", "proposedName": "Sami", "nameEvidence": "", "proposedDescription": "", "gender": "homme"},
        {"key": "p2", "proposedName": "Nour", "nameEvidence": "", "proposedDescription": "", "gender": "femme"},
    ], "segments": []})
    _, resolve = speaker_keys(out.speakers)
    assert resolve("Speaker_2") == "p2" and resolve("sami") == "p1" and resolve("P01") == "p1"


def test_assemble_analysis_keeps_whisper_times():
    out = AnalysisOut.model_validate({"speakers": [{"key": "p1", "proposedName": "", "nameEvidence": "", "proposedDescription": "", "gender": "inconnu"}],
                                      "segments": [{"id": "s1", "speaker": "p1", "source": "برشا", "certainty": 2, "translation": "Beaucoup", "context": "", "emotion": "joie"}]})
    a = assemble_analysis([{"id": "s1", "start": 0, "end": 1, "text": ""}, {"id": "s2", "start": 1, "end": 2, "text": "x"}], out)
    assert a["segments"][0]["confidence"] == 1 and a["segments"][0]["emotion"] == "joie"
    assert a["segments"][1]["confidence"] == 0.3 and a["speakers"]["p1"]["name"] == "Intervenant A"


def test_rules_review_swaps_numbers():
    r = rules_review({"source": "عندي 300 دينار", "translation": "J'ai 200 dinars"})
    assert r["verdict"] == "correction" and r["suggestion"] == "J'ai 300 dinars"


def test_merge_review_flags_rule_alerts():
    llm = ReviewItem(id="s1", verdict="ok", note="", suggestion=None)
    assert merge_review({"source": "5", "translation": "6"}, llm, "m")["verdict"] == "correction"


def test_wer_and_voice_check():
    assert word_error_rate("Le chat dort.", "le chat dort") == 0
    assert match_of(0.2) == "correspondance" and match_of(0.4) == "a_verifier" and match_of(0.9) == "non_conforme"
    assert measures_problem({"duration": 2, "peak": 0.5, "rms": 0.1}, 3).startswith("Enregistrement trop court")


def test_silent_wav_duration():
    assert abs(wav_seconds(silent_wav(1.5)) - 1.5) < 0.001


def test_upload_rules():
    plan = plan_upload(kind="audio", account_id="u1", content_type="video/webm;codecs=opus", size=100, project_id="v_abc")
    assert plan == {"bucket": "media", "path": "u1/v_abc/audio.webm", "contentType": "audio/webm"}
    with pytest.raises(ApiError) as e:
        plan_upload(kind="frame", account_id="u1", content_type="image/jpeg", size=2 * 1024 * 1024, project_id="v_abc", t=0)
    assert e.value.status == 413
    with pytest.raises(ApiError):
        assert_own_path("u2/x/a.wav", "u1")
