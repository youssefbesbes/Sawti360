"""B4 · review routes (port of the database part of web/server/ai/review.test.ts)."""

from __future__ import annotations

from helpers import subset
from sawti_api.ai.review import RULES_PROVIDER

PID = "le_dernier_car_extrait"
FIXED = "Je l’ai payé 300 dinars, ce n’est pas rien !"


def test_real_rules_review_written_to_the_project_then_apply_puts_the_line_back_to_approve(api, pg):
    r = api.post(f"/projects/{PID}/review", pg.nour, {})
    assert r.status_code == 202
    job = api.get(f"/jobs/{r.json()['jobId']}", pg.nour).json()
    assert subset(job, {"status": "done", "providers": {"llm2": RULES_PROVIDER}})
    p = api.get(f"/projects/{PID}", pg.nour).json()
    assert subset(p["reviews"]["s3"], {"verdict": "correction", "simulated": False, "suggestion": FIXED})
    p = api.post(f"/projects/{PID}/segments/s3/apply-suggestion", pg.nour).json()
    assert subset(next(s for s in p["segments"] if s["id"] == "s3"), {"translation": FIXED, "validated": False})
    # Sawti Check's review is kept: after a revert, its wording can be applied again.
    assert subset(p["reviews"]["s3"], {"verdict": "correction", "suggestion": FIXED})
    assert api.post(f"/projects/{PID}/segments/s3/apply-suggestion", pg.nour).status_code == 409
    api.patch(f"/projects/{PID}/segments/s3", pg.nour, {"translation": "Je l’ai payé 30 dinars, ce n’est pas rien !"})
    p = api.post(f"/projects/{PID}/segments/s3/apply-suggestion", pg.nour).json()
    assert next(s for s in p["segments"] if s["id"] == "s3")["translation"] == FIXED
