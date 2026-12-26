"""A6 · long tasks (port of web/server/jobs.test.ts), plus the signed worker call used on Vercel."""

from __future__ import annotations

import asyncio
import threading
import time
from datetime import timedelta

import pytest

from helpers import subset
from sawti_api import jobs as J
from sawti_api.core.canonical import utc_now
from sawti_api.db import connection
from sawti_api.errors import ApiError

gates: dict[str, threading.Event] = {}
reached: dict[str, threading.Event] = {}


@J.runner("test_steps")
async def _steps(ctx: J.JobContext, params: dict) -> dict:
    await ctx.step(1, "Découpage des prises de parole…")
    await ctx.step(2, "Transcription de 14 segments…")
    ctx.providers["asr"] = "modèle-de-test"
    reached[params["key"]].set()
    await asyncio.to_thread(gates[params["key"]].wait, 10)
    return {"segments": 14}


@J.runner("test_fail")
async def _fail(_ctx: J.JobContext, _params: dict) -> None:
    raise RuntimeError("Tous les fournisseurs ont échoué.")


@J.runner("test_wait")
async def _wait(_ctx: J.JobContext, params: dict) -> None:
    await asyncio.to_thread(gates[params["key"]].wait, 10)


@J.runner("test_value")
async def _value(_ctx: J.JobContext, params: dict) -> dict:
    return params["value"]


def test_silent_task_for_more_than_300_s_is_stale():
    now = utc_now()
    assert J.is_stale({"status": "running", "updated_at": now - timedelta(seconds=301)}, now)
    assert not J.is_stale({"status": "running", "updated_at": now - timedelta(seconds=10)}, now)
    assert not J.is_stale({"status": "done", "updated_at": now - timedelta(seconds=900)}, now)


@pytest.fixture
def background(api):
    """Jobs run in asyncio tasks of the app's loop (as with uvicorn), so their progress can be watched."""
    J.set_background_for_tests(J._task_dispatch)
    yield lambda fn, *a, **kw: api.client.portal.call(lambda: fn(*a, **kw))


@pytest.fixture(autouse=True)
def restore_inline(api):
    """After each test, back to the module default of conftest: jobs run before the route answers."""
    yield

    async def inline(job_id, _request):
        await J.run_job(job_id)

    J.set_background_for_tests(inline)


def start(call, **kw) -> str:
    return call(J.start_job, **kw)


def wait_status(api, uid, job_id, statuses, timeout=10.0) -> dict:
    end = time.monotonic() + timeout
    while True:
        j = api.get(f"/jobs/{job_id}", uid).json()
        if j["status"] in statuses or time.monotonic() > end:
            return j
        time.sleep(0.05)


def test_queued_running_with_visible_steps_then_done_with_result_and_models(api, pg, background):
    gates["a"], reached["a"] = threading.Event(), threading.Event()
    jid = start(background, kind="analysis", account_id=pg.nour, project_id="p1", runner_name="test_steps", params={"key": "a"})
    assert reached["a"].wait(10)
    assert subset(api.get(f"/jobs/{jid}", pg.nour).json(), {"id": jid, "kind": "analysis", "status": "running", "step": 2, "detail": "Transcription de 14 segments…", "projectId": "p1"})
    gates["a"].set()
    j = wait_status(api, pg.nour, jid, ("done", "error"))
    assert subset(j, {"status": "done", "step": 2, "result": {"segments": 14}, "providers": {"asr": "modèle-de-test"}})


def test_an_error_in_the_work_ends_the_job_in_error_with_the_message(api, pg, background):
    jid = start(background, kind="review", account_id=pg.nour, project_id="p1", runner_name="test_fail", params={})
    j = wait_status(api, pg.nour, jid, ("done", "error"))
    assert subset(j, {"status": "error", "error": "Tous les fournisseurs ont échoué."})


def test_a_task_stuck_for_more_than_300_s_reads_as_error_and_can_be_rerun(api, pg, background):
    jid = pg.val("insert into public.jobs (account_id, project_id, kind, status, step, updated_at)"
                 " values ($1::uuid, 'p2', 'analysis', 'running', 3, now() - interval '301 seconds') returning id::text", pg.nour)

    async def idle():
        async with connection() as conn:
            await J.ensure_idle(conn, "p2", "analysis")

    background(idle)
    assert subset(api.get(f"/jobs/{jid}", pg.nour).json(), {"status": "error", "error": J.STALE_MESSAGE, "step": 3})
    gates["b"] = threading.Event()
    fresh = start(background, kind="analysis", account_id=pg.nour, project_id="p2", runner_name="test_wait", params={"key": "b"})
    with pytest.raises(ApiError) as e:
        background(idle)
    assert e.value.status == 409 and e.value.code == "EN_COURS"
    assert api.get(f"/jobs/{fresh}", pg.nour).json()["status"] in ("queued", "running")
    gates["b"].set()
    wait_status(api, pg.nour, fresh, ("done", "error"))


def test_other_accounts_job_refused_public_job_readable_without_its_result(api, pg, background):
    mine = start(background, kind="dossier_check", account_id=pg.nour, project_id="p3", runner_name="test_value", params={"value": {"secret": 1}})
    pub = start(background, kind="voice_check", account_id=None, project_id=None, runner_name="test_value", params={"value": {"wer": 0.1}})
    wait_status(api, pg.nour, mine, ("done", "error"))
    assert api.get(f"/jobs/{mine}", pg.stranger).status_code == 403
    assert api.get(f"/public/jobs/{mine}").status_code == 404
    time.sleep(0.2)
    pr = api.get(f"/public/jobs/{pub}")
    assert pr.status_code == 200
    assert "result" not in pr.json()
    assert api.get("/jobs/pas-un-uuid", pg.nour).status_code == 404


def test_worker_call_runs_a_queued_job_only_with_its_signature_and_only_once(api, pg):
    calls: list[str] = []

    async def record(job_id, _request):
        calls.append(job_id)  # as on Vercel: the job waits for the worker invocation

    J.set_background_for_tests(record)
    jid = api.client.portal.call(lambda: J.start_job(kind="review", account_id=pg.nour, project_id="p4", runner_name="test_value", params={"value": {"n": 1}}))
    assert calls == [jid]
    assert api.get(f"/jobs/{jid}", pg.nour).json()["status"] == "queued"
    assert api.post(f"/internal/jobs/{jid}/run").status_code == 404
    assert api.client.post(f"/api/internal/jobs/{jid}/run", headers={"x-sawti-job": "0" * 64}).status_code == 404
    ok = api.client.post(f"/api/internal/jobs/{jid}/run", headers={"x-sawti-job": J.job_signature(jid)})
    assert ok.status_code == 200
    assert subset(api.get(f"/jobs/{jid}", pg.nour).json(), {"status": "done", "result": {"n": 1}})
    # A second call (retry, duplicate delivery) does not run it again.
    pg.execute("update public.jobs set result = '{\"n\": 2}'::jsonb where id = $1::uuid", jid)
    api.client.post(f"/api/internal/jobs/{jid}/run", headers={"x-sawti-job": J.job_signature(jid)})
    assert api.get(f"/jobs/{jid}", pg.nour).json()["result"] == {"n": 2}
