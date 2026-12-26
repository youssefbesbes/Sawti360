"""A10 · voice owner space (port of web/server/owner.test.ts). Tests run in order."""

from __future__ import annotations

import re

import pytest

from helpers import subset
from sawti_api.ai import elevenlabs
from sawti_api.ai.elevenlabs import Speech
from sawti_api.core.catalog import PROJECT, voice_by_id
from sawti_api.core.crypto import verify_license

PID = PROJECT["id"]
PROFILE = {"publicName": "Sami B.", "pseudonym": True, "languages": ["Français", "Arabe tunisien"], "description": "Voix grave.", "price": 80, "conditions": "Pas de publicité.", "availability": "disponible", "sampleText": "Bonjour", "tags": ["grave"]}


@pytest.fixture(scope="module")
def sami(pg):
    return pg.create_user("sami@exemple.tn", {"name": "Sami Ben Ali"})


@pytest.fixture(autouse=True, scope="module")
def synthesizer():
    async def fake(_voice: str, text: str, **_kw) -> Speech:
        return Speech(bytes=text.encode("utf-8"), mime="audio/mpeg", mock=False, ms=5)

    elevenlabs.set_synthesizer_for_tests(fake)
    yield
    elevenlabs.set_synthesizer_for_tests(None)


def notices(pg, account: str) -> list[str]:
    return [n["title"] for n in pg.rows("select title from public.notifications where account_id = $1::uuid order by at desc, id desc", account)]


def test_too_short_reading_is_refused_by_the_check_no_passport(api, pg, sami):
    api.store.files[("samples", f"{sami}/sample-1.webm")] = (bytes([1, 2, 3]), "audio/webm")
    r = api.post("/owner/voice", sami, {"profile": PROFILE, "samplePath": f"{sami}/sample-1.webm", "duration": 5.2, "peak": 0.6, "rms": 0.1})
    assert r.status_code == 202
    j = api.get(f"/jobs/{r.json()['jobId']}", sami).json()
    assert j["status"] == "error"
    assert "8 s" in j["error"]
    assert pg.rows("select 1 from public.voice_profiles where account_id = $1::uuid", sami) == []


def test_sample_path_of_another_account_is_400(api, pg, sami):
    assert api.post("/owner/voice", sami, {"profile": PROFILE, "samplePath": f"{pg.lina}/sample-1.webm", "duration": 12, "peak": 0.6, "rms": 0.1}).status_code == 400


def test_creation_publishes_profile_signs_licence_journals_one_voice_per_account(api, pg, sami):
    api.store.files[("samples", f"{sami}/sample-2.webm")] = (bytes([4, 5, 6, 7]), "audio/webm")
    r = api.post("/owner/voice", sami, {"profile": PROFILE, "samplePath": f"{sami}/sample-2.webm", "duration": 12.4, "peak": 0.6, "rms": 0.12})
    j = api.get(f"/jobs/{r.json()['jobId']}", sami).json()
    assert subset(j, {"status": "done", "kind": "voice_check"}), j
    boot = api.get("/bootstrap", sami).json()
    owned = boot["ownedVoices"][sami]
    assert re.fullmatch(r"v_user_[0-9a-f]{8}", owned["voiceId"])
    assert subset(owned["profile"], {"publicName": "Sami B.", "price": 80, "availability": "disponible"})
    lic = next(l for l in boot["licenses"] if l["voice_id"] == owned["voiceId"])
    assert subset(lic, {"holder_name": "Sami B.", "owner_share": 0.7, "status": "active", "demo": False})
    assert verify_license(lic)
    row = pg.row("select eleven_voice_id, published from public.voice_profiles where account_id = $1::uuid", sami)
    assert row == {"eleven_voice_id": voice_by_id("v_neutre")["eleven_voice_id"], "published": True}
    assert owned["voiceId"] in [v["voiceId"] for v in api.get("/voices", pg.nour).json()]
    assert subset(pg.journal()[-1], {"action": "PASSEPORT_DE_VOIX_CREE", "actor": "Sami Ben Ali", "decision": "CREE"})
    assert api.post("/owner/voice", sami, {"profile": PROFILE, "samplePath": f"{sami}/sample-2.webm", "duration": 12, "peak": 0.6, "rms": 0.1}).status_code == 409


def test_profile_and_price_edited_unknown_field_400_without_passport_404(api, pg, sami):
    r = api.patch("/owner/voice/profile", sami, {"price": 120, "description": "Voix grave, rythme lent."})
    assert r.status_code == 200
    assert subset(r.json()["profile"], {"price": 120, "description": "Voix grave, rythme lent.", "publicName": "Sami B."})
    assert pg.journal()[-1]["action"] == "PROFIL_PUBLIC_MIS_A_JOUR"
    assert api.patch("/owner/voice/profile", sami, {"accountId": pg.nour}).status_code == 400
    assert api.patch("/owner/voice/profile", pg.nour, {"price": 1}).status_code == 404


def test_rules_signed_again_a_banned_use_stays_refused(api, pg):
    before = next(l for l in api.get("/bootstrap", pg.lina).json()["licenses"] if l["license_id"] == "VL-2026-0001")
    r = api.patch("/owner/voice/rules", pg.lina, {"allowed_uses": ["doublage_film", "doublage_video_en_ligne", "contenu_politique"], "forbidden_themes": ["politique", "religion", "alcool_paris"]})
    assert r.status_code == 200
    lic = r.json()
    assert lic["allowed_uses"] == ["doublage_film", "doublage_video_en_ligne"]
    assert lic["forbidden_themes"] == ["politique", "religion", "alcool_paris"]
    assert lic["signature"] != before["signature"]
    assert verify_license(lic)
    assert subset(pg.journal()[-1], {"action": "PASSEPORT_MIS_A_JOUR", "decision": "SIGNE"})
    assert api.patch("/owner/voice/rules", pg.lina, {"allowed_uses": ["contenu_intime"], "forbidden_themes": []}).status_code == 400


def test_revocation_notifies_creators_refuses_next_generation_then_reinstate(api, pg, sami):
    api.patch(f"/projects/{PID}/segments/s1", pg.nour, {"validated": True})
    assert api.post(f"/projects/{PID}/segments/s1/synthesize", pg.nour).json()["gen"]["status"] == "ok"
    assert api.post("/owner/licenses/VL-2026-0001/revoke", sami).status_code == 403
    r = api.post("/owner/licenses/VL-2026-0001/revoke", pg.lina)
    assert r.status_code == 200
    assert r.json()["status"] == "revoked" and isinstance(r.json()["revoked_at"], str)
    assert subset(pg.journal()[-1], {"action": "LICENCE_REVOQUEE", "decision": "REVOQUEE"})
    assert notices(pg, pg.nour)[0] == "Lina M. a révoqué sa licence"
    assert "Lina M. a révoqué sa licence" not in notices(pg, pg.lina)
    refused = api.post(f"/projects/{PID}/segments/s1/synthesize", pg.nour).json()
    assert subset(refused["gen"], {"status": "refused", "decision": {"reason_code": "LICENCE_REVOQUEE"}})
    assert next(v for v in api.get("/voices", pg.nour).json() if v["voiceId"] == "v_lina")["availability"] == "indisponible"
    back = api.post("/owner/licenses/VL-2026-0001/reinstate", pg.lina).json()
    assert subset(back, {"status": "active", "revoked_at": None})
    assert pg.journal()[-1]["action"] == "LICENCE_RETABLIE"
    assert api.post(f"/projects/{PID}/segments/s1/synthesize", pg.nour).json()["gen"]["status"] == "ok"
