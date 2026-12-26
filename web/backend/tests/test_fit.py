"""C2 · fitting a line to its slot (port of web/server/fit.test.ts). In order."""

from __future__ import annotations

import re

import pytest

from helpers import FakeGroq, subset
from sawti_api.ai import elevenlabs, groq
from sawti_api.ai.elevenlabs import Speech
from sawti_api.audio import silent_wav
from sawti_api.core.catalog import PROJECT

PID = PROJECT["id"]
speeds: list[float | None] = []


@pytest.fixture(autouse=True, scope="module")
def synthesizer():
    # 10 characters a second at normal speed: the length of the line decides.
    async def fake(_voice: str, text: str, *, speed: float | None = None, **_kw) -> Speech:
        speeds.append(speed)
        return Speech(bytes=silent_wav(len(text) / 10 / (speed or 1)), mime="audio/wav", mock=True, ms=1)

    elevenlabs.set_synthesizer_for_tests(fake)
    yield
    elevenlabs.set_synthesizer_for_tests(None)
    groq.set_groq_for_tests(None)


def say(api, pg, text: str) -> dict:
    api.patch(f"/projects/{PID}/segments/s1", pg.nour, {"translation": text})
    api.patch(f"/projects/{PID}/segments/s1", pg.nour, {"validated": True})
    speeds.clear()
    return api.post(f"/projects/{PID}/segments/s1/synthesize", pg.nour).json()["gen"]


def review_of(api, pg) -> dict:
    return api.get(f"/projects/{PID}", pg.nour).json()["reviews"]["s1"]


def test_a_line_that_fits_its_slot_is_untouched(api, pg):
    gen = say(api, pg, "Le car part à cinq heures.")
    assert subset(gen, {"status": "ok", "fit": {"seconds": 2.6, "slot": 2.7, "tooLong": False}}), gen
    assert "speed" not in gen["fit"]
    assert speeds == [None]


def test_slightly_too_long_is_spoken_again_faster_at_most_x1_15_and_fits(api, pg):
    gen = say(api, pg, "Le car part à cinq heures et demie")  # 34 characters: 3.4 s, then 2.96 s at ×1.15
    assert speeds == [None, 1.15]
    assert subset(gen, {"status": "ok", "fit": {"slot": 2.7, "speed": 1.15, "tooLong": False}})
    assert gen["fit"]["seconds"] <= 3.0


def test_far_too_long_is_flagged_short_version_proposed_never_applied_alone(api, pg):
    groq.set_groq_for_tests(FakeGroq(RuntimeError("pas de Whisper ici"), {"translation": "Le car part à 17 h 30."}))
    long = "Yassine, écoute-moi bien, le car part à cinq heures et demie précises."
    gen = say(api, pg, long)
    assert subset(gen, {"status": "ok", "fit": {"speed": 1.15, "tooLong": True}})
    review = review_of(api, pg)
    assert subset(review, {"verdict": "correction", "suggestion": "Le car part à 17 h 30.", "simulated": False})
    assert re.search(r"Trop longue pour sa place : 6,\d s pour 2,7 s à l’écran, même accélérée ×1,15", review["note"])
    p = api.get(f"/projects/{PID}", pg.nour).json()
    assert next(s for s in p["segments"] if s["id"] == "s1")["translation"] == long


def test_without_a_language_model_flagged_with_the_instruction_to_shorten_it(api, pg):
    groq.set_groq_for_tests(None)
    say(api, pg, "Yassine, écoute-moi bien, le car part à cinq heures et demie précises.")
    review = review_of(api, pg)
    assert "suggestion" not in review
    assert "Raccourcissez-la" in review["note"]
