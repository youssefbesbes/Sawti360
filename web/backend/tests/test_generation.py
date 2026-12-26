"""C1 · C5 · server-side generation and previews (port of web/server/generation.test.ts). In order."""

from __future__ import annotations

import pytest

from conftest import NOUR_EMAIL
from helpers import subset
from sawti_api.ai import elevenlabs
from sawti_api.ai.elevenlabs import Speech
from sawti_api.core.catalog import PROJECT
from sawti_api.core.credits import cost_of, split
from sawti_api.core.simulate import GEN_STAGES
from sawti_api.db import connection
from sawti_api.errors import ApiError
from sawti_api.ledger import balance_of

PID = PROJECT["id"]
EXTRA_ENV = {"ELEVENLABS_API_KEY": "k"}
spoken: list[dict[str, str]] = []


async def default_engine(voice: str, text: str, **_kw) -> Speech:
    spoken.append({"voice": voice, "text": text})
    return Speech(bytes=f"MP3:{text}".encode("utf-8"), mime="audio/mpeg", mock=False, ms=12)


engine = {"fn": default_engine}


@pytest.fixture(autouse=True, scope="module")
def synthesizer():
    async def through(voice: str, text: str, **kw) -> Speech:
        return await engine["fn"](voice, text, **kw)

    elevenlabs.set_synthesizer_for_tests(through)
    yield
    elevenlabs.set_synthesizer_for_tests(None)


def balance(pg, account: str) -> int:
    return pg._run(lambda c: balance_of(c, account))


def notices(pg, account: str) -> list[str]:
    return [f"{n['space']}:{n['title']}" for n in pg.rows("select title, space from public.notifications where account_id = $1::uuid order by at desc, id desc", account)]


def approve(api, pg, seg: str, validated: bool = True):
    return api.patch(f"/projects/{PID}/segments/{seg}", pg.nour, {"validated": validated})


def project(api, pg) -> dict:
    return api.get(f"/projects/{PID}", pg.nour).json()


def read_url(path: str) -> str:
    return f"https://storage.test/read/media/{path}?s=600"


def test_unapproved_line_refused_by_rules_nothing_charged_journaled(api, pg):
    before = balance(pg, pg.nour)
    r = api.post(f"/projects/{PID}/segments/s1/synthesize", pg.nour)
    assert r.status_code == 200
    body = r.json()
    assert subset(body["gen"], {"status": "refused", "by": "server", "decision": {"reason_code": "VALIDATION_HUMAINE_MANQUANTE"}})
    assert "audioUrl" not in body
    assert balance(pg, pg.nour) == before
    assert subset(pg.journal()[-1], {"action": "GENERATION_REFUSEE", "decision": "VALIDATION_HUMAINE_MANQUANTE"})
    assert spoken == []


def test_preview_of_an_approved_line_stores_audio_charges_pays_lina_70_percent(api, pg):
    assert approve(api, pg, "s1").status_code == 200
    text = "Yassine, le car part à cinq heures et demie."
    cost = cost_of(text)
    parts = split(cost, 0.7)
    before = {"nour": balance(pg, pg.nour), "lina": balance(pg, pg.lina)}
    body = api.post(f"/projects/{PID}/segments/s1/synthesize", pg.nour).json()
    assert subset(body["gen"], {"status": "ok", "cost": cost, "ownerShare": parts["owner"], "by": "server", "mock": False, "decision": {"reason_code": "OK", "license_id": "VL-2026-0001"}})
    assert body["audioUrl"] == read_url(f"{pg.nour}/{PID}/lines/s1.mp3")
    assert body["balance"] == before["nour"] - cost
    assert spoken[-1] == {"voice": "EXAVITQu4vr4xnSDxMaL", "text": text}
    assert api.store.files[("media", f"{pg.nour}/{PID}/lines/s1.mp3")][1] == "audio/mpeg"
    assert balance(pg, pg.nour) == before["nour"] - cost
    assert balance(pg, pg.lina) == before["lina"] + parts["owner"]
    usage = pg.row("select * from public.usage_rows where creator_account_id = $1::uuid order by at desc limit 1", pg.nour)
    assert subset(usage, {"project_id": PID, "project_label": "Le dernier car, réplique 1", "owner": parts["owner"], "platform": parts["platform"], "voice_id": "v_lina"})
    assert subset(pg.journal()[-1], {"action": "GENERATION_AUTORISEE", "decision": "OK"})
    assert notices(pg, pg.lina)[0] == "owner:Votre voix a été utilisée"
    assert subset(project(api, pg)["gens"]["s1"], {"status": "ok", "cost": cost})


