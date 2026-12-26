"""Voice settings by emotion and synthesized audio length (port of web/server/ai/emotion.test.ts and audio.test.ts)."""

from __future__ import annotations

import pytest

from sawti_api.ai.analysis import assemble_analysis
from sawti_api.ai.elevenlabs import voice_settings
from sawti_api.ai.schemas import AnalysisOut
from sawti_api.audio import audio_seconds, mp3_seconds, silent_wav, wav_seconds
from sawti_api.core.emotion import EMOTION_KEYS, EMOTIONS


def test_neutral_keeps_the_previous_settings():
    assert voice_settings() == {"stability": 0.55, "similarity_boost": 0.75, "style": 0, "use_speaker_boost": True}


def test_each_emotion_changes_the_voice_rhythm_bounded_0_7_to_1_2():
    for k in EMOTION_KEYS:
        if k == "neutre":
            continue
        v = voice_settings(emotion=k)
        assert v["style"] > 0
        assert 0.7 <= v.get("speed", 1) <= 1.2
    assert voice_settings(emotion="colere")["stability"] < EMOTIONS["neutre"]["stability"]
    assert voice_settings(emotion="tristesse")["speed"] < 1


def test_fit_speed_adds_to_the_emotions_rhythm_never_above_1_2():
    assert voice_settings(emotion="tristesse", speed=1.1)["speed"] == 1.01
    assert voice_settings(emotion="enthousiasme", speed=1.15)["speed"] == 1.2


def test_analysis_keeps_the_heard_emotion_unknown_or_neutral_is_not_written():
    speakers = [{"key": "p1", "proposedName": "A", "nameEvidence": "aucun", "proposedDescription": "", "gender": "inconnu"}]

    def seg(id_: str, emotion: str) -> dict:
        return {"id": id_, "speaker": "p1", "source": "س", "certainty": 0.9, "translation": "T", "context": "", "emotion": emotion}

    timeline = [{"id": id_, "start": i * 2, "end": i * 2 + 1.5, "text": "x"} for i, id_ in enumerate(["s1", "s2", "s3"])]
    out = AnalysisOut.model_validate({"speakers": speakers, "segments": [seg("s1", "tristesse"), seg("s2", "neutre"), seg("s3", "hurlement")]})
    a = assemble_analysis(timeline, out)
    assert [s.get("emotion") for s in a["segments"]] == ["tristesse", None, None]


def fake_mp3(frames: int, id3: int = 0) -> bytes:
    """N frames of MPEG-1 Layer III, 128 kbps, 44.1 kHz (417 or 418 bytes each), optionally after an ID3v2 tag."""
    parts = bytearray()
    if id3:
        parts += bytes([0x49, 0x44, 0x33, 4, 0, 0, 0, 0, (id3 >> 7) & 0x7F, id3 & 0x7F]) + bytes(id3)
    for f in range(frames):
        padding = 1 if f % 3 == 0 else 0
        parts += bytes([0xFF, 0xFB, 0x90 | (padding << 1), 0x64]) + bytes([0x55]) * (417 + padding - 4)
    return bytes(parts)


def test_wav_exact_length_from_headers():
    assert wav_seconds(silent_wav(2.5)) == pytest.approx(2.5, abs=1e-3)
    assert audio_seconds(silent_wav(0.6), "audio/wav") == pytest.approx(0.6, abs=1e-3)
    assert wav_seconds(bytes([1, 2, 3])) is None


def test_mp3_sum_of_frames_id3_tag_ignored():
    assert mp3_seconds(fake_mp3(100)) == pytest.approx(100 * 1152 / 44100, abs=1e-3)
    assert mp3_seconds(fake_mp3(50, 300)) == pytest.approx(50 * 1152 / 44100, abs=1e-3)
    assert audio_seconds(fake_mp3(10), "audio/mpeg") == pytest.approx(10 * 1152 / 44100, abs=1e-3)
    assert mp3_seconds(b"pas un mp3") is None
