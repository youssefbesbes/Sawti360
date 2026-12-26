"""A4 · journal routes (port of web/server/journal.test.ts)."""

from __future__ import annotations

from helpers import subset
from sawti_api.core.audit import verify_chain


def test_journal_returns_the_whole_chain_verifiable_in_the_browser(api, pg):
    r = api.get("/journal", pg.stranger)
    assert r.status_code == 200
    chain = r.json()
    assert len(chain) > 5
    assert verify_chain(chain)["ok"]
    assert sorted(chain[0]) == ["action", "actor", "decision", "entry_hash", "index", "payload_hash", "prev_hash", "timestamp"]


def test_export_is_journaled_in_the_accounts_name(api, pg):
    r = api.post("/journal/export", pg.nour, {"kind": "SOUS_TITRES_SRT", "detail": {"projet": "p_bledi_5"}})
    assert r.status_code == 201
    entry = r.json()
    assert subset(entry, {"action": "EXPORT", "actor": "Nour Films", "decision": "OK"})
    mine = api.get("/journal?projectId=p_bledi_5", pg.nour).json()
    assert mine[-1]["entry_hash"] == entry["entry_hash"]


def test_refuses_other_accounts_project_journal_bad_kind_and_anonymous(api, pg):
    assert api.get("/journal?projectId=p_bledi_5", pg.stranger).status_code == 403
    assert api.post("/journal/export", pg.stranger, {"kind": "PASSEPORT_JSON", "detail": {"projet": "p_bledi_5"}}).status_code == 403
    assert api.post("/journal/export", pg.nour, {"kind": "drop table", "detail": {}}).status_code == 400
    assert api.get("/journal").status_code == 401
