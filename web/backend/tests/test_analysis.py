"""B5 · end-to-end analysis on the server (port of web/server/analysis.test.ts). In order."""

from __future__ import annotations

import pytest

from helpers import FakeGemini, FakeGroq, subset
from sawti_api.ai import gemini, groq

EXTRA_ENV = {"GROQ_API_KEY": "k", "GEMINI_API_KEY": "k"}
WHISPER = {"segments": [{"start": 0.4, "end": 3.1, "text": "يا ياسين", "no_speech_prob": 0.01}, {"start": 3.4, "end": 6.2, "text": "ماعنديش", "no_speech_prob": 0.02}]}
GEMINI = {
    "speakers": [
        {"key": "p1", "proposedName": "Intervenante A", "nameEvidence": "aucun", "proposedDescription": "Voix féminine pressée.", "gender": "femme"},
        {"key": "p2", "proposedName": "Intervenant B", "nameEvidence": "aucun", "proposedDescription": "Voix masculine.", "gender": "homme"},
    ],
    "segments": [
        {"id": "s1", "speaker": "p1", "source": "يا ياسين، الكار يخرج على الخمسة و نص.", "certainty": 0.93, "translation": "Yassine, le car part à 17 h 30.", "context": "Elle l’appelle."},
        {"id": "s2", "speaker": "p2", "source": "خلّصت فيه 300 دينار", "certainty": 0.8, "translation": "Je l’ai payé 30 dinars.", "context": "Il répond."},
    ],
}
VIDEO = {"size": 10, "type": "video/mp4", "duration": 7, "width": 640, "height": 360, "privacy": "inedite"}
state: dict = {}


@pytest.fixture(autouse=True, scope="module")
def providers():
    state["groq"] = FakeGroq(WHISPER, {})
    state["gemini"] = FakeGemini(GEMINI)
    groq.set_groq_for_tests(state["groq"])
    gemini.set_gemini_for_tests(state["gemini"])

    async def no_pause(_ms: float) -> None:
        return None

    gemini.set_pause_for_tests(no_pause)
    yield
    groq.set_groq_for_tests(None)
    gemini.set_gemini_for_tests(None)
    gemini.set_pause_for_tests(None)


def create(api, pg, title: str, name: str = "extrait.mp4", duration: float = 7) -> str:
    return api.post("/projects", pg.nour, {"title": title, "format": "film", "video": {**VIDEO, "name": name, "duration": duration}}).json()["id"]


def test_imported_project_then_analysis_gives_real_segments_characters_translations_reviews(api, pg):
    pid = state["pid"] = create(api, pg, "Extrait")
    api.store.files[("media", f"{pg.nour}/{pid}/audio.ogg")] = (bytes([79, 103, 103, 83]), "audio/ogg")
    api.store.files[("media", f"{pg.nour}/{pid}/frames/1000.jpg")] = (bytes([255, 216]), "image/jpeg")
    audio = {"path": f"{pg.nour}/{pid}/audio.ogg", "sha256": "c" * 64, "duration": 7, "mime": "audio/ogg"}
    r = api.post(f"/projects/{pid}/analysis", pg.nour, {"audio": audio, "frames": [{"t": 1, "path": f"{pg.nour}/{pid}/frames/1000.jpg"}]})
    assert r.status_code == 202
    job = api.get(f"/jobs/{r.json()['jobId']}", pg.nour).json()
    assert subset(job, {"status": "done", "providers": {"asr": "gemini-3.8-flash", "llm1": "gemini-3.8-flash", "llm2": "règles (vérificateur de fidélité)"}}), job
    p = api.get(f"/projects/{pid}", pg.nour).json()
    assert subset(p["pipeline"], {"status": "done", "step": 5, "simulated": False, "providers": {"bornes": "whisper-large-v3 (Groq)"}})
    assert [s["id"] for s in p["segments"]] == ["s1", "s2"]
    assert subset(p["characters"]["p1"], {"proposedName": "Intervenante A", "confirmed": False})
    assert subset(p["reviews"]["s2"], {"verdict": "correction", "simulated": False})
    assert p["proposals"]["s1"] == "Yassine, le car part à 17 h 30."
    assert [e["action"] for e in pg.journal(pid)] == ["VIDEO_IMPORTEE", "ANALYSE_IA"]