def test_theme_forbidden_by_the_holder_refused_lina_warned_no_audio(api, pg):
    api.patch(f"/projects/{PID}/segments/s3", pg.nour, {"translation": "Votez pour notre parti aux élections !"})
    approve(api, pg, "s3")
    calls = len(spoken)
    body = api.post(f"/projects/{PID}/segments/s3/synthesize", pg.nour).json()
    assert subset(body["gen"], {"status": "refused", "decision": {"reason_code": "THEME_INTERDIT_PAR_TITULAIRE"}})
    assert len(spoken) == calls
    assert notices(pg, pg.lina)[0] == "owner:Tentative bloquée sur votre voix"
    api.patch(f"/projects/{PID}/segments/s3", pg.nour, {"translation": "Je l’ai payé 300 dinars, ce n’est pas rien !"})


def test_voice_engine_down_explained_error_tokens_refunded(api, pg):
    before = balance(pg, pg.nour)

    async def down(*_a, **_kw):
        raise ApiError(502, "MOTEUR_VOIX_INDISPONIBLE", "Le moteur de voix a répondu 429 : quota ou crédits épuisés.")

    engine["fn"] = down
    try:
        body = api.post(f"/projects/{PID}/segments/s1/synthesize", pg.nour).json()
    finally:
        engine["fn"] = default_engine
    assert body["gen"]["status"] == "error"
    assert "429" in body["gen"]["message"] and "Aucun jeton débité" in body["gen"]["message"]
    assert balance(pg, pg.nour) == before
    reasons = [r["reason"] for r in pg.rows("select reason from public.token_ledger where account_id = $1::uuid order by id desc limit 2", pg.nour)]
    assert reasons == ["remboursement", "synthese"]


def test_holder_voice_without_project_licence_refused_without_calling_the_engine(api, pg):
    assert api.post(f"/projects/{PID}/characters/yassine/voice", pg.nour, {"voiceId": "v_maya"}).status_code == 200
    approve(api, pg, "s2")
    calls = len(spoken)
    body = api.post(f"/projects/{PID}/segments/s2/synthesize", pg.nour).json()
    assert subset(body["gen"], {"status": "refused", "decision": {"reason_code": "PROJET_NON_AUTORISE", "detail": "Licence de projet à demander"}})
    assert len(spoken) == calls
    api.post(f"/projects/{PID}/characters/yassine/voice", pg.nour, {"voiceId": "v_sami"})


def test_insufficient_balance_402_explained_before_starting(api, pg):
    for s in ("s1", "s2", "s3", "s4", "s5", "s6"):
        approve(api, pg, s)
    bal = balance(pg, pg.nour)
    pg.execute("insert into public.token_ledger (account_id, delta, reason, ref) values ($1::uuid, $2, 'synthese', 'test')", pg.nour, -(bal - 10))
    r = api.post(f"/projects/{PID}/generation", pg.nour)
    assert r.status_code == 402
    body = r.json()
    assert subset(body, {"error": "JETONS_INSUFFISANTS", "balance": 10})
    assert "nécessaires pour 6 répliques" in body["message"]
    pg.execute("delete from public.token_ledger where account_id = $1::uuid and ref = 'test'", pg.nour)
    assert project(api, pg)["generation"]["status"] != "running"


def test_full_generation_every_approved_line_render_ready_mail_signed_urls(api, pg):
    calls = len(spoken)
    before = balance(pg, pg.nour)
    r = api.post(f"/projects/{PID}/generation", pg.nour)
    assert r.status_code == 202
    job_id = r.json()["jobId"]
    job = api.get(f"/jobs/{job_id}", pg.nour).json()
    assert subset(job, {"status": "done", "kind": "generation"})
    p = project(api, pg)
    assert subset(p["generation"], {"status": "done", "stage": len(GEN_STAGES), "synthDone": 6, "synthTotal": 6, "jobId": job_id})
    assert [g["status"] for g in p["gens"].values()] == ["ok"] * 6
    assert len(spoken) - calls == 6
    cost = sum(cost_of(s["translation"]) for s in p["segments"])
    assert balance(pg, pg.nour) == before - cost
    assert notices(pg, pg.nour)[0] == "creator:Rendu prêt"
    assert api.mails[-1].to == NOUR_EMAIL and api.mails[-1].subject == "Rendu prêt : Le dernier car"
    assert f"https://sawti.test/projet/{PID}/resultat" in api.mails[-1].text
    actions = [e["action"] for e in pg.journal(PID)]
    assert "GENERATION_LANCEE" in actions
    assert actions.count("GENERATION_AUTORISEE") >= 7
    audio = api.get(f"/projects/{PID}/audio", pg.nour).json()
    assert list(audio) == ["s1", "s2", "s3", "s4", "s5", "s6"]
    assert audio["s2"] == {"url": read_url(f"{pg.nour}/{PID}/lines/s2.mp3"), "start": 3.4, "end": 6.2}
    assert api.get(f"/projects/{PID}/audio", pg.stranger).status_code == 403


