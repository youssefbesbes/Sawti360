"""A3 · shared data on Postgres (port of web/server/data.test.ts)."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime

from helpers import subset, vectors
from sawti_api.core.audit import verify_chain


def test_seed_is_idempotent_and_writes_the_example_journal_once(pg):
    assert subset(pg.seed_summary, {"projects": 3, "requests": 4, "profiles": 4, "consents": 1, "dossiers": 1, "passports": 1, "journal": "écrit"})
    again = pg.seed()
    assert again["journal"] == "conservé"
    assert pg.val("select count(*)::int from public.projects") == 3
    assert verify_chain(pg.journal())["ok"]


def test_bootstrap_as_nour_films_returns_the_simulated_projects(api, pg):
    r = api.get("/bootstrap", pg.nour)
    assert r.status_code == 200
    b = r.json()
    sim = vectors()
    assert subset(b["account"], {"id": pg.nour, "name": "Nour Films", "initials": "NF", "isDemo": True, "demoKey": "nour"})
    assert b["balance"] == 100000
    assert sorted(b["order"]) == sorted(sim["projects"])
    for pid, case in sim["projects"].items():
        a, s = b["projects"][pid], case["project"]
        assert a["accountId"] == pg.nour
        for k in ("title", "segments", "reviews", "proposals", "speakerVoices", "generation"):
            assert a.get(k) == s.get(k), (pid, k)
        for k, c in s["characters"].items():
            rest = {x: v for x, v in c.items() if x not in ("living", "dossier")}
            assert subset(a["characters"][k], rest), (pid, k)
            if "living" in c:
                got = a["characters"][k]["living"]
                assert subset(got, {x: c["living"][x] for x in ("status", "email", "registered")})
                assert "token" not in got
                delta = abs(datetime.fromisoformat(got["sentAt"].replace("Z", "+00:00")) - datetime.fromisoformat(c["living"]["sentAt"].replace("Z", "+00:00")))
                assert delta.total_seconds() < 10 + (time.time() - sim["_made_at"])
    jeddi = sim["projects"]["p_hkeyet_jeddi"]["project"]["characters"]["jeddi"]["dossier"]
    assert subset(b["projects"]["p_hkeyet_jeddi"]["characters"]["jeddi"]["dossier"], {"status": "verification", "reference": jeddi["reference"]})
    assert "exemple/autorisation" not in json.dumps(b)
    assert [x["id"] for x in b["requests"]] == ["r_bledi_lina", "r_demo_lina", "r_demo_sami"]
    assert all(x["token"] == "" for x in b["requests"])
    assert len(b["notifications"]) == 3
    assert [u["id"] for u in b["usage"]] == ["u3"]
    assert len(b["licenses"]) == len(sim["data"]["licenses"])
    assert next(p for p in b["profiles"] if p["voiceId"] == "v_hedi")["availability"] == "indisponible"
    assert list(b["passports"]) == ["p_bledi_5"]
    assert b["ownedVoices"] == {}
    assert b["journalHead"]["count"] == len(sim["data"]["journal"])


def test_bootstrap_as_lina_shows_her_voice_requests_and_usage(api, pg):
    b = api.get("/bootstrap", pg.lina).json()
    assert list(b["ownedVoices"]) == [pg.lina]
    assert subset(b["ownedVoices"][pg.lina], {"voiceId": "v_lina", "published": True, "sample": {"duration": 31.4}})
    assert sorted(x["id"] for x in b["requests"]) == ["r_bledi_lina", "r_demo_lina", "r_ext_lina"]
    assert len(b["usage"]) == 3
    assert len(b["notifications"]) == 2
    assert b["order"] == []


def test_edited_translation_is_stored_and_approval_is_journaled(api, pg):
    pid = "le_dernier_car_extrait"
    text = "Je l’ai payé 300 dinars, ce n’est pas rien !"
    r = api.patch(f"/projects/{pid}/segments/s3", pg.nour, {"translation": text})
    assert r.status_code == 200
    assert subset(next(s for s in r.json()["segments"] if s["id"] == "s3"), {"translation": text, "validated": False})
    r = api.patch(f"/projects/{pid}/segments/s3", pg.nour, {"validated": True})
    assert r.json()["segments"][2]["validated"] is True
    fresh = api.get(f"/projects/{pid}", pg.nour).json()
    assert subset(fresh["segments"][2], {"validated": True, "translation": text})
    assert subset(pg.journal(pid)[-1], {"action": "TEXTE_VALIDE", "actor": "Nour Films", "decision": "VALIDE"})
    r = api.patch(f"/projects/{pid}/segments/s3", pg.nour, {"translation": "Autre texte"})
    assert r.json()["segments"][2]["validated"] is False
    assert api.patch(f"/projects/{pid}/segments/s9", pg.nour, {"validated": True}).status_code == 404
    assert api.patch(f"/projects/{pid}/segments/s1", pg.nour, {"start": 3, "end": 3.1}).status_code == 400


def test_other_accounts_project_is_forbidden_unknown_is_not_found(api, pg):
    assert api.get("/projects/le_dernier_car_extrait", pg.stranger).status_code == 403
    assert api.patch("/projects/le_dernier_car_extrait/segments/s1", pg.stranger, {"validated": True}).status_code == 403
    assert api.get("/projects/v_inconnu", pg.nour).status_code == 404


def test_create_then_delete_an_imported_project_examples_cannot_be_deleted(api, pg):
    r = api.post("/projects", pg.nour, {
        "title": "",
        "format": "podcast",
        "video": {"name": "mon_extrait-derja.mp4", "size": 1200, "type": "video/mp4", "duration": 95.5, "width": 1280, "height": 720, "privacy": "inedite", "sha256": "a" * 64},
    })
    assert r.status_code == 201
    p = r.json()
    assert subset(p, {"title": "mon extrait derja", "kind": "video", "format": "podcast", "use": "doublage_video_en_ligne", "subtitle": "Podcast vidéo · inédite", "example": False, "accountId": pg.nour})
    assert re.fullmatch(r"v_[0-9a-z]{8}", p["id"])
    assert p["pipeline"] == {"status": "running", "step": 0, "simulated": True}
    assert [e["action"] for e in pg.journal(p["id"])] == ["VIDEO_IMPORTEE"]
    assert api.delete(f"/projects/{p['id']}", pg.stranger).status_code == 403
    assert api.delete(f"/projects/{p['id']}", pg.nour).status_code == 204
    assert api.get(f"/projects/{p['id']}", pg.nour).status_code == 404
    ex = api.delete("/projects/le_dernier_car_extrait", pg.nour)
    assert ex.status_code == 403
    assert "exemple" in ex.json()["message"]


def test_characters_confirmation_life_status_and_voice_each_journaled(api, pg):
    pid = "p_bledi_5"
    p = api.patch(f"/projects/{pid}/characters/hamza", pg.nour, {"name": "Hamza B.", "description": "Frère cadet.", "confirmed": True}).json()
    assert subset(p["characters"]["hamza"], {"name": "Hamza B.", "confirmed": True})
    assert p["speakers"]["hamza"]["name"] == "Hamza B."
    p = api.patch(f"/projects/{pid}/characters/hamza", pg.nour, {"useOriginal": True, "lifeStatus": "vivant"}).json()
    assert p["characters"]["hamza"]["living"] == {"status": "a_obtenir", "email": "", "registered": False}
    p = api.post(f"/projects/{pid}/characters/hamza/voice", pg.nour, {"voiceId": "v_base_omar"}).json()
    assert p["speakerVoices"]["hamza"] == "v_base_omar"
    assert p["characters"]["hamza"]["useOriginal"] is False
    assert api.post(f"/projects/{pid}/characters/hamza/voice", pg.nour, {"voiceId": "v_pirate"}).status_code == 400
    assert api.patch(f"/projects/{pid}/characters/zz", pg.nour, {"confirmed": True}).status_code == 404
    actions = [f"{e['action']}:{e['decision']}" for e in pg.journal(pid)]
    assert actions == ["PERSONNAGE_CONFIRME:HUMAIN", "STATUT_DE_VIE_RENSEIGNE:VIVANT", "VOIX_ATTRIBUEE:IA"]
    stored = pg.val("select characters from public.projects where id = $1", pid)
    assert "living" not in json.dumps(stored)


def test_whole_chain_stays_valid_after_these_writes(pg):
    assert verify_chain(pg.journal())["ok"]