def test_an_analysis_already_running_on_the_project_is_409(api, pg):
    pid = state["pid"]
    jid = pg.val("insert into public.jobs (kind, account_id, project_id, status, step) values ('analysis', $1::uuid, $2, 'running', 1) returning id::text", pg.nour, pid)
    audio = {"path": f"{pg.nour}/{pid}/audio.ogg", "sha256": "c" * 64, "duration": 7, "mime": "audio/ogg"}
    assert api.post(f"/projects/{pid}/analysis", pg.nour, {"audio": audio}).status_code == 409
    pg.execute("update public.jobs set status = 'done' where id = $1::uuid", jid)


def test_reimporting_the_same_file_reuses_the_result_without_calling_the_ai(api, pg):
    before = (dict(state["groq"].counts), len(state["gemini"].calls))
    other = create(api, pg, "Copie")
    r = api.post(f"/projects/{other}/analysis", pg.nour, {"audio": {"path": f"{pg.nour}/{other}/audio.ogg", "sha256": "c" * 64, "duration": 7, "mime": "audio/ogg"}})
    job = api.get(f"/jobs/{r.json()['jobId']}", pg.nour).json()
    assert (dict(state["groq"].counts), len(state["gemini"].calls)) == before
    assert "même empreinte audio" in job["providers"]["cache"]
    p = api.get(f"/projects/{other}", pg.nour).json()
    assert len(p["segments"]) == 2
    assert p["pipeline"]["simulated"] is False


def test_on_failure_a_readable_error_in_the_project_then_the_simulated_example_remains(api, pg):
    gemini.set_gemini_for_tests(FakeGemini(RuntimeError("429 RESOURCE_EXHAUSTED")))
    groq.set_groq_for_tests(FakeGroq(RuntimeError("quota"), RuntimeError("quota")))
    try:
        pid = create(api, pg, "Échec", "x.mp4", 9)
        api.store.files[("media", f"{pg.nour}/{pid}/audio.ogg")] = (bytes([1]), "audio/ogg")
        job_id = api.post(f"/projects/{pid}/analysis", pg.nour, {"audio": {"path": f"{pg.nour}/{pid}/audio.ogg", "sha256": "d" * 64, "duration": 9, "mime": "audio/ogg"}}).json()["jobId"]
        assert api.get(f"/jobs/{job_id}", pg.nour).json()["status"] == "error"
        p = api.get(f"/projects/{pid}", pg.nour).json()
        assert subset(p["pipeline"], {"status": "error", "simulated": False})
        assert "Aucun fournisseur" in p["pipeline"]["error"]
        p = api.post(f"/projects/{pid}/analysis/example", pg.nour).json()
        assert p["pipeline"] == {"status": "done", "step": 5, "simulated": True}
        assert len(p["segments"]) > 1
        assert all(r["simulated"] for r in p["reviews"].values())
    finally:
        groq.set_groq_for_tests(state["groq"])
        gemini.set_gemini_for_tests(state["gemini"])


def test_refuses_a_path_outside_the_project_and_an_excerpt_over_5_minutes(api, pg):
    pid = state["pid"]
    audio = {"path": f"autre/{pid}/audio.ogg", "sha256": "e" * 64, "duration": 7, "mime": "audio/ogg"}
    assert api.post(f"/projects/{pid}/analysis", pg.nour, {"audio": audio}).status_code == 400
    assert api.post(f"/projects/{pid}/analysis", pg.nour, {"audio": {**audio, "path": f"{pg.nour}/{pid}/audio.ogg", "duration": 900}}).status_code == 413