def test_a_second_generation_while_one_runs_is_409(api, pg):
    jid = pg.val("insert into public.jobs (kind, account_id, project_id, status, step) values ('generation', $1::uuid, $2, 'running', 0) returning id::text", pg.nour, PID)
    assert api.post(f"/projects/{PID}/generation", pg.nour).status_code == 409
    pg.execute("update public.jobs set status = 'done' where id = $1::uuid", jid)


def test_balance_spent_during_the_job_only_that_line_fails_generation_ends(api, pg):
    bal = balance(pg, pg.nour)
    n = {"i": 0}

    async def spender(voice: str, text: str, **kw) -> Speech:
        n["i"] += 1
        if n["i"] == 1:  # someone spends the last jetons during the second line
            async with connection() as conn:
                await conn.execute("insert into public.token_ledger (account_id, delta, reason, ref) values ($1::uuid, $2, 'synthese', 'test')", pg.nour, -(bal - 60))
        return await default_engine(voice, text, **kw)

    engine["fn"] = spender
    try:
        job_id = api.post(f"/projects/{PID}/generation", pg.nour).json()["jobId"]
    finally:
        engine["fn"] = default_engine
    assert api.get(f"/jobs/{job_id}", pg.nour).json()["status"] == "done"
    p = project(api, pg)
    assert p["generation"]["status"] == "done"
    failed = [g for g in p["gens"].values() if g["status"] == "error"]
    assert failed
    assert "Jetons insuffisants" in failed[0]["message"]
    pg.execute("delete from public.token_ledger where account_id = $1::uuid and ref = 'test'", pg.nour)


def test_original_video_signed_url_only_if_the_creator_uploaded_it(api, pg):
    assert api.get(f"/projects/{PID}/original", pg.nour).status_code == 404
    video = {"name": "film.mp4", "size": 1, "type": "video/mp4", "duration": 20, "width": 640, "height": 360, "privacy": "inedite", "originalPath": f"{pg.nour}/{PID}/original.mp4"}
    pg.execute("update public.projects set video = $2::jsonb where id = $1", PID, video)
    assert api.get(f"/projects/{PID}/original", pg.nour).json() == {"url": read_url(f"{pg.nour}/{PID}/original.mp4")}
    assert api.get(f"/projects/{PID}/original", pg.stranger).status_code == 403
    pg.execute("update public.projects set video = null where id = $1", PID)


def test_generation_stopped_by_the_platform_can_be_started_again(api, pg):
    jid = pg.val("insert into public.jobs (kind, account_id, project_id, status, step, updated_at)"
                 " values ('generation', $1::uuid, $2, 'running', 0, now() - interval '400 seconds') returning id::text", pg.nour, PID)
    pg.execute("update public.projects set generation = generation || $2::jsonb where id = $1", PID, {"status": "running", "jobId": jid})
    assert api.get(f"/jobs/{jid}", pg.nour).json()["status"] == "error"
    p = project(api, pg)
    assert p["generation"]["status"] == "idle"
    assert "300 s" in p["generation"]["error"]
    assert api.post(f"/projects/{PID}/generation", pg.nour).status_code == 202
    assert project(api, pg)["generation"]["status"] == "done"


def test_voice_preview_audio_and_headers_revoked_voice_403_with_the_decision(api, pg):
    r = api.post("/voices/v_base_walid/preview", pg.nour, {"text": "Bonjour, ceci est un essai."})
    assert r.status_code == 200
    assert r.headers["content-type"] == "audio/mpeg"
    assert r.headers["x-sawti-decision"] == "OK"
    assert int(r.headers["x-sawti-cost"]) == cost_of("Bonjour, ceci est un essai.")
    assert r.content.decode("utf-8") == "MP3:Bonjour, ceci est un essai."
    q = "select project_id, project_label from public.usage_rows where voice_id = 'v_base_walid' order by at desc limit 1"
    assert pg.row(q) == {"project_id": None, "project_label": "Bibliothèque, essai de voix"}
    assert api.post("/voices/v_base_walid/preview", pg.nour, {"text": "Un essai dans le projet.", "projectId": PID}).status_code == 200
    assert pg.row(q) == {"project_id": None, "project_label": "Le dernier car, essai de voix"}
    refused = api.post("/voices/v_hedi/preview", pg.nour, {"text": "Bonjour."})
    assert refused.status_code == 403
    assert subset(refused.json()["decision"], {"allowed": False, "reason_code": "LICENCE_REVOQUEE"})
    assert api.post("/voices/v_inconnue/preview", pg.nour, {"text": "Bonjour."}).status_code == 403
    assert api.post("/voices/v_base_walid/preview", None, {"text": "Bonjour."}).status_code == 401
