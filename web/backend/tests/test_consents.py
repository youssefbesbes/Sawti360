"""D2, D3 · consents of living people and family dossiers (port of web/server/autorisations.test.ts). In order."""

from __future__ import annotations

import json
import re

import pytest

from conftest import NOUR_EMAIL
from helpers import FakeGemini, subset
from sawti_api.ai import gemini

EXTRA_ENV = {"GEMINI_API_KEY": "k"}
state: dict = {}
BASE = {
    "documentReadable": True,
    "extractedPerson": "Mohamed B.",
    "extractedRole": "le conteur de l’épisode (le grand-père)",
    "nameMatchesDeclared": True,
    "matchedCharacterKey": "jeddi",
    "proposedOutcome": "correspondance",
    "videoFinding": "Le grand-père raconte ses souvenirs du souk.",
    "explanation": "Le rôle écrit correspond à Jeddi.",
}


@pytest.fixture(autouse=True, scope="module")
def fake_gemini():
    state["answer"] = BASE
    gemini.set_gemini_for_tests(FakeGemini(lambda: state["answer"]))
    yield
    gemini.set_gemini_for_tests(None)


def token_of(url: str) -> str:
    return url.split("/consentement/")[1]


# ------------------------------------------------------------------ D2


def test_d2_request_sent_secure_link_by_mail_returned_once_journaled(api, pg):
    r = api.post("/projects/p_bledi_5/characters/hamza/consent", pg.nour, {"email": "Hamza@Exemple.tn", "registered": False})
    assert r.status_code == 201
    body = r.json()
    state["token"] = token = token_of(body["consentUrl"])
    assert re.fullmatch(r"[0-9a-f]{64}", token)
    assert body["mail"] is True
    assert subset(body["project"]["characters"]["hamza"]["living"], {"status": "en_attente", "email": "hamza@exemple.tn", "registered": False})
    assert token not in json.dumps(body["project"])
    assert api.mails[-1].to == "hamza@exemple.tn"
    assert api.mails[-1].subject == "Nour Films demande votre accord pour utiliser votre voix"
    assert f"/consentement/{token}" in api.mails[-1].text
    assert subset(pg.journal("p_bledi_5")[-1], {"action": "CONSENTEMENT_DEMANDE", "decision": "EN_ATTENTE"})


def test_d2_public_page_opens_without_account_accepting_needs_the_voice_passport_first(api):
    page = api.get(f"/public/consents/{state['token']}").json()
    assert subset(page, {"projectTitle": "Bledi, épisode 5", "creatorName": "Nour Films", "characterName": "Hamza", "status": "en_attente", "registered": False, "voiceCreated": False})
    assert len(page["paragraph"]) > 80
    assert api.post(f"/public/consents/{state['token']}/decision", None, {"accept": True}).status_code == 409


def test_d2_the_person_creates_their_voice_passport_checked_not_published(api, pg):
    token = state["token"]
    ticket = api.post("/public/uploads", None, {"token": token, "contentType": "audio/webm", "size": 9000}).json()
    api.store.files[("samples", ticket["path"])] = (bytes([26, 69, 223, 163]), "audio/webm")
    short = api.post(f"/public/consents/{token}/voice-passport", None, {"samplePath": ticket["path"], "duration": 1.2, "peak": 0.5, "rms": 0.1}).json()
    assert "trop court" in api.get(f"/public/jobs/{short['jobId']}").json()["error"]
    assert api.post(f"/public/consents/{token}/voice-passport", None, {"samplePath": "autre/sample.webm", "duration": 5, "peak": 0.5, "rms": 0.1}).status_code == 400
    ok = api.post(f"/public/consents/{token}/voice-passport", None, {"samplePath": ticket["path"], "duration": 6.4, "peak": 0.62, "rms": 0.18}).json()
    assert api.get(f"/public/jobs/{ok['jobId']}").json()["status"] == "done"
    assert api.get(f"/public/consents/{token}").json()["voiceCreated"] is True
    assert pg.rows("select published, account_id from public.voice_profiles where voice_id like 'v_c_%'") == [{"published": False, "account_id": None}]
    assert not any(v["voiceId"].startswith("v_c_") for v in api.get("/voices", pg.nour).json())


def test_d2_agreement_authorises_notifies_and_mails_the_creator_second_answer_409(api, pg):
    token = state["token"]
    assert api.post(f"/public/consents/{token}/decision", None, {"accept": True}).json() == {"status": "autorisee"}
    p = api.get("/projects/p_bledi_5", pg.nour).json()
    assert subset(p["characters"]["hamza"]["living"], {"status": "autorisee", "registered": True})
    assert api.mails[-1].to == NOUR_EMAIL and api.mails[-1].subject == "Hamza a accepté votre demande"
    assert pg.val("select title from public.notifications where account_id = $1::uuid order by at desc limit 1", pg.nour) == "Hamza a donné son consentement"
    assert api.post(f"/public/consents/{token}/decision", None, {"accept": False}).status_code == 409


