"""A9 · notifications (port of web/server/notifications.test.ts)."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from urllib.parse import quote

from sawti_api.notify import notify


def add(pg, account: str, space: str, tone: str, title: str, body: str) -> None:
    pg._run(lambda c: notify(c, account, space, tone, title, body))


def test_both_spaces_newest_first_nothing_from_other_accounts(api, pg):
    mine = api.get("/notifications", pg.lina).json()
    assert mine
    assert all(n["to"] == pg.lina for n in mine)
    assert "owner" in {n["space"] for n in mine}
    ats = [n["at"] for n in mine]
    assert sorted(ats, reverse=True) == ats
    assert api.get("/notifications").status_code == 401


def test_since_returns_only_new_ones_invalid_date_is_400(api, pg):
    since = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    assert api.get(f"/notifications?since={quote(since)}", pg.lina).json() == []
    time.sleep(0.015)
    add(pg, pg.lina, "owner", "ok", "Votre voix a été utilisée", "Nour Films · essai")
    fresh = api.get(f"/notifications?since={quote(since)}", pg.lina).json()
    assert [n["title"] for n in fresh] == ["Votre voix a été utilisée"]
    assert api.get("/notifications?since=hier", pg.lina).status_code == 400


def test_mark_all_read_one_space_at_a_time(api, pg):
    add(pg, pg.lina, "creator", "plain", "Côté créateur", "…")
    assert api.post("/notifications/read", pg.lina, {"space": "owner"}).status_code == 204
    after = api.get("/notifications", pg.lina).json()
    assert all(n["read"] for n in after if n["space"] == "owner")
    assert any(n["space"] == "creator" and not n["read"] for n in after)
    assert api.post("/notifications/read", pg.lina, {"space": "partout"}).status_code == 400
    assert any(not n["read"] for n in api.get("/notifications", pg.nour).json())
