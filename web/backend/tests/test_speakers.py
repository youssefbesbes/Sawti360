"""Characters · fixing the number of speakers (port of web/server/speakers.test.ts). In order."""

from __future__ import annotations

import re

from helpers import subset

PID = "p_bledi_5"


def added_key(p: dict) -> str:
    return next(k for k in p["characters"] if k not in ("selma", "hamza"))


def test_add_a_missed_speaker_give_it_a_line_the_lines_old_audio_is_removed(api, pg):
    r = api.post(f"/projects/{PID}/characters", pg.nour)
    assert r.status_code == 201
    p = r.json()
    added = added_key(p)
    assert re.fullmatch(r"p\d+", added)
    assert subset(p["characters"][added], {"name": "Intervenant C", "confirmed": False})
    assert "s2" in p["gens"]
    p = api.patch(f"/projects/{PID}/segments/s2", pg.nour, {"speaker": added}).json()
    assert next(s for s in p["segments"] if s["id"] == "s2")["speaker"] == added
    assert "s2" not in p["gens"]
    assert "s1" in p["gens"]
    assert any(e["action"] == "PERSONNAGE_AJOUTE" for e in pg.journal())


def test_merge_two_characters_who_are_the_same_person(api, pg):
    added = added_key(api.get(f"/projects/{PID}", pg.nour).json())
    r = api.post(f"/projects/{PID}/characters/{added}/merge", pg.nour, {"into": "hamza"})
    assert r.status_code == 200
    p = r.json()
    assert sorted(p["characters"]) == ["hamza", "selma"]
    assert added not in p["speakers"]
    assert next(s for s in p["segments"] if s["id"] == "s2")["speaker"] == "hamza"
    assert subset(pg.journal()[-1], {"action": "PERSONNAGES_FUSIONNES", "decision": "HUMAIN"})


def test_changing_a_lines_emotion_removes_its_old_audio_unknown_emotion_refused(api, pg):
    assert "s1" in api.get(f"/projects/{PID}", pg.nour).json()["gens"]
    p = api.patch(f"/projects/{PID}/segments/s1", pg.nour, {"emotion": "tristesse"}).json()
    assert next(s for s in p["segments"] if s["id"] == "s1")["emotion"] == "tristesse"
    assert "s1" not in p["gens"]
    assert api.patch(f"/projects/{PID}/segments/s1", pg.nour, {"emotion": "hurlement"}).status_code == 400


def test_refusals_committed_character_itself_unknown_other_account(api, pg):
    r = api.post(f"/projects/{PID}/characters/selma/merge", pg.nour, {"into": "hamza"})
    assert r.status_code == 409 and r.json()["error"] == "PERSONNAGE_ENGAGE"
    assert api.post(f"/projects/{PID}/characters/hamza/merge", pg.nour, {"into": "hamza"}).status_code == 400
    assert api.post(f"/projects/{PID}/characters/zz/merge", pg.nour, {"into": "hamza"}).status_code == 404
    assert api.post(f"/projects/{PID}/characters", pg.lina).status_code == 403