def test_d2_a_new_request_replaces_the_old_link_a_refusal_blocks(api, pg):
    first = token_of(api.post("/projects/p_bledi_5/characters/selma/consent", pg.nour, {"email": "s@x.tn", "registered": True}).json()["consentUrl"])
    second = token_of(api.post("/projects/p_bledi_5/characters/selma/consent", pg.nour, {"email": "s@x.tn", "registered": True}).json()["consentUrl"])
    assert api.get(f"/public/consents/{first}").status_code == 404
    assert api.post(f"/public/consents/{second}/decision", None, {"accept": False}).json() == {"status": "refusee"}
    assert api.get("/projects/p_bledi_5", pg.nour).json()["characters"]["selma"]["living"]["status"] == "refusee"


# ------------------------------------------------------------------ D3


def send_dossier(api, pg, h: str):
    path = f"{pg.nour}/p_hkeyet_jeddi/jeddi/{h}.pdf"
    api.store.files[("dossiers", path)] = (bytes([37, 80, 68, 70]), "application/pdf")
    return api.post("/projects/p_hkeyet_jeddi/characters/jeddi/dossier", pg.nour, {
        "path": path, "deceasedName": "Mohamed B.", "declaredRole": "Le conteur de l’épisode",
        "fileName": "autorisation.pdf", "fileSize": 1200, "fileType": "application/pdf", "fileHash": h,
    })


def test_d3_match_then_human_validation_journaled_document_never_returned(api, pg):
    state["answer"] = BASE
    r = send_dossier(api, pg, "a" * 64)
    assert r.status_code == 202
    d = r.json()["project"]["characters"]["jeddi"]["dossier"]
    assert d["status"] == "recu" and re.fullmatch(r"DF-2026-\d{5}", d["reference"])
    p = api.get("/projects/p_hkeyet_jeddi", pg.nour).json()
    assert subset(p["characters"]["jeddi"]["dossier"], {"status": "correspondance", "check": {"outcome": "correspondance", "simulated": False, "provider": "gemini-3.8-flash"}})
    assert f"{pg.nour}/p_hkeyet_jeddi/jeddi/" not in json.dumps(p)
    p = api.post("/projects/p_hkeyet_jeddi/characters/jeddi/dossier/validate", pg.nour).json()
    assert subset(p["characters"]["jeddi"]["dossier"], {"status": "valide", "validatedBy": "Nour Films"})
    actions = [f"{e['action']}:{e['decision']}" for e in pg.journal("p_hkeyet_jeddi")]
    assert actions[-3:] == ["DOSSIER_FAMILIAL_RECU:RECU", "CONTROLE_COHERENCE:CORRESPONDANCE", "DOSSIER_FAMILIAL_VALIDE:VALIDE"]


def test_d3_narrator_role_is_inconsistent_unreadable_document_needs_verification(api, pg):
    state["answer"] = {**BASE, "extractedRole": "la narratrice", "matchedCharacterKey": "narr"}
    send_dossier(api, pg, "b" * 64)
    p = api.get("/projects/p_hkeyet_jeddi", pg.nour).json()
    assert p["characters"]["jeddi"]["dossier"]["status"] == "incoherence"
    assert api.post("/projects/p_hkeyet_jeddi/characters/jeddi/dossier/validate", pg.nour).status_code == 409
    state["answer"] = {**BASE, "documentReadable": False, "extractedRole": ""}
    send_dossier(api, pg, "c" * 64)
    p = api.get("/projects/p_hkeyet_jeddi", pg.nour).json()
    assert p["characters"]["jeddi"]["dossier"]["status"] == "verification"
    p = api.post("/projects/p_hkeyet_jeddi/characters/jeddi/dossier/complementary", pg.nour).json()
    assert p["characters"]["jeddi"]["dossier"]["complementaryRequestedAt"]
    p = api.delete("/projects/p_hkeyet_jeddi/characters/jeddi/dossier", pg.nour).json()
    assert p["characters"]["jeddi"]["dossier"] == {"status": "manquant", "deceasedName": "Mohamed B.", "declaredRole": "Le conteur de l’épisode"}


def test_d3_a_path_outside_the_character_is_refused(api, pg):
    r = api.post("/projects/p_hkeyet_jeddi/characters/jeddi/dossier", pg.nour, {
        "path": f"{pg.nour}/p_hkeyet_jeddi/narr/{'d' * 64}.pdf", "deceasedName": "X", "declaredRole": "Y",
        "fileName": "x.pdf", "fileSize": 10, "fileType": "application/pdf", "fileHash": "d" * 64,
    })
    assert r.status_code == 400
