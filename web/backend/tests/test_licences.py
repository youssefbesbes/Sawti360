"""A7 · licences and payments (port of web/server/licences.test.ts). Tests run in order and share state."""

from __future__ import annotations

import re

from conftest import LINA_EMAIL, NOUR_EMAIL
from helpers import subset

state: dict[str, str] = {}


def notices(pg, account: str) -> list[str]:
    return [f"{n['space']}:{n['title']}" for n in pg.rows("select title, space from public.notifications where account_id = $1::uuid order by at desc", account)]


def test_voices_published_profiles_revoked_licence_unavailable(api, pg):
    voices = api.get("/voices", pg.nour).json()
    assert sorted(v["voiceId"] for v in voices) == ["v_hedi", "v_lina", "v_maya", "v_sami"]
    assert next(v for v in voices if v["voiceId"] == "v_hedi")["availability"] == "indisponible"


def test_request_to_lina_notifies_mails_journals_and_assigns_the_voice(api, pg):
    r = api.post("/license-requests", pg.nour, {"projectId": "p_bledi_5", "characterKey": "hamza", "voiceId": "v_lina", "message": "Pour Hamza."})
    assert r.status_code == 201
    body = r.json()
    state["lina"] = body["request"]["id"]
    assert subset(body["request"], {"status": "envoyee", "payment": "en_attente", "price": 120, "creator": "Nour Films", "token": ""})
    assert "licenceUrl" not in body or body["licenceUrl"] is None
    assert body["mail"] is True
    assert body["project"]["speakerVoices"]["hamza"] == "v_lina"
    last = api.mails[-1]
    assert last.to == LINA_EMAIL and last.subject == "Nouvelle demande de licence de Nour Films"
    assert re.search(r"https://sawti\.test/licence/[0-9a-f]{64}", last.text)
    assert "owner:Nouvelle demande de licence" in notices(pg, pg.lina)
    assert pg.journal("p_bledi_5")[-1]["action"] == "LICENCE_DEMANDEE"
    assert api.post("/license-requests", pg.nour, {"projectId": "p_bledi_5", "characterKey": "hamza", "voiceId": "v_hedi"}).status_code == 409


def test_request_to_sami_without_account_returns_the_link_to_the_creator(api, pg):
    body = api.post("/license-requests", pg.nour, {"projectId": "p_bledi_5", "characterKey": "selma", "voiceId": "v_sami", "message": ""}).json()
    assert body["request"]["payment"] == "non_requis"
    assert body["mail"] is False
    state["sami"] = body["licenceUrl"].split("/licence/")[1]
    assert re.fullmatch(r"[0-9a-f]{64}", state["sami"])


def test_lina_accepts_signed_in_others_refused_second_decision_conflicts(api, pg):
    rid = state["lina"]
    assert api.post(f"/license-requests/{rid}/decision", pg.stranger, {"accept": True}).status_code == 403
    r = api.post(f"/license-requests/{rid}/decision", pg.lina, {"accept": True})
    assert r.status_code == 200
    assert r.json()["status"] == "acceptee"
    assert re.fullmatch(r"LP-2026-\d{4}", r.json()["reference"])
    assert "creator:Lina M. a accepté votre demande" in notices(pg, pg.nour)
    assert api.mails[-1].to == NOUR_EMAIL and api.mails[-1].subject == "Lina M. a accepté votre demande"
    assert api.post(f"/license-requests/{rid}/decision", pg.lina, {"accept": False}).status_code == 409


def test_public_link_without_account_read_then_refuse_second_answer_conflicts(api, pg):
    tok = state["sami"]
    g = api.get(f"/public/licences/{tok}")
    assert g.status_code == 200
    assert subset(g.json(), {"ownerName": "Sami K.", "projectFormat": "film", "request": {"status": "envoyee", "characterName": "Selma"}})
    assert api.post(f"/public/licences/{tok}/decision", None, {"accept": False}).json()["status"] == "refusee"
    assert api.post(f"/public/licences/{tok}/decision", None, {"accept": True}).status_code == 409
    assert api.get(f"/public/licences/{'0' * 64}").status_code == 404


def test_demo_expiry_expires_the_request_and_acceptance_is_gone(api, pg):
    rid = api.post("/license-requests", pg.nour, {"projectId": "p_bledi_5", "characterKey": "selma", "voiceId": "v_lina"}).json()["request"]["id"]
    assert api.post(f"/license-requests/{rid}/expire", pg.stranger).status_code == 403
    assert api.post(f"/license-requests/{rid}/expire", pg.nour).json()["status"] == "expiree"
    d = api.post(f"/license-requests/{rid}/decision", pg.lina, {"accept": True})
    assert d.status_code == 410
    assert d.json()["error"] == "EXPIRE"
    assert "creator:Demande expirée après 72 h" in notices(pg, pg.nour)


def test_pay_confirms_at_once_for_free_simulated_failure_and_rules(api, pg):
    rid = state["lina"]
    r = api.post("/payments", pg.nour, {"kind": "licence", "requestId": rid})
    assert r.status_code == 200
    body = r.json()
    assert subset(body["payment"], {"kind": "licence", "amount": 120, "charged": 0, "status": "confirme", "method": "prototype_gratuit"})
    assert body["request"]["payment"] == "confirme"
    assert body["balance"] == 100000
    assert "owner:Licence payée" in notices(pg, pg.lina)
    assert api.post("/payments", pg.nour, {"kind": "licence", "requestId": rid}).status_code == 409
    assert api.post("/payments", pg.stranger, {"kind": "licence", "requestId": rid}).status_code == 403
    req2 = api.post("/license-requests", pg.nour, {"projectId": "le_dernier_car_extrait", "characterKey": "yassine", "voiceId": "v_lina"}).json()["request"]["id"]
    assert api.post("/payments", pg.nour, {"kind": "licence", "requestId": req2}).status_code == 409
    api.post(f"/license-requests/{req2}/decision", pg.lina, {"accept": True})
    failed = api.post("/payments", pg.nour, {"kind": "licence", "requestId": req2, "simulateFailure": True}).json()
    assert failed["request"]["payment"] == "echoue"
    assert pg.journal("le_dernier_car_extrait")[-1]["action"] == "PAIEMENT_ECHOUE"


def test_changing_plan_credits_the_plan_tokens_balance_follows_the_ledger(api, pg):
    body = api.post("/payments", pg.nour, {"kind": "jetons", "plan": "studio"}).json()
    assert subset(body, {"balance": 600000, "plan": "studio", "payment": {"kind": "jetons", "tokens": 500000, "charged": 0}})
    assert subset(api.get("/me", pg.nour).json(), {"plan": "studio", "balance": 600000})
